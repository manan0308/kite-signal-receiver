# Security policy

## Reporting

Do not open a public issue containing credentials, tokens, account identifiers,
holdings or order data. Report security concerns privately to the repository
owner through GitHub.

## Secret handling

The following values must never be committed:

- Kite API key and API secret
- Kite user ID and password
- TOTP seed
- Kite access token
- shared WebSocket signal key
- Telegram bot token and chat ID

Installations store these files with mode `600`. Rotate a secret immediately
if it appears in a commit, issue, screenshot, terminal recording or chat.

## Network exposure

The default `ws://` transport is unencrypted. Use a firewall source-IP rule,
Tailscale, WireGuard, or TLS before exposing live order execution.

## Trading safety

- Dry-run is the default.
- Live mode requires `--enable --yes`.
- Signals use unique IDs and are not replayed automatically.
- Uncertain order submissions are not retried automatically.
- A submitted broker request is not proof of an exchange fill.
