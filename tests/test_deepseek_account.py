"""The DeepSeek account OAuth bridge and its keyless provider."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time

import httpx
import pytest

from freefall import deepseek_account as ds
from freefall.cli import _key_vendor, main
from freefall.config import Config
from freefall.deepseek_account import (
    DeepSeekAccountCredential,
    DeepSeekAccountError,
    credential,
    dsh_credentials_path,
    missing_message,
    parse_dsh_grant,
    read_dsh_grant,
)
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.types import Frame

TOKEN = "test-account-grant"
FRAME = Frame(b"jpg", 4, 2, 0.0)
MSGS = [Message("system", "sys"), Message("user", "do it")]


@pytest.fixture(autouse=True)
def _isolated_token_store(tmp_path, monkeypatch):
    monkeypatch.setattr(ds, "store_path", lambda: tmp_path / "deepseek-account.bin")


def grant_text(token: str = TOKEN, issuer: str = "https://platform.deepseek.com") -> str:
    return (
        "version: 1\n"
        "records:\n"
        "  client-connection/browser-session:\n"
        "    kind: grant\n"
        "    payload:\n"
        "      version: 1\n"
        "      secret: not-the-account\n"
        "  deepseek-account-platform/default:\n"
        "    kind: grant\n"
        "    payload:\n"
        "      version: 1\n"
        f"      token: {token}\n"
        f"      issuer: {issuer}\n"
    )


def test_parse_dsh_grant_reads_only_the_account_record():
    assert parse_dsh_grant(grant_text()) == (TOKEN, "https://platform.deepseek.com")


def test_parse_dsh_grant_handles_quoted_scalars():
    text = grant_text(token="'quoted-token'", issuer='"https://platform.deepseek.com"')
    assert parse_dsh_grant(text) == ("quoted-token", "https://platform.deepseek.com")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "version: 1\nrecords: {}\n",
        grant_text().replace(
            "  deepseek-account-platform/default:\n    kind: grant",
            "  deepseek-account-platform/default:\n    kind: secret",
        ),
        grant_text(token=""),
        grant_text(token="has space"),
        grant_text(issuer=""),
    ],
)
def test_parse_dsh_grant_rejects_an_unusable_grant(text):
    assert parse_dsh_grant(text) is None


def test_read_dsh_grant_uses_dsh_home(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.delenv("DSH_ACCOUNT", raising=False)
    assert dsh_credentials_path() == tmp_path / ".credentials.yaml"
    assert read_dsh_grant() is None
    (tmp_path / ".credentials.yaml").write_text(grant_text(), encoding="utf-8")
    assert read_dsh_grant() == (TOKEN, "https://platform.deepseek.com")


def test_credential_rejects_a_foreign_issuer(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    (tmp_path / ".credentials.yaml").write_text(grant_text(issuer="https://example.invalid"), encoding="utf-8")
    with pytest.raises(DeepSeekAccountError, match="another origin"):
        credential()


def test_credential_does_not_show_the_token_in_repr():
    item = DeepSeekAccountCredential(token="hidden-token", issuer="https://platform.deepseek.com", source="test")
    assert "hidden-token" not in repr(item)
    assert "hidden-token" not in str(item)


def test_deepseek_account_is_keyless():
    assert _key_vendor("deepseek-account:deepseek-flash") is None
    assert path_provider_registry_has_it()


def path_provider_registry_has_it() -> bool:
    from freefall.providers import VENDORS

    return VENDORS.get("deepseek-account") == "deepseek_account"


def mock_provider(monkeypatch, body: bytes, account_credential=None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    monkeypatch.setattr(
        "freefall.providers.deepseek_account.credential",
        lambda: (
            account_credential
            or DeepSeekAccountCredential(TOKEN, "https://platform.deepseek.com", "DeepSeek Harness OAuth")
        ),
    )
    return seen


def collect(provider, images=(FRAME,)) -> list[str]:
    async def go():
        return [chunk async for chunk in provider.stream(MSGS, images=images, max_tokens=50)]

    return asyncio.run(go())


def test_account_provider_sends_token_and_no_bearer(monkeypatch):
    body = (
        'data: {"choices":[{"delta":{"content":"click 1 2\\n"}}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2}}\n\n'
        "data: [DONE]\n\n"
    ).encode()
    seen = mock_provider(monkeypatch, body)
    provider = get_provider("deepseek-account:deepseek-flash", Config())
    assert provider.name == "deepseek-account:deepseek-flash"
    assert collect(provider) == ["click 1 2\n"]
    assert str(seen[0].url) == "https://api.deepseek.com/chat/completions"
    assert seen[0].headers["x-dsh-auth-token"] == TOKEN
    assert "authorization" not in seen[0].headers
    request = json.loads(seen[0].content)
    assert request["model"] == "deepseek-flash" and request["stream"] is True
    assert request["thinking"] == {"type": "disabled"}
    assert request["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert (provider.timing.input_tokens, provider.timing.output_tokens) == (7, 2)


def test_account_provider_without_a_grant_fails_before_network(monkeypatch):
    seen = mock_provider(monkeypatch, b"", account_credential=None)
    monkeypatch.setattr("freefall.providers.deepseek_account.credential", lambda: None)
    with pytest.raises(ProviderError, match="No DeepSeek account sign-in"):
        get_provider("deepseek-account:deepseek-flash", Config())
    assert seen == []


def test_account_provider_does_not_use_an_api_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-used")
    body = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
    seen = mock_provider(monkeypatch, body)
    provider = get_provider("deepseek-account:deepseek-flash", Config())
    collect(provider, images=())
    assert "authorization" not in seen[0].headers


def test_missing_message_names_the_alternative():
    message = missing_message()
    assert "DeepSeek Harness" in message and "DEEPSEEK_API_KEY" in message


def test_store_roundtrip_encrypts_on_windows():
    grant = ds.StoredGrant(token=TOKEN, issuer=ds.PLATFORM_ORIGIN, device_id="device-1")
    destination = ds.save_stored_grant(grant)
    assert ds.load_stored_grant() == grant
    stored = ds.credential()
    assert stored is not None and stored.source == ds.SOURCE_FREEFALL
    blob = destination.read_bytes()
    if sys.platform == "win32":
        assert TOKEN.encode() not in blob
    assert ds.clear_stored_grant() is True
    assert ds.load_stored_grant() is None
    assert ds.clear_stored_grant() is False


def test_logout_removes_freefall_grant_and_revokes_it(monkeypatch):
    ds.save_stored_grant(ds.StoredGrant(token=TOKEN, issuer=ds.PLATFORM_ORIGIN, device_id="device-1"))
    revoked: list[str] = []
    monkeypatch.setattr(ds, "_logout_remote", lambda _client, token, _headers: revoked.append(token))
    removed, message = ds.logout()
    assert removed and "Signed out" in message
    assert revoked == [TOKEN]
    assert ds.load_stored_grant() is None


def test_logout_does_not_touch_a_dsh_grant(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    (tmp_path / ".credentials.yaml").write_text(grant_text(), encoding="utf-8")
    removed, message = ds.logout()
    assert not removed and "not modified" in message
    assert ds.read_dsh_grant() == (TOKEN, "https://platform.deepseek.com")


def test_login_flow_writes_its_own_grant(monkeypatch):
    captured: dict[str, object] = {}

    def fake_init(_client, _headers, redirect_uri, state, challenge):
        captured.update(redirect_uri=redirect_uri, state=state, challenge=challenge)
        return ds._AuthInit(
            authorize_url="https://platform.deepseek.com/dsh/authorize?authorize_id=test",
            authorize_id="authorize-1",
            expires_in=30.0,
        )

    def fake_browser(_url, new=0):
        def hit():
            time.sleep(0.05)
            httpx.get(
                str(captured["redirect_uri"]),
                params={"code": "test-code", "state": str(captured["state"])},
                timeout=10,
            )

        threading.Thread(target=hit, daemon=True).start()
        return True

    def fake_exchange(_client, _headers, code, verifier, redirect_uri, device_id):
        captured.update(code=code, verifier=verifier, redirect=device_id)
        return TOKEN, "https://platform.deepseek.com/dsh/authorized"

    monkeypatch.setattr(ds, "_auth_init", fake_init)
    monkeypatch.setattr(ds, "_auth_exchange", fake_exchange)
    monkeypatch.setattr(ds.webbrowser, "open", fake_browser)
    seen: list[str] = []
    credential = ds.login(timeout=10, notify=seen.append)
    assert credential.source == ds.SOURCE_FREEFALL
    assert captured["code"] == "test-code"
    assert captured["challenge"] and captured["verifier"]
    assert str(captured["redirect_uri"]).startswith("http://127.0.0.1:")
    assert ds.load_stored_grant() == ds.StoredGrant(
        token=TOKEN, issuer=ds.PLATFORM_ORIGIN, device_id=str(captured["redirect"])
    )
    assert any("platform.deepseek.com/dsh/authorize" in line for line in seen)


def test_auth_init_payload_and_headers_use_the_account_protocol():
    requested: list[tuple[str, dict, dict]] = []

    class Client:
        def post(self, url, json=None, headers=None):
            requested.append((url, json, headers))
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "biz_code": 0,
                        "biz_data": {
                            "authorize_url": "https://platform.deepseek.com/dsh/authorize?authorize_id=x",
                            "authorize_id": "x",
                            "expires_in": 600,
                        },
                    },
                },
            )

    headers = ds.client_headers()
    init = ds._auth_init(Client(), headers, "http://127.0.0.1:1234/oauth/callback", "state-1", "challenge-1")
    url, payload, sent = requested[0]
    assert url == "https://platform.deepseek.com/auth-api/v0/dsh/auth_init"
    assert payload["code_challenge"] == "challenge-1" and payload["code_challenge_method"] == "S256"
    assert payload["state"] == "state-1" and payload["login_source"] == "desktop"
    assert payload["redirect_uri"] == "http://127.0.0.1:1234/oauth/callback"
    assert sent["x-client-platform"] in {"desktop-win", "desktop-mac", "desktop-linux", "web"}
    assert sent["x-client-version"] and sent["x-client-locale"] == "en_US"
    assert init.authorize_id == "x" and init.expires_in == 600


def test_client_headers_never_carry_a_bearer_token():
    headers = ds.client_headers()
    assert "authorization" not in {key.lower() for key in headers}
    assert headers["x-client-bundle-id"] == ""


def test_auth_exchange_payload_and_result():
    requested: list[tuple[str, dict, dict]] = []

    class Client:
        def post(self, url, json=None, headers=None):
            requested.append((url, json, headers))
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "biz_code": 0,
                        "biz_data": {
                            "token": TOKEN,
                            "authorized_url": "https://platform.deepseek.com/dsh/authorized?authorize_id=x",
                        },
                    },
                },
            )

    token, url = ds._auth_exchange(
        Client(), ds.client_headers(), "code-1", "verifier-1", "http://127.0.0.1:1234/oauth/callback", "device-1"
    )
    assert token == TOKEN
    assert url.startswith("https://platform.deepseek.com/dsh/authorized")
    request_url, payload, sent = requested[0]
    assert request_url == "https://platform.deepseek.com/auth-api/v0/dsh/auth_exchange"
    assert payload["code"] == "code-1" and payload["code_verifier"] == "verifier-1"
    assert payload["redirect_uri"] == "http://127.0.0.1:1234/oauth/callback"
    assert payload["device_id"] == "device-1" and payload["device_model"] and payload["os_version"]
    assert sent["x-client-version"]


def test_cli_status_never_prints_the_token(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    (tmp_path / ".credentials.yaml").write_text(grant_text(), encoding="utf-8")
    assert main(["deepseek-account", "status"]) == 0
    output = capsys.readouterr()
    assert "DeepSeek Harness OAuth" in output.out
    assert TOKEN not in output.out and TOKEN not in output.err
