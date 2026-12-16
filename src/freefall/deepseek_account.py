"""DeepSeek account OAuth credentials for the ``deepseek-account`` provider.

DeepSeek's account sign-in is the browser OAuth flow used by DeepSeek Harness.
This module can obtain its own grant through that browser flow and can read the
grant already stored by DeepSeek Harness on this machine (read-only).  The
token is never copied to logs, config files or process arguments, and a grant
issued by another origin is rejected.

The token is not an API key.  It is sent as ``x-dsh-auth-token`` to
``https://api.deepseek.com``; the ordinary ``deepseek:*`` provider continues
to use its API key and is unchanged.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform as _platform
import re
import secrets
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

import httpx

PLATFORM_ORIGIN = "https://platform.deepseek.com"
INFERENCE_ORIGIN = "https://api.deepseek.com"
AUTH_BASE_PATH = "/auth-api/v0/dsh"
CREDENTIAL_RECORD = "deepseek-account-platform/default"
DSH_FILE = ".credentials.yaml"
CALLBACK_PATH = "/oauth/callback"
STORE_FILE = "deepseek-account.bin"
STORE_DIR = ".freefall"
CLIENT_VERSION = "0.3.0-rc.2"
CLIENT_LOCALE = "en_US"
LOGIN_SOURCE = "desktop"
SOURCE_FREEFALL = "Freefall OAuth"
SOURCE_DSH = "DeepSeek Harness OAuth"


class DeepSeekAccountError(RuntimeError):
    """The account grant or OAuth flow cannot be used safely."""


@dataclass(frozen=True, slots=True)
class DeepSeekAccountCredential:
    """A DeepSeek OAuth grant; ``token`` is deliberately absent from repr."""

    token: str = field(repr=False)
    issuer: str
    source: str


@dataclass(frozen=True, slots=True)
class StoredGrant:
    """The token this fork obtained itself (not the DSH copy)."""

    token: str = field(repr=False)
    issuer: str
    device_id: str


@dataclass(frozen=True, slots=True)
class _AuthInit:
    authorize_url: str
    authorize_id: str
    expires_in: float


def dsh_home() -> Path:
    """The DeepSeek Harness home whose credentials are read (never written)."""
    configured = os.environ.get("DSH_HOME", "").strip()
    return Path(configured) if configured else Path.home() / ".dsh"


def dsh_credentials_path() -> Path:
    return dsh_home() / DSH_FILE


def store_path() -> Path:
    """Freefall-owned token store, deliberately outside any data_dir."""
    return Path.home() / STORE_DIR / STORE_FILE


def _yaml_scalar(value: str) -> str:
    """One scalar as written by the DSH credential store."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        quote = value[0]
        value = value[1:-1]
        if quote == "'":
            return value.replace("''", "'")
        try:
            return json.loads(f'"{value}"')
        except ValueError:
            return value
    # An unquoted scalar may carry a YAML comment after whitespace.
    marker = value.find(" #")
    return (value[:marker] if marker >= 0 else value).rstrip()


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _record_block(text: str, record: str) -> list[str] | None:
    """Return the indented fields of one top-level ``records`` entry."""
    lines = text.splitlines()
    role_indent = None
    for index, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = _indent(line)
        if role_indent is None:
            if line.strip() == "records:":
                role_indent = indent
            continue
        if indent <= role_indent:
            # Left the records map (or reached the next top-level key).
            break
        stripped = line.strip()
        key, sep, rest = stripped.partition(":")
        if sep and rest.strip() == "" and _yaml_scalar(key) == record:
            block: list[str] = []
            for following in lines[index + 1 :]:
                if following.strip() and _indent(following) <= indent:
                    break
                block.append(following)
            return block
    return None


def parse_dsh_grant(text: str) -> tuple[str, str] | None:
    """Read ``(token, issuer)`` from the DSH account grant, or ``None``.

    Only the account record is inspected.  The token must be a non-empty
    printable ASCII value, matching the protocol used by the account service.
    """
    block = _record_block(text, CREDENTIAL_RECORD)
    if block is None:
        return None
    kind = None
    token = None
    issuer = None
    for line in block:
        match = re.match(r"^\s+([A-Za-z_][\w-]*):\s*(.*)$", line)
        if not match:
            continue
        name, raw = match.group(1), match.group(2)
        if name == "kind":
            kind = _yaml_scalar(raw)
        elif name == "token":
            token = _yaml_scalar(raw)
        elif name == "issuer":
            issuer = _yaml_scalar(raw)
    if kind != "grant" or not token or not issuer:
        return None
    if not re.fullmatch(r"[\x21-\x7e]+", token):
        return None
    return token, issuer


def read_dsh_grant(path: Path | None = None) -> tuple[str, str] | None:
    """Read the account grant from local DeepSeek Harness, if signed in."""
    source = path or dsh_credentials_path()
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise DeepSeekAccountError(
            f"could not read DeepSeek account sign-in ({exc.strerror or type(exc).__name__})"
        ) from None
    return parse_dsh_grant(text)


def _valid_token(token: str) -> bool:
    return bool(token) and re.fullmatch(r"[\x21-\x7e]+", token) is not None


def _protect(payload: bytes) -> bytes:
    if sys.platform == "win32":
        try:
            import win32crypt
        except ImportError:
            raise DeepSeekAccountError(
                "Windows credential protection (DPAPI) is unavailable, so the DeepSeek account token will not be stored"
            ) from None
        return win32crypt.CryptProtectData(payload, "Freefall DeepSeek account", None, None, None, 0)
    return payload


def _unprotect(blob: bytes) -> bytes:
    if sys.platform == "win32":
        try:
            import win32crypt
        except ImportError:
            raise DeepSeekAccountError(
                "Windows credential protection (DPAPI) is unavailable, so the stored DeepSeek account token cannot be read"
            ) from None
        try:
            _description, payload = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        except Exception:
            raise DeepSeekAccountError(
                "the stored DeepSeek account credential could not be read; sign in again"
            ) from None
        return payload
    return blob


def load_stored_grant(path: Path | None = None) -> StoredGrant | None:
    """Return the token this fork saved itself, or ``None`` when absent."""
    source = path or store_path()
    try:
        blob = source.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise DeepSeekAccountError(
            f"could not read the stored DeepSeek account sign-in ({exc.strerror or type(exc).__name__})"
        ) from None
    try:
        payload = json.loads(_unprotect(blob).decode("utf-8"))
    except (UnicodeError, ValueError):
        raise DeepSeekAccountError("the stored DeepSeek account credential is malformed; sign in again") from None
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise DeepSeekAccountError("the stored DeepSeek account credential has an unknown version; sign in again")
    token = payload.get("token")
    issuer = payload.get("issuer")
    device_id = payload.get("device_id")
    if not isinstance(token, str) or not _valid_token(token) or issuer != PLATFORM_ORIGIN:
        raise DeepSeekAccountError("the stored DeepSeek account credential is invalid; sign in again")
    if not isinstance(device_id, str):
        device_id = ""
    return StoredGrant(token=token, issuer=issuer, device_id=device_id)


def save_stored_grant(grant: StoredGrant, path: Path | None = None) -> Path:
    """Save a Freefall-owned token; Windows protects it with user DPAPI."""
    if grant.issuer != PLATFORM_ORIGIN or not _valid_token(grant.token):
        raise DeepSeekAccountError("refusing to store an invalid DeepSeek account credential")
    destination = path or store_path()
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "version": 1,
            "token": grant.token,
            "issuer": grant.issuer,
            "device_id": grant.device_id,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    protected = _protect(payload)
    fd, temporary = tempfile.mkstemp(dir=destination.parent, prefix=".deepseek-account.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(protected)
        if sys.platform != "win32":
            os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return destination


def clear_stored_grant(path: Path | None = None) -> bool:
    """Delete this fork's own token.  Returns whether a file was removed."""
    source = path or store_path()
    try:
        source.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise DeepSeekAccountError(
            f"could not remove the stored DeepSeek account sign-in ({exc.strerror or type(exc).__name__})"
        ) from None
    return True


def credential() -> DeepSeekAccountCredential | None:
    """The best DeepSeek account grant: Freefall's own, else DSH's."""
    stored = load_stored_grant()
    if stored is not None:
        return DeepSeekAccountCredential(token=stored.token, issuer=stored.issuer, source=SOURCE_FREEFALL)
    grant = read_dsh_grant()
    if grant is None:
        return None
    token, issuer = grant
    if issuer.rstrip("/") != PLATFORM_ORIGIN:
        raise DeepSeekAccountError("the local DeepSeek account grant was issued by another origin")
    return DeepSeekAccountCredential(token=token, issuer=issuer, source=SOURCE_DSH)


def missing_message() -> str:
    """Actionable message when there is no usable DeepSeek account sign-in."""
    return (
        "No DeepSeek account sign-in found. Run `freefall deepseek-account login`, "
        "or sign in with DeepSeek Harness on this machine, or use the DeepSeek API key "
        "provider (deepseek:<model>) with DEEPSEEK_API_KEY."
    )


# --------------------------------------------------------------------- OAuth


def _node_platform() -> str:
    return {"win32": "win32", "darwin": "darwin", "linux": "linux"}.get(sys.platform, sys.platform)


def _node_arch() -> str:
    machine = _platform.machine().lower()
    return {
        "amd64": "x64",
        "x86_64": "x64",
        "x64": "x64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "i386": "ia32",
        "i686": "ia32",
        "x86": "ia32",
        "armv7l": "arm",
        "armv6l": "arm",
    }.get(machine, machine)


def _timezone_offset_seconds() -> int:
    local = time.localtime()
    seconds = time.altzone if local.tm_isdst and time.daylight else time.timezone
    return -seconds


def client_headers() -> dict[str, str]:
    """Client identity headers for the account OAuth endpoints."""
    platform_name = {"win32": "desktop-win", "darwin": "desktop-mac", "linux": "desktop-linux"}.get(sys.platform, "web")
    version = os.environ.get("FREEFALL_DEEPSEEK_CLIENT_VERSION", CLIENT_VERSION).strip() or CLIENT_VERSION
    return {
        "x-client-bundle-id": "",
        "x-client-platform": platform_name,
        "x-client-version": version,
        "x-client-locale": CLIENT_LOCALE,
        "x-client-timezone-offset": str(_timezone_offset_seconds()),
    }


def _device_model() -> str:
    return f"{_node_platform()}-{_node_arch()}"


def _os_version() -> str:
    return f"{_node_platform()} {_platform.release()}"


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=30.0, follow_redirects=False)


def _platform_response(response: httpx.Response, action: str) -> object:
    if response.status_code >= 400:
        raise DeepSeekAccountError(f"DeepSeek account {action} failed (HTTP {response.status_code})")
    try:
        body = response.json()
    except ValueError:
        raise DeepSeekAccountError(f"DeepSeek account {action} returned an unreadable response") from None
    if not isinstance(body, dict) or body.get("code") != 0:
        code = body.get("code") if isinstance(body, dict) else None
        raise DeepSeekAccountError(f"DeepSeek account {action} failed (code {code})")
    data = body.get("data")
    if not isinstance(data, dict) or data.get("biz_code") != 0:
        code = data.get("biz_code") if isinstance(data, dict) else None
        raise DeepSeekAccountError(f"DeepSeek account {action} failed (biz code {code})")
    return data.get("biz_data")


def _platform_post(client: httpx.Client, method: str, body: dict, headers: dict[str, str]) -> object:
    response = client.post(
        f"{PLATFORM_ORIGIN}{AUTH_BASE_PATH}/{method}",
        json=body,
        headers=headers,
    )
    return _platform_response(response, method)


def _platform_url(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise DeepSeekAccountError("DeepSeek account OAuth returned an invalid browser URL")
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.hostname != "platform.deepseek.com"
        or parts.port not in (None, 443)
        or parts.path != path
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
    ):
        raise DeepSeekAccountError("DeepSeek account OAuth returned an invalid browser URL")
    return value


def _auth_init(
    client: httpx.Client,
    headers: dict[str, str],
    redirect_uri: str,
    state: str,
    challenge: str,
) -> _AuthInit:
    data = _platform_post(
        client,
        "auth_init",
        {
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "redirect_uri": redirect_uri,
            "locale": CLIENT_LOCALE,
            "login_source": LOGIN_SOURCE,
        },
        headers,
    )
    if not isinstance(data, dict):
        raise DeepSeekAccountError("DeepSeek account auth_init returned an invalid payload")
    authorize_url = _platform_url(data.get("authorize_url"), "/dsh/authorize")
    authorize_id = data.get("authorize_id")
    expires_in = data.get("expires_in")
    if (
        not isinstance(authorize_id, str)
        or not authorize_id
        or isinstance(expires_in, bool)
        or not isinstance(expires_in, (int, float))
        or expires_in <= 0
    ):
        raise DeepSeekAccountError("DeepSeek account auth_init returned an invalid payload")
    return _AuthInit(authorize_url=authorize_url, authorize_id=authorize_id, expires_in=float(expires_in))


def _auth_exchange(
    client: httpx.Client,
    headers: dict[str, str],
    code: str,
    verifier: str,
    redirect_uri: str,
    device_id: str,
) -> tuple[str, str]:
    data = _platform_post(
        client,
        "auth_exchange",
        {
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "device_id": device_id,
            "device_model": _device_model(),
            "os_version": _os_version(),
        },
        headers,
    )
    if not isinstance(data, dict):
        raise DeepSeekAccountError("DeepSeek account auth_exchange returned an invalid payload")
    token = data.get("token")
    if not isinstance(token, str) or not _valid_token(token):
        raise DeepSeekAccountError("DeepSeek account auth_exchange returned an invalid token")
    authorized_url = _platform_url(data.get("authorized_url"), "/dsh/authorized")
    return token, authorized_url


def _auth_cancel(client: httpx.Client, headers: dict[str, str], authorize_id: str, verifier: str) -> None:
    _platform_post(
        client,
        "auth_cancel",
        {"authorize_id": authorize_id, "code_verifier": verifier},
        headers,
    )


def _logout_remote(client: httpx.Client, token: str, headers: dict[str, str]) -> None:
    response = client.post(
        f"{PLATFORM_ORIGIN}/auth-api/v0/users/logout",
        headers={**headers, "x-dsh-auth-token": token},
    )
    if response.status_code >= 400:
        raise DeepSeekAccountError(f"DeepSeek account logout failed (HTTP {response.status_code})")


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _start_callback_server(state: str) -> tuple[ThreadingHTTPServer, int, threading.Event, dict[str, object]]:
    """Start a loopback OAuth callback listener and return its result box."""
    received = threading.Event()
    outcome: dict[str, object] = {}
    guard = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - standard signature
            return

        def _page(self, status: int, message: str) -> None:
            body = (f"<!doctype html><meta charset=utf-8><title>Freefall</title><p>{message}</p>").encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.send_header("cache-control", "no-store")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            parsed = urlsplit(self.path)
            if parsed.path != CALLBACK_PATH:
                self._page(404, "Not found.")
                return
            query = parse_qs(parsed.query)
            states = query.get("state", [])
            codes = query.get("code", [])
            errors = query.get("error", [])
            with guard:
                if received.is_set():
                    self._page(410, "This sign-in callback was already used.")
                    return
                status = 200
                message = "Sign-in received. Return to Freefall in the terminal."
                if len(states) != 1 or not secrets.compare_digest(states[0], state):
                    outcome["error"] = "DeepSeek account sign-in callback could not be verified"
                    status = 400
                    message = "Sign-in could not be verified. Return to Freefall and try again."
                elif errors:
                    outcome["error"] = "DeepSeek account sign-in was declined"
                    status = 400
                    message = "Sign-in was declined. Return to Freefall."
                elif len(codes) != 1 or not codes[0]:
                    outcome["error"] = "DeepSeek account sign-in callback did not include a code"
                    status = 400
                    message = "Sign-in was not completed. Return to Freefall and try again."
                else:
                    outcome["code"] = codes[0]
                try:
                    # Send the browser response before waking the login thread:
                    # the login thread may stop this server right after it wakes.
                    self._page(status, message)
                finally:
                    received.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, name="freefall-deepseek-oauth", daemon=True)
    thread.start()
    return server, int(server.server_address[1]), received, outcome


def login(
    *,
    timeout: float = 600.0,
    open_browser: bool = True,
    notify: Callable[[str], None] | None = None,
) -> DeepSeekAccountCredential:
    """Sign in through the browser and store a Freefall-owned account token."""
    if timeout <= 0:
        raise DeepSeekAccountError("sign-in timeout must be positive")
    tell = notify or (lambda message: print(message))
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    server, port, received, outcome = _start_callback_server(state)
    redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
    headers = client_headers()
    try:
        previous = load_stored_grant()
    except DeepSeekAccountError:
        previous = None
    device_id = previous.device_id if previous is not None and previous.device_id else str(uuid.uuid4())
    init: _AuthInit | None = None
    client = _http_client()
    try:
        init = _auth_init(client, headers, redirect_uri, state, challenge)
        tell(f"Open this address to sign in with DeepSeek: {init.authorize_url}")
        if open_browser:
            webbrowser.open(init.authorize_url, new=2)
        tell("Waiting for the DeepSeek sign-in in the browser...")
        if not received.wait(min(timeout, init.expires_in)):
            raise DeepSeekAccountError("DeepSeek account sign-in timed out")
        error = outcome.get("error")
        code = outcome.get("code")
        if error or not isinstance(code, str):
            raise DeepSeekAccountError(str(error or "DeepSeek account sign-in was not completed"))
        token, _completion_url = _auth_exchange(client, headers, code, verifier, redirect_uri, device_id)
        save_stored_grant(StoredGrant(token=token, issuer=PLATFORM_ORIGIN, device_id=device_id))
        return DeepSeekAccountCredential(token=token, issuer=PLATFORM_ORIGIN, source=SOURCE_FREEFALL)
    except BaseException:
        if init is not None:
            try:
                _auth_cancel(client, headers, init.authorize_id, verifier)
            except Exception:
                pass
        raise
    finally:
        client.close()
        server.shutdown()
        server.server_close()


def logout() -> tuple[bool, str]:
    """Remove Freefall's own sign-in; leave a DSH sign-in untouched.

    Returns ``(removed, message)``.  Remote revocation is best-effort after the
    local token has been removed.
    """
    stored: StoredGrant | None = None
    try:
        stored = load_stored_grant()
    except DeepSeekAccountError:
        stored = None
    removed = clear_stored_grant()
    if stored is not None:
        try:
            client = _http_client()
            with client:
                _logout_remote(client, stored.token, client_headers())
        except DeepSeekAccountError:
            return True, "Signed out of Freefall's DeepSeek account locally; remote sign-out could not be confirmed."
        return True, "Signed out of Freefall's DeepSeek account."
    if not removed:
        if read_dsh_grant() is not None:
            return False, "No Freefall-owned DeepSeek sign-in. The DeepSeek Harness sign-in was not modified."
        return False, "No Freefall-owned DeepSeek sign-in was stored."
    return True, "Signed out of Freefall's DeepSeek account."
