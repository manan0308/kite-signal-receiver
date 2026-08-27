from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from signal_streaming.daily_ledger import (
    _holding_row,
    calculate_account_value,
    capture_daily_ledger,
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

    def order_history(self, order_id: str) -> list[dict]:
        return [
            {
                "order_id": order_id,
                "status": "COMPLETE",
                "filled_quantity": self.orders[-1][2],
                "pending_quantity": 0,
                "average_price": 100,
            }
        ]


class FakeRejectedKite(FakeKite):
    def order_history(self, order_id: str) -> list[dict]:
        return [
            {
                "order_id": order_id,
                "status": "REJECTED",
                "filled_quantity": 0,
                "pending_quantity": self.orders[-1][2],
                "status_message": (
                    "This order was placed outside the circuit limits of "
                    "219.37 - 329.05."
                ),
            }
        ]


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


class FakeSameDayCncLedgerKite(FakeLedgerKite):
    prices = [118.62, 179.94, 115.19, 237.47, 266.49]
    pnls = [-0.16, 0.20, 0.0, 0.05, 0.38]

    def holdings(self) -> list[dict]:
        return []

    def positions(self) -> dict:
        rows = [
            {
                "tradingsymbol": f"ETF{index}",
                "exchange": "NSE",
                "product": "CNC",
                "quantity": 1,
                "overnight_quantity": 0,
                "multiplier": 1,
                "last_price": price,
                "m2m": pnl,
                "pnl": pnl,
            }
            for index, (price, pnl) in enumerate(
                zip(self.prices, self.pnls, strict=True),
                start=1,
            )
        ]
        return {"net": rows, "day": rows}

    def margins(self) -> dict:
        return {
            "equity": {
                "available": {
                    "cash": 0,
                    "live_balance": 26_082.76,
                    "opening_balance": 0,
                    "intraday_payin": 27_000,
                    "collateral": 0,
                },
                "utilised": {"debits": 917.24},
                "net": 26_082.76,
            }
        }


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
                "status": "completed",
                "attempted_orders": 1,
                "trades": {"GOLDBEES": 1},
            },
        )
        self.assertIn("Order completed in Kite", message)
        self.assertIn("Buy 1 unit of GOLDBEES", message)
        self.assertIn("27th July, 2026 (Monday)", message)

    def test_account_value_calculation(self) -> None:
        self.assertEqual(
            calculate_account_value(1_000, 500, 250.25),
            1_750.25,
        )

    def test_used_quantity_is_not_subtracted_again(self) -> None:
        row = _holding_row(
            {
                "tradingsymbol": "GOLDBEES",
                "quantity": 598,
                "t1_quantity": 50,
                "used_quantity": 18,
                "last_price": 100,
            },
            "2026-08-27",
            "2026-08-27T10:35:00+00:00",
        )
        self.assertEqual(row["net_quantity"], 648)
        self.assertEqual(row["market_value"], 64_800)

    def test_mixed_order_notification_lists_each_outcome(self) -> None:
        message = signal_result_notification(
            {
                "signal_id": "mixed-order",
                "signal_date": "2026-08-27",
            },
            {
                "status": "partial_or_failed",
                "attempted_orders": 2,
                "trades": {"GOLDBEES": -18, "MON100": 40},
                "placed_orders": [
                    {
                        "symbol": "GOLDBEES",
                        "transaction": "SELL",
                        "requested_qty": 18,
                        "filled_qty": 18,
                        "pending_qty": 0,
                        "broker_status": "COMPLETE",
                        "average_price": 129.91,
                    },
                    {
                        "symbol": "MON100",
                        "transaction": "BUY",
                        "requested_qty": 40,
                        "filled_qty": 0,
                        "pending_qty": 40,
                        "broker_status": "REJECTED",
                        "status_message": "Outside the circuit limits.",
                    },
                ],
            },
        )
        self.assertIn(
            "Some orders completed; others need attention",
            message,
        )
        self.assertIn(
            "Completed: Sold 18 units of GOLDBEES at an average price of "
            "₹129.91",
            message,
        )
        self.assertIn("Rejected: Buy 40 units of MON100", message)
        self.assertIn("Reason: Outside the circuit limits.", message)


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
        self.assertEqual(result["status"], "completed")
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

    def test_broker_rejection_is_reported(self) -> None:
        fake = FakeRejectedKite()
        self.executor._kite = lambda: fake
        result = self.executor.execute(
            {
                "type": "manual_order",
                "signal_id": "test-rejected",
                "symbol": "NIF100BEES",
                "transaction_type": "BUY",
                "quantity": 1,
            }
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(
            result["placed_orders"][0]["broker_status"],
            "REJECTED",
        )
        message = signal_result_notification(
            {
                "signal_id": "test-rejected",
                "created_at_utc": "2026-08-25T09:40:52+00:00",
            },
            result,
        )
        self.assertIn("Order rejected by Kite", message)
        self.assertIn("circuit limits", message)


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
    def test_account_value_is_saved_and_sent_in_one_summary(self) -> None:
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

            self.assertEqual(summary["account_value"], 1_500.0)
            summary_csv = (
                ledger_dir / "daily_account_summary.csv"
            ).read_text(encoding="utf-8")
            self.assertIn("account_value", summary_csv)
            raw = next((ledger_dir / "raw").glob("*.json"))
            self.assertEqual(
                json.loads(raw.read_text(encoding="utf-8"))[
                    "summary"
                ]["account_value"],
                1_500.0,
            )
            self.assertEqual(len(messages), 1)
            self.assertIn(
                "Current account value: ₹1,500.00",
                messages[0],
            )

    def test_same_day_cnc_positions_are_included(self) -> None:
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
                    return_value=FakeSameDayCncLedgerKite(),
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

            self.assertEqual(summary["market_value"], 0)
            self.assertEqual(
                summary["same_day_cnc_market_value"],
                917.71,
            )
            self.assertEqual(summary["equity_live_balance"], 26_082.76)
            self.assertEqual(summary["account_value"], 27_000.47)
            self.assertEqual(summary["market_pnl_today"], 0.47)
            self.assertEqual(len(messages), 1)
            self.assertIn(
                "Current account value: ₹27,000.47",
                messages[0],
            )


if __name__ == "__main__":
    unittest.main()
