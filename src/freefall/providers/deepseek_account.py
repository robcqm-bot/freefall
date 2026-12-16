"""DeepSeek account OAuth provider (Chat Completions, streamed).

The account credential is the OAuth grant read by ``deepseek_account``, not
an API key.  It authenticates with ``x-dsh-auth-token``; no Authorization
header is sent.  The model and request shape stay those of the DeepSeek
provider (pixel-to-0-1000 coordinates, thinking off).
"""

from __future__ import annotations

from ..deepseek_account import DeepSeekAccountError, credential, missing_message
from .base import ProviderError
from .deepseek import DeepSeekProvider


class DeepSeekAccountProvider(DeepSeekProvider):
    vendor = "deepseek-account"

    def __init__(self, model: str, token: str, base_url: str):
        super().__init__(model, None, base_url)
        self._account_token = token

    def headers(self) -> dict[str, str]:
        if not self._account_token:
            raise ProviderError(missing_message())
        return {
            "content-type": "application/json",
            "x-dsh-auth-token": self._account_token,
        }


def create(model: str, config) -> DeepSeekAccountProvider:
    try:
        grant = credential()
    except DeepSeekAccountError as exc:
        raise ProviderError(str(exc)) from None
    if grant is None:
        raise ProviderError(missing_message())
    return DeepSeekAccountProvider(model, grant.token, config.base_url("deepseek-account"))
