# DeepSeek account sign-in (OAuth)

`deepseek-account:<model>` uses a DeepSeek **account sign-in** instead of
`DEEPSEEK_API_KEY`. It uses the same account OAuth protocol as DeepSeek
Harness (DSH), so it is an interoperation with a first-party client, not a
documented public OAuth API for third-party apps. DeepSeek or DSH can change
it at any time.

## Quick start

```powershell
freefall deepseek-account status
freefall deepseek-account login
freefall run --provider deepseek-account:deepseek-flash --decider local --text hi
```

`login` opens the DeepSeek authorization page in the default browser. The
page redirects to `127.0.0.1`; Freefall then exchanges the one-time code and
stores the token locally. `--no-browser` prints the URL instead of opening
it, and `--timeout` limits how long to wait for the callback.

In the packaged Windows preview, the brain CLI is on PATH as
`freefall-cli.cmd`:

```powershell
freefall-cli.cmd deepseek-account status
freefall-cli.cmd deepseek-account login
```

Without a Freefall-owned sign-in, the provider uses the account grant already
stored by DeepSeek Harness at `~/.dsh/.credentials.yaml` (or `$DSH_HOME` if
set), read-only. `status` reports which source is in use and the issuer; it
never prints the token.

## What the provider sends

The token is sent to `https://api.deepseek.com/chat/completions` in the
`x-dsh-auth-token` header. Requests use Chat Completions, streamed, with
thinking disabled and Freefall's NORM1000 screen coordinates, like the API-key
`deepseek:` provider. An API key is not consulted. `DEEPSEEK_API_KEY` remains
for `deepseek:<model>` and is unchanged.

## Login protocol and storage

- The browser flow uses PKCE S256, a random `state`, a loopback callback on
  `127.0.0.1:0` at `/oauth/callback`, `auth_init`, `auth_exchange` and
  `auth_cancel` on `https://platform.deepseek.com/auth-api/v0/dsh`. `logout`
  also attempts `auth-api/v0/users/logout`.
- On Windows, Freefall's own token is stored in
  `%USERPROFILE%\.freefall\deepseek-account.bin`, encrypted with the current
  user's Windows DPAPI (`win32crypt`). Other platforms use a mode-0600 file as
  a fallback; macOS Keychain integration is not part of this change.
- The token is excluded from `repr`, command output, errors and logs. The DSH
  grant is read in place and is never copied unless the user runs `login`.
- `freefall deepseek-account logout` removes Freefall's own token and attempts
  remote revocation. It does not modify DeepSeek Harness's sign-in.

## Scope and limits

- This change covers the Python brain and CLI, including the Windows preview.
  The macOS Swift app's model picker does not offer `deepseek-account` yet.
- The browser sign-in uses the client identity and version of DeepSeek Harness
  (`0.3.0-rc.2` at the time of implementation). Override the version with
  `FREEFALL_DEEPSEEK_CLIENT_VERSION` if DeepSeek changes the accepted client.
- Account tokens are long-lived and there is no refresh token in this flow.
  Sign out when the machine or profile is not trusted.
- `deepseek-flash` is the intended model; the API-key provider's
  `deepseek-v4-pro` text-only limitation also applies.
- The provider only uses the account token where DeepSeek's account service
  accepts it. Voice transcription stays on its own `--stt` provider unless a
  local model is selected.
