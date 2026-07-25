from __future__ import annotations

import argparse
import os
from pathlib import Path

import requests


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Discover the latest private Telegram chat for the bot."
    )
    parser.add_argument(
        "--env-file",
        default="/opt/signal-streaming/.telegram.env",
    )
    args = parser.parse_args()
    env_path = Path(args.env_file)
    values = read_env(env_path)
    token = values.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing.")

    response = requests.get(
        f"https://api.telegram.org/bot{token}/getUpdates",
        params={"limit": 100, "timeout": 0},
        timeout=10,
    )
    payload = response.json()
    if not response.ok or not payload.get("ok"):
        raise SystemExit("Telegram rejected getUpdates.")

    chat_ids: list[str] = []
    for update in payload.get("result", []):
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            chat_ids.append(str(chat["id"]))
    if not chat_ids:
        raise SystemExit(
            "No private chat found. Open the bot in Telegram, press Start, "
            "then run this command again."
        )

    env_path.write_text(
        f"TELEGRAM_BOT_TOKEN={token}\n"
        f"TELEGRAM_CHAT_ID={chat_ids[-1]}\n",
        encoding="utf-8",
    )
    env_path.chmod(0o600)
    print("Telegram chat configured. Restart the receiver service.")


if __name__ == "__main__":
    main()
