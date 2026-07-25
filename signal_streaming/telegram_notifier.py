from __future__ import annotations

import logging
import os
from datetime import date, datetime
from typing import Any

import requests


def _ordinal(day: int) -> str:
    if 10 < day % 100 < 14:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def format_date_long(value: Any) -> str:
    """Format a date as `23rd May, 2025 (Monday)`."""
    parsed: date
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text).date()
        except ValueError:
            try:
                parsed = date.fromisoformat(text[:10])
            except ValueError:
                return value
    else:
        return "Not provided"

    return (
        f"{_ordinal(parsed.day)} {parsed.strftime('%B')}, "
        f"{parsed.year} ({parsed.strftime('%A')})"
    )


def telegram_enabled() -> bool:
    return bool(
        os.environ.get("TELEGRAM_BOT_TOKEN")
        and os.environ.get("TELEGRAM_CHAT_ID")
    )


def notify(message: str) -> bool:
    """Send a plain-text Telegram notification without affecting execution."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        return False

    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": message[:4000],
                "disable_web_page_preview": True,
            },
            timeout=5,
        )
        if not response.ok:
            logging.warning(
                "Telegram notification rejected with HTTP %s",
                response.status_code,
            )
            return False
        return True
    except Exception as exc:
        # Never log the request URL because it contains the bot token.
        logging.warning(
            "Telegram notification failed (%s)",
            type(exc).__name__,
        )
        return False


def format_trades(trades: dict[str, int]) -> str:
    actionable = [
        (
            f"{'Buy' if quantity > 0 else 'Sell'} "
            f"{abs(quantity)} {'unit' if abs(quantity) == 1 else 'units'} "
            f"of {symbol}"
        )
        for symbol, quantity in sorted(trades.items())
        if quantity
    ]
    return "; ".join(actionable) if actionable else "No trades are required."
