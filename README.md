# Kite Signal Receiver

A self-hosted Python WebSocket receiver that turns authenticated trading
signals into Zerodha Kite orders from a VPS.

It supports:

- exact manual `BUY` and `SELL` instructions;
- target-portfolio reconciliation;
- one headless Kite login every day at 9:00 AM Asia/Kolkata;
- dry-run and live modes;
- duplicate-signal protection;
- compact Telegram result notifications;
- a daily holdings, funds, positions, orders and trades ledger;
- a private portfolio analytics dashboard with XIRR and drawdown;
- systemd services and an end-of-day timer;
- one-command installation on Ubuntu/Debian.

> [!WARNING]
> This software can place real market orders. Installations start in dry-run
> mode unless `ENABLE_LIVE_ORDERS=true` is explicitly supplied. Review the
> generated execution history before enabling live mode.

## Architecture

```text
9:00 AM timer ──► Kite login ──► daily access token
                                  │
Sender                            │
  │ authenticated WebSocket signal
  ▼                               ▼
VPS receiver ───────────────► holdings reconciliation ──► Kite order
  │
  ├── Telegram notifications
  ├── signal_execution_history.csv
  ├── daily ledger timer
  └── private analytics dashboard
```

## Requirements

- Ubuntu or Debian VPS with Python 3.11+
- Zerodha Kite API app
- Kite API key and secret
- Kite user ID, password and TOTP seed
- A public IPv4 address or a private network such as Tailscale/WireGuard
- Optional Telegram bot token

The installer adds Google Chrome and uses Selenium Manager to obtain a
compatible ChromeDriver.

## Quick installation

```bash
git clone https://github.com/manan0308/kite-signal-receiver.git
cd kite-signal-receiver
sudo ./scripts/install.sh
```

The installer prompts privately for:

1. Kite API key
2. Kite API secret
3. Kite user ID
4. Kite password
5. TOTP seed

It generates a strong shared WebSocket key when one isn't supplied, tests
headless Kite login, installs systemd units, schedules the daily 9:00 AM login
and starts the receiver.

Secrets are stored under `/opt/signal-streaming` with mode `600`.

### Non-interactive installation

Environment variables can be supplied by a secure provisioning system:

```bash
sudo --preserve-env \
  KITE_API_KEY='...' \
  KITE_API_SECRET='...' \
  KITE_USER_ID='...' \
  KITE_PASSWORD='...' \
  TOTP_SECRET='...' \
  SHARED_SIGNAL_KEY='optional-long-random-value' \
  TELEGRAM_BOT_TOKEN='optional' \
  TELEGRAM_CHAT_ID='optional' \
  ENABLE_LIVE_ORDERS=false \
  ./scripts/install.sh
```

Avoid placing secrets directly in shell history. A root-owned environment file
or secrets manager is preferable for automation.

## Receiver URL

```text
ws://YOUR_VPS_PUBLIC_IP:8765/ws/signals?api_key=YOUR_SHARED_SIGNAL_KEY
```

The key is stored in:

```text
/opt/signal-streaming/receiver_config.json
```

Give a sender only the WebSocket URL and shared signal key. They do not need
Kite credentials or SSH access.

The default receiver limits are:

- 65,536 bytes per WebSocket message;
- 120 messages per minute per connection;
- one authenticated API key on every connection.

## Test the connection safely

On the sender machine:

```bash
python3 -m venv .venv
.venv/bin/pip install "websockets>=12,<16"
cp sender_config.example.json sender_config.json
```

Edit `sender_config.json`, then run:

```bash
.venv/bin/python examples/send_test_signal.py
```

A test signal never logs into Kite and never places an order.

## Manual orders

```bash
.venv/bin/python examples/send_manual_order.py \
  --symbol NIF100BEES \
  --transaction BUY \
  --quantity 100
```

Payload:

```json
{
  "schema_version": 1,
  "type": "manual_order",
  "signal_id": "manual-buy-NIF100BEES-100-20260725145718",
  "created_at_utc": "2026-07-25T14:57:18+00:00",
  "symbol": "NIF100BEES",
  "transaction_type": "BUY",
  "quantity": 100
}
```

Manual orders are:

- NSE CNC market orders;
- restricted to symbols in `asset_to_scrip` plus `LIQUIDCASE`;
- rejected when quantity is not a positive integer;
- prevented from selling more than the current holding;
- attempted once only to avoid duplicate orders after uncertain network
  responses;
- checked against Kite's order history so Telegram distinguishes filled,
  rejected, pending and uncertain requests, with a separate outcome for every
  order in a multi-asset signal.

If the sender disconnects after an order attempt, the execution result remains
authoritative and Jarvis logs the missed acknowledgement without sending a
false “signal processing failed” alert. Replayed signal IDs are still blocked,
but routine duplicate retries are logged rather than sent to Telegram.

Regular market orders are rejected outside market hours. AMO is not enabled.

## Target portfolios

Target quantities mean desired **final holdings**, not quantities to buy:

```json
{
  "schema_version": 1,
  "type": "target_portfolio",
  "signal_id": "target-portfolio-20260727093000",
  "signal_date": "2026-07-27",
  "sizing_mode": "sender_scaled",
  "target_positions_by_scrip": {
    "GOLDBEES": 100,
    "NIF100BEES": 200,
    "MID150BEES": 150,
    "HDFCSML250": 75,
    "MON100": 50
  }
}
```

Send the example:

```bash
.venv/bin/python examples/send_target_portfolio.py \
  --positions examples/target_positions.example.json
```

The receiver reads current holdings, calculates target-minus-current deltas,
submits sells before buys and records the outcome.

## Dry-run and live modes

Dry-run is the default:

```json
{
  "dry_run": true,
  "place_orders": false
}
```

Enable real orders explicitly:

```bash
sudo /opt/signal-streaming/.venv/bin/python \
  /opt/signal-streaming/scripts/set_live_mode.py --enable --yes
sudo systemctl restart trading-signal-receiver.service
```

Return to dry-run:

```bash
sudo /opt/signal-streaming/.venv/bin/python \
  /opt/signal-streaming/scripts/set_live_mode.py --disable
sudo systemctl restart trading-signal-receiver.service
```

`submitted` means Kite accepted the request; it does not guarantee a complete
exchange fill. Confirm final status in the Kite order book.

## Kite Personal versus Connect

Kite Personal supports account and order APIs but does not provide live market
quotes. When quote permission is unavailable:

- manual orders continue with the exact requested quantity;
- target-portfolio orders continue with exact calculated deltas;
- automatic cash estimation is unavailable;
- automatic `LIQUIDCASE` liquidation stays disabled.

Buy orders can therefore be rejected when cash is insufficient. The receiver
does not automatically reduce or retry them.

## Daily Kite login

`kite-autologin.timer` signs in once every day at 9:00 AM Asia/Kolkata. Signals
and the end-of-day ledger reuse that access token; they do not launch Chrome or
repeat TOTP login.

If today's token already exists, restarting the timer does not log in again.
Force a manual recovery only when required:

```bash
sudo /opt/signal-streaming/.venv/bin/python \
  -m signal_streaming.scheduled_login \
  --api-key-file /opt/signal-streaming/api_key.txt \
  --access-token-file /opt/signal-streaming/access_token.txt \
  --force
```

## Telegram notifications

Create a Telegram bot with `@BotFather`, then set:

```text
/opt/signal-streaming/.telegram.env
```

```env
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=
```

Open the bot, press **Start**, then discover the private chat:

```bash
sudo /opt/signal-streaming/.venv/bin/python \
  /opt/signal-streaming/scripts/discover_telegram_chat.py
sudo systemctl restart trading-signal-receiver.service
```

Normal trading signals produce one final Telegram summary instead of separate
receipt, login, planning, submission and completion messages. Duplicate or
failed signals produce one warning. Test signals are acknowledged over the
WebSocket without a Telegram message.

The scheduled login produces one success or failure message when it actually
refreshes the session. The daily ledger produces one completion or failure
message. The bot token is never logged.

## Daily ledger

At 4:05 PM Asia/Kolkata every weekday, `daily-ledger.timer` reuses the daily
Kite session and records:

```text
/opt/signal-streaming/ledger/
├── daily_account_summary.csv
├── daily_holdings.csv
├── daily_positions.csv
├── daily_orders.csv
├── daily_trades.csv
└── raw/
    └── YYYY-MM-DD.json
```

Same-day reruns replace that day's rows instead of duplicating them. Raw JSON
provides an audit snapshot. All account files are mode `600`.

`daily_account_summary.csv` contains one row per date, including settled
holdings, same-day CNC positions, the current cash balance, calculated account
value and market P&L. The account value for the supported CNC workflow is:

```text
settled holdings at Kite last price
+ same-day net CNC purchases at Kite last price
+ current equity live balance
+ cash temporarily blocked for T1 sales or open CNC buy orders
```

This avoids showing zero on days when newly bought CNC securities are still in
Kite positions and have not moved into holdings. Kite already reduces the
holdings `quantity` after a same-day sale; `used_quantity` is retained as audit
metadata and is not subtracted again. The 4:05 PM Telegram summary reports the
same account value, components, market P&L, orders and trades.

Run it manually:

```bash
sudo systemctl start daily-ledger.service
sudo journalctl -u daily-ledger.service -n 100 --no-pager
```

## Portfolio analytics dashboard

`portfolio-dashboard.service` reads the ledger without trading permissions and
serves a read-only dashboard on `127.0.0.1:8772`. It includes:

- portfolio value and cash-flow markers;
- absolute return, profit and XIRR;
- drawdown, annualised volatility and Sharpe ratio;
- cash, settled holdings and same-day CNC allocation;
- current securities, market P&L and recent trades.

Kite intraday pay-ins and payouts are detected from each raw daily snapshot.
Large overnight opening-balance resets are treated as inferred withdrawals and
labelled as such; this handles withdrawals made between daily snapshots.
For older deposits or withdrawals that are not present in the raw snapshots,
copy the example file and add the missing dated cash flows:

```bash
cp dashboard/manual_cashflows.example.csv ledger/manual_cashflows.csv
chmod 600 ledger/manual_cashflows.csv
```

XIRR is shown only when the ledger contains an investment cash flow and a
portfolio value on a later date. A same-day deposit and snapshot do not have an
honest annualised return, so the dashboard displays “not enough history”.

Keep port `8772` bound to loopback. For temporary private access, use an SSH
tunnel:

```bash
ssh -L 8772:127.0.0.1:8772 YOUR_VPS
```

Then open `http://127.0.0.1:8772`. For persistent browser access, place the
service behind authenticated HTTPS. An Nginx starting point is provided at
`nginx/portfolio-dashboard.conf.example`.

## Operations

```bash
sudo systemctl status trading-signal-receiver.service
sudo journalctl -u trading-signal-receiver.service -f
sudo systemctl restart trading-signal-receiver.service
sudo systemctl list-timers daily-ledger.timer
sudo systemctl list-timers kite-autologin.timer
sudo systemctl status portfolio-dashboard.service
sudo /opt/signal-streaming/scripts/show_status.sh
```

Execution records:

```text
/opt/signal-streaming/signal_execution_history.csv
/opt/signal-streaming/processed_signals.json
/opt/signal-streaming/signal_receiver.log
```

## Network security

`ws://` is not encrypted. For a public IPv4 deployment, restrict TCP 8765 to
the sender's fixed public IP:

```bash
sudo ufw allow OpenSSH
sudo ufw allow from SENDER_PUBLIC_IPV4 to any port 8765 proto tcp
sudo ufw enable
sudo ufw status numbered
```

Better options are Tailscale, WireGuard, or TLS with `wss://`.

Never commit:

- `api_key.txt`
- `access_token.txt`
- `.telegram.env`
- `receiver_config.json`
- `sender_config.json`
- ledger, logs, execution history or processed IDs

These paths are covered by `.gitignore`, but users remain responsible for
keeping secrets out of commits, screenshots, logs and chat messages.

## Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r signal_streaming/requirements-vps.txt
.venv/bin/python -m unittest discover -s tests -v
```

Tests use a fake Kite client and never place broker orders.

## Disclaimer

This project is execution infrastructure, not investment advice. Automated
trading can lose money. Review code, payloads, account permissions, quantities
and order status before using live mode.
