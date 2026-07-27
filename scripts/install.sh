#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer as root: sudo ./scripts/install.sh" >&2
  exit 1
fi

SOURCE_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
INSTALL_DIR=${INSTALL_DIR:-/opt/signal-streaming}
ENABLE_LIVE_ORDERS=${ENABLE_LIVE_ORDERS:-false}
RUN_AUTOLOGIN_TEST=${RUN_AUTOLOGIN_TEST:-true}

prompt_required() {
  local variable_name=$1
  local prompt=$2
  local secret=${3:-false}
  local current_value=${!variable_name:-}
  if [[ -n ${current_value} ]]; then
    return
  fi
  if [[ ! -t 0 ]]; then
    echo "Missing required environment variable: ${variable_name}" >&2
    exit 1
  fi
  if [[ ${secret} == true ]]; then
    read -r -s -p "${prompt}: " current_value
    echo
  else
    read -r -p "${prompt}: " current_value
  fi
  if [[ -z ${current_value} ]]; then
    echo "${variable_name} cannot be empty." >&2
    exit 1
  fi
  printf -v "${variable_name}" "%s" "${current_value}"
}

prompt_required KITE_API_KEY "Kite API key"
prompt_required KITE_API_SECRET "Kite API secret" true
prompt_required KITE_USER_ID "Kite user ID"
prompt_required KITE_PASSWORD "Kite password" true
prompt_required TOTP_SECRET "Kite TOTP seed" true

if [[ -z ${SHARED_SIGNAL_KEY:-} ]]; then
  SHARED_SIGNAL_KEY=$(python3 -c \
    'import secrets; print(secrets.token_urlsafe(48))')
fi

if [[ ${ENABLE_LIVE_ORDERS} != true && ${ENABLE_LIVE_ORDERS} != false ]]; then
  echo "ENABLE_LIVE_ORDERS must be true or false." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y python3 python3-venv curl ca-certificates

if ! command -v google-chrome >/dev/null 2>&1; then
  chrome_deb=$(mktemp --suffix=.deb)
  trap 'rm -f "${chrome_deb}"' EXIT
  curl -fsSL --retry 3 \
    -o "${chrome_deb}" \
    https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
  apt-get install -y "${chrome_deb}"
fi

install -d -m 0700 "${INSTALL_DIR}"
install -d -m 0755 "${INSTALL_DIR}/signal_streaming"
install -d -m 0755 "${INSTALL_DIR}/examples"
install -d -m 0755 "${INSTALL_DIR}/scripts"
install -d -m 0755 "${INSTALL_DIR}/dashboard/static"
cp -R "${SOURCE_DIR}/signal_streaming/." \
  "${INSTALL_DIR}/signal_streaming/"
cp -R "${SOURCE_DIR}/examples/." "${INSTALL_DIR}/examples/"
cp -R "${SOURCE_DIR}/scripts/." "${INSTALL_DIR}/scripts/"
cp -R "${SOURCE_DIR}/dashboard/static/." \
  "${INSTALL_DIR}/dashboard/static/"
install -m 0644 \
  "${SOURCE_DIR}/dashboard/manual_cashflows.example.csv" \
  "${INSTALL_DIR}/dashboard/manual_cashflows.example.csv"
install -m 0644 "${SOURCE_DIR}/sender_config.example.json" \
  "${INSTALL_DIR}/sender_config.example.json"

python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/python" -m pip install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install \
  -r "${INSTALL_DIR}/signal_streaming/requirements-vps.txt"

umask 077
printf '%s\n%s\n%s\n%s\n%s\n' \
  "${KITE_API_KEY}" \
  "${KITE_API_SECRET}" \
  "${KITE_USER_ID}" \
  "${KITE_PASSWORD}" \
  "${TOTP_SECRET}" > "${INSTALL_DIR}/api_key.txt"

export INSTALL_DIR SHARED_SIGNAL_KEY ENABLE_LIVE_ORDERS
"${INSTALL_DIR}/.venv/bin/python" - <<'PY'
import json
import os
from pathlib import Path

install_dir = Path(os.environ["INSTALL_DIR"])
source = install_dir / "signal_streaming" / "receiver_config.example.json"
config = json.loads(source.read_text(encoding="utf-8"))
config["expected_api_key"] = os.environ["SHARED_SIGNAL_KEY"]
live = os.environ["ENABLE_LIVE_ORDERS"] == "true"
config["executor"]["dry_run"] = not live
config["executor"]["place_orders"] = live
if live:
    config["executor"]["sell_liquidcase_for_cash"] = False
target = install_dir / "receiver_config.json"
target.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
target.chmod(0o600)
PY

printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\n' \
  "${TELEGRAM_BOT_TOKEN:-}" \
  "${TELEGRAM_CHAT_ID:-}" > "${INSTALL_DIR}/.telegram.env"
chmod 0600 \
  "${INSTALL_DIR}/api_key.txt" \
  "${INSTALL_DIR}/receiver_config.json" \
  "${INSTALL_DIR}/.telegram.env"

cd "${INSTALL_DIR}"

if [[ ${RUN_AUTOLOGIN_TEST} == true ]]; then
  echo "Testing headless Kite login..."
  CHROME_BINARY=/usr/bin/google-chrome \
    "${INSTALL_DIR}/.venv/bin/python" \
    -m signal_streaming.vps_autologin \
    --api-key-file "${INSTALL_DIR}/api_key.txt" \
    --access-token-file "${INSTALL_DIR}/access_token.txt"
fi

install -m 0644 \
  "${SOURCE_DIR}/systemd/trading-signal-receiver.service" \
  /etc/systemd/system/trading-signal-receiver.service
install -m 0644 \
  "${SOURCE_DIR}/systemd/daily-ledger.service" \
  /etc/systemd/system/daily-ledger.service
install -m 0644 \
  "${SOURCE_DIR}/systemd/daily-ledger.timer" \
  /etc/systemd/system/daily-ledger.timer
install -m 0644 \
  "${SOURCE_DIR}/systemd/kite-autologin.service" \
  /etc/systemd/system/kite-autologin.service
install -m 0644 \
  "${SOURCE_DIR}/systemd/kite-autologin.timer" \
  /etc/systemd/system/kite-autologin.timer
install -m 0644 \
  "${SOURCE_DIR}/systemd/portfolio-dashboard.service" \
  /etc/systemd/system/portfolio-dashboard.service

systemctl daemon-reload
systemctl enable --now trading-signal-receiver.service
systemctl enable --now daily-ledger.timer
systemctl enable --now kite-autologin.timer
systemctl enable --now portfolio-dashboard.service

echo
echo "Installation complete."
echo "Receiver: ws://YOUR_VPS_IP:8765/ws/signals"
echo "Shared signal key is stored in ${INSTALL_DIR}/receiver_config.json."
echo "Live orders enabled: ${ENABLE_LIVE_ORDERS}"
echo "Dashboard backend: http://127.0.0.1:8772"
echo
echo "If UFW is enabled, restrict port 8765 to the sender's fixed IP."
echo "Keep port 8772 private and publish it only through authenticated HTTPS."
