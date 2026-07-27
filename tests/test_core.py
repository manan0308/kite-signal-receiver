from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
