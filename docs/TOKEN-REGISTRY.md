# Token registry — canonical names

Last audited: 2026-12-17. This file lists **names and purposes only**. It never
contains a token value.

**Canonical** means current code or workflows read this name first. **Legacy**
means an alias or fallback kept for old callers; do not add new uses.

## YouTube

| Name | Role | Notes |
| --- | --- | --- |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | OAuth client | Read by the release/produce workflows. Canonical. |
| `YT_CH3_REFRESH_TOKEN` | ch3 `@aerismusicth` | Main channel. Canonical for ch3. |
| `YT_CH1_REFRESH_TOKEN`, `YT_CH2_REFRESH_TOKEN`, `YT_CH4_REFRESH_TOKEN` | Other channels | Only for the channel that is actually active. |
| `YT_CHANNEL_TOKENS` | JSON bundle fallback | Legacy aggregate. Prefer the per-channel name. |
| `YT_REFRESH_TOKEN`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | Generic aliases | Legacy fallback only. Do not use for new work. |

## GitHub

| Name | Role | Notes |
| --- | --- | --- |
| `AX_GH_TOKEN` | Push / write API | Canonical write token; needs `repo` and, for workflow edits, `workflow`. |
| `GITHUB_TOKEN` | Actions built-in | Read-only for this repo; a push with it returns 403. Not a replacement for `AX_GH_TOKEN`. |
| `OH_GIT_CREDENTIAL_ACCESS_TOKEN_GITHUB` | Git credential helper | Local git authentication. |
| `AERIS_GH_APP_ID`, `AERIS_GH_APP_CLIENT_ID`, `AERIS_GH_APP_KEY` | GitHub App token minting | Only for the App-token path. |

## Facebook / TikTok

| Name | Role | Notes |
| --- | --- | --- |
| `FB_PAGE_TOKEN` | Facebook Page API | Facebook is Graph-API-only. Checked by `ops/token_heartbeat.py`. |
| `FB_APP_ID`, `FB_APP_SECRET` | Facebook app | Used for app-level calls. |
| `FB_PAGE_ID`, `FB_STATE` | Page/browser state | Page identifier and browser state; not an API token. |
| `TT_CLIENT_KEY`, `TT_CLIENT_SECRET` | TikTok app | OAuth client. |
| `TT_REFRESH_TOKEN` | TikTok refresh | Rotates on refresh; only the agent may refresh and push it back. |
| `TT_ACCESS_TOKEN` | TikTok access | Derived from the refresh token; may be absent. |
| `TT_POLICY_EMAIL` | TikTok compliance contact | Required before publishing; absence means never publish. |

## Google / AiPASS / Drive

| Name | Role | Notes |
| --- | --- | --- |
| `AERIS_STORAGE_STATE_B64` | CI browser session | Playwright storage state for CI; canonical for CI browser routes. |
| `AERIS_STORAGE_STATE` | Local browser state path | Local fallback; not a secret value in CI. |
| `GDRIVE_REFRESH_TOKEN` | Google Drive | Mints a token with `drive.file`; not a full-Drive token. |

AiPASS/Gemini Enterprise itself uses the Chrome profile session, not a token in
this table. `ops/login_vault.py` stores that session in the automation vault.

## OpenHands / PC1 / vault

| Name | Role | Notes |
| --- | --- | --- |
| `OPENHANDS_API_KEY` | OpenHands automation API | Must be present in the command for `ax_vault` to authenticate. |
| `AX_VAULT_BOOTSTRAP` | Vault anchor | Automation id that resolves the durable vault. |
| `PC1_MCP_TOKEN_2` | PC1 Windows-remote MCP | Canonical PC1 token. |
| `PC1_MCP_TOKEN` | PC1 legacy token | Fallback only; may be stale. |

## Other

| Name | Role | Notes |
| --- | --- | --- |
| `GEMINI_API_KEY` | Gemini API | Referenced by `ax-music-produce.yml`; not the same as the AiPASS browser session. |
| `ROBLOX_API_KEY` | Roblox | Roblox is parked. |
| `AR_TELEGRAPH_TOKEN` | Telegraph publishing | Optional. |
| `AR_NOSTR_NSEC` | Nostr identity | Optional; high sensitivity. |

## Rules

1. Use the canonical name first; an alias is only a fallback.
2. Never print, commit, or paste a value. This file records names only.
3. A 401/403 is a stop signal: report which name failed; do not try random
   other tokens.
4. Do not delete or rotate a secret without K's explicit approval.
5. `python3 ops/token_heartbeat.py` checks Facebook/TikTok liveness;
   `python3 ops/login_vault.py status` checks the browser session;
   `python3 ops/gemini_preflight.py --dry-run` checks the Gemini route.
