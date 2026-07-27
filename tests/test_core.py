from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from signal_streaming.daily_ledger import (
    capture_daily_ledger,
    estimate_account_nav,
)
from signal_streaming.kite_executor import KiteSignalExecutor
from signal_streaming.scheduled_login import refresh_daily_session
from signal_streaming.telegram_notifier import (
    format_date_long,
    format_trades,
)
from signal_streaming.vps_receiver import signal_result_notification


class FakeKite:
    EXCHANGE_NSE = "NSE"
    TRANSACTION_TYPE_BUY = "BUY"
    TRANSACTION_TYPE_SELL = "SELL"
    VARIETY_REGULAR = "regular"
    ORDER_TYPE_MARKET = "MARKET"
    PRODUCT_CNC = "CNC"
    VALIDITY_DAY = "DAY"

    def __init__(self) -> None:
        self.orders: list[tuple[str, str, int]] = []

    def holdings(self) -> list[dict]:
        return [
            {
                "tradingsymbol": "NIF100BEES",
                "quantity": 200,
                "t1_quantity": 0,
            }
        ]

    def place_order(self, **kwargs):
        self.orders.append(
            (
                kwargs["transaction_type"],
                kwargs["tradingsymbol"],
                kwargs["quantity"],
            )
        )
        return "mock-order-id"


class FakeLedgerKite:
    def set_access_token(self, access_token: str) -> None:
        self.access_token = access_token

    def holdings(self) -> list[dict]:
        return [
            {
                "tradingsymbol": "GOLDBEES",
                "quantity": 10,
                "t1_quantity": 0,
                "last_price": 100,
                "average_price": 90,
                "close_price": 98,
                "day_change": 2,
                "pnl": 100,
            }
        ]

    def positions(self) -> dict:
        return {"net": [], "day": []}

    def margins(self) -> dict:
        return {
            "equity": {
                "available": {
                    "cash": 500,
                    "live_balance": 500,
                    "opening_balance": 500,
                    "collateral": 0,
                },
                "utilised": {"debits": 0},
            }
        }

    def orders(self) -> list[dict]:
        return []

    def trades(self) -> list[dict]:
        return []


class FormattingTests(unittest.TestCase):
    def test_long_date(self) -> None:
        self.assertEqual(
            format_date_long("2025-05-23"),
            "23rd May, 2025 (Friday)",
        )
        self.assertEqual(
            format_date_long("2026-07-11"),
            "11th July, 2026 (Saturday)",
        )

    def test_trade_text(self) -> None:
        self.assertEqual(
            format_trades({"NIF100BEES": 100}),
            "Buy 100 units of NIF100BEES",
        )

    def test_compact_signal_notification(self) -> None:
        message = signal_result_notification(
            {
                "signal_id": "manual-buy-1",
                "created_at_utc": "2026-07-27T04:44:01+00:00",
            },
            {
                "status": "submitted",
                "attempted_orders": 1,
                "trades": {"GOLDBEES": 1},
            },
        )
        self.assertIn("Order request sent to Kite", message)
        self.assertIn("Buy 1 unit of GOLDBEES", message)
        self.assertIn("27th July, 2026 (Monday)", message)

    def test_account_nav_estimate(self) -> None:
        self.assertEqual(
            estimate_account_nav(125_000.25, 24_999.75),
            150_000.00,
        )


class ManualOrderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeKite()
        config = {
            "asset_to_scrip": {"NIFTYLC": "NIF100BEES"},
            "executor": {
                "dry_run": False,
                "place_orders": True,
                "order_pause_seconds": 0,
            },
        }
        self.executor = KiteSignalExecutor(config)
        self.executor._kite = lambda: self.fake
        self.executor._append_execution_log = lambda row: None

    def test_manual_buy(self) -> None:
        result = self.executor.execute(
            {
                "type": "manual_order",
                "signal_id": "test-buy",
                "symbol": "NIF100BEES",
                "transaction_type": "BUY",
                "quantity": 100,
            }
        )
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(
            self.fake.orders,
            [("BUY", "NIF100BEES", 100)],
        )

    def test_oversell_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "current holding"):
            self.executor.execute(
                {
                    "type": "manual_order",
                    "signal_id": "test-oversell",
                    "symbol": "NIF100BEES",
                    "transaction_type": "SELL",
                    "quantity": 201,
                }
            )
        self.assertEqual(self.fake.orders, [])


class ScheduledLoginTests(unittest.TestCase):
    def test_current_token_skips_duplicate_login(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            token_path = Path(directory) / "access_token.txt"
            token_path.write_text("current-token", encoding="utf-8")
            with patch(
                "signal_streaming.scheduled_login.autologin"
            ) as autologin:
                outcome = refresh_daily_session(
                    Path(directory) / "api_key.txt",
                    token_path,
                )
            self.assertEqual(outcome, "already_current")
            autologin.assert_not_called()


class DailyLedgerTests(unittest.TestCase):
    def test_nav_is_saved_and_sent_in_one_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api_key_file = root / "api_key.txt"
            access_token_file = root / "access_token.txt"
            ledger_dir = root / "ledger"
            api_key_file.write_text(
                "api secret user password totp",
                encoding="utf-8",
            )
            access_token_file.write_text("token", encoding="utf-8")
            messages: list[str] = []
            with (
                patch(
                    "signal_streaming.daily_ledger.KiteConnect",
                    return_value=FakeLedgerKite(),
                ),
                patch(
                    "signal_streaming.daily_ledger.notify",
                    side_effect=lambda message: messages.append(message),
                ),
            ):
                summary = capture_daily_ledger(
                    api_key_file,
                    access_token_file,
                    ledger_dir,
                )

            self.assertEqual(summary["account_nav_estimate"], 1_500.0)
            summary_csv = (
                ledger_dir / "daily_account_summary.csv"
            ).read_text(encoding="utf-8")
            self.assertIn("account_nav_estimate", summary_csv)
            raw = next((ledger_dir / "raw").glob("*.json"))
            self.assertEqual(
                json.loads(raw.read_text(encoding="utf-8"))[
                    "summary"
                ]["account_nav_estimate"],
                1_500.0,
            )
            self.assertEqual(len(messages), 1)
            self.assertIn("Estimated NAV: ₹1,500.00", messages[0])


if __name__ == "__main__":
    unittest.main()
