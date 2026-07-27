from __future__ import annotations

import argparse
import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kiteconnect import KiteConnect

from signal_streaming.telegram_notifier import format_date_long, notify
from signal_streaming.vps_autologin import autologin, read_credentials


IST = ZoneInfo("Asia/Kolkata")


def access_token_is_current(
    access_token_file: Path,
    now: datetime | None = None,
) -> bool:
    if not access_token_file.exists() or not access_token_file.read_text(
        encoding="utf-8"
    ).strip():
        return False
    current = now or datetime.now(IST)
    modified = datetime.fromtimestamp(
        access_token_file.stat().st_mtime,
        tz=IST,
    )
    return modified.date() == current.astimezone(IST).date()


def refresh_daily_session(
    api_key_file: Path,
    access_token_file: Path,
    *,
    force: bool = False,
) -> str:
    if not force and access_token_is_current(access_token_file):
        logging.info("Kite access token was already refreshed today")
        return "already_current"

    try:
        access_token = autologin(
            api_key_file,
            access_token_file,
            headless=True,
        )
        api_key, _, _, _, _ = read_credentials(api_key_file)
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        kite.profile()
    except Exception as exc:
        notify(
            "Daily Kite login failed\n\n"
            f"Date: {format_date_long(datetime.now(IST))}\n"
            f"Reason category: {type(exc).__name__}\n"
            "Trading signals cannot run until the session is restored."
        )
        raise

    notify(
        "Kite is ready for today\n\n"
        f"Date: {format_date_long(datetime.now(IST))}\n"
        "The daily login succeeded. Trading signals will reuse this session."
    )
    return "refreshed"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Refresh and validate the once-daily Kite session."
    )
    parser.add_argument("--api-key-file", default="api_key.txt")
    parser.add_argument("--access-token-file", default="access_token.txt")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Refresh even when today's token already exists.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    outcome = refresh_daily_session(
        Path(args.api_key_file),
        Path(args.access_token_file),
        force=args.force,
    )
    print(f"Kite daily login: {outcome}")


if __name__ == "__main__":
    main()
