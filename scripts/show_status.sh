#!/usr/bin/env bash
set -euo pipefail

systemctl status trading-signal-receiver.service --no-pager
echo
systemctl list-timers daily-ledger.timer --no-pager
echo
systemctl list-timers kite-autologin.timer --no-pager
echo
ss -ltnp "sport = :8765"
