from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from signal_streaming.portfolio_analytics import (
    build_dashboard_payload,
    xirr,
)


class PortfolioAnalyticsTests(unittest.TestCase):
    def test_xirr_matches_one_year_return(self) -> None:
        result = xirr(
            [
                (date(2025, 1, 1), -1_000),
                (date(2026, 1, 1), 1_100),
            ]
        )
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result or 0, 0.10, places=7)

    def test_same_day_account_snapshot_is_honest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger_dir = Path(directory)
            raw_dir = ledger_dir / "raw"
            raw_dir.mkdir()
            (ledger_dir / "daily_account_summary.csv").write_text(
                "schema_version,snapshot_date_ist,snapshot_at_utc,"
                "market_value,same_day_cnc_market_value,"
                "market_pnl_today,equity_live_balance,account_value,"
                "orders_count,trades_count\n"
                "3,2026-07-27,2026-07-27T10:35:02+00:00,"
                "0,917.71,0.47,26082.76,27000.47,8,7\n",
                encoding="utf-8",
            )
            (raw_dir / "2026-07-27.json").write_text(
                json.dumps(
                    {
                        "snapshot_date_ist": "2026-07-27",
                        "holdings": [],
                        "margins": {
                            "equity": {
                                "available": {
                                    "intraday_payin": 27_000,
                                    "live_balance": 26_082.76,
                                },
                                "utilised": {"payout": 0},
                            }
                        },
                        "positions": {
                            "net": [
                                {
                                    "tradingsymbol": "ETF1",
                                    "exchange": "NSE",
                                    "product": "CNC",
                                    "quantity": 1,
                                    "overnight_quantity": 0,
                                    "multiplier": 1,
                                    "last_price": 917.71,
                                    "pnl": 0.47,
                                }
                            ],
                            "day": [],
                        },
                        "trades": [],
                    }
                ),
                encoding="utf-8",
            )

            payload = build_dashboard_payload(ledger_dir)

            self.assertEqual(payload["status"], "ok")
            self.assertEqual(
                payload["metrics"]["account_value"],
                27_000.47,
            )
            self.assertEqual(
                payload["metrics"]["net_contributions"],
                27_000,
            )
            self.assertEqual(payload["metrics"]["profit"], 0.47)
            self.assertAlmostEqual(
                payload["metrics"]["absolute_return"] or 0,
                0.47 / 27_000,
            )
            self.assertIsNone(payload["metrics"]["xirr"])
            self.assertEqual(payload["coverage"]["snapshot_count"], 1)
            self.assertEqual(
                {item["symbol"] for item in payload["allocation"]},
                {"ETF1", "Cash"},
            )

    def test_blocked_cash_and_overnight_withdrawal_are_corrected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger_dir = Path(directory)
            raw_dir = ledger_dir / "raw"
            raw_dir.mkdir()
            (ledger_dir / "daily_account_summary.csv").write_text(
                "schema_version,snapshot_date_ist,snapshot_at_utc,"
                "market_value,same_day_cnc_market_value,market_pnl_today,"
                "equity_live_balance,account_value,orders_count,trades_count\n"
                "3,2026-08-07,2026-08-07T10:35:00+00:00,"
                "16782.4,0,125.12,10529.3,27311.7,1,0\n"
                "3,2026-08-10,2026-08-10T10:35:00+00:00,"
                "16941.52,747.48,157.64,15936.4,33625.4,2,1\n"
                "3,2026-08-14,2026-08-14T10:35:00+00:00,"
                "15763.86,0,-53.04,29855.46,45619.32,4,1\n",
                encoding="utf-8",
            )

            common_positions = {"net": [], "day": []}
            (raw_dir / "2026-08-07.json").write_text(
                json.dumps(
                    {
                        "snapshot_date_ist": "2026-08-07",
                        "summary": {"account_value": 27_311.7},
                        "holdings": [
                            {
                                "tradingsymbol": "GOLDBEES",
                                "quantity": 136,
                                "t1_quantity": 0,
                                "used_quantity": 0,
                                "last_price": 123.4,
                            }
                        ],
                        "positions": common_positions,
                        "orders": [],
                        "trades": [],
                        "margins": {
                            "equity": {
                                "available": {
                                    "live_balance": 10_529.3,
                                    "opening_balance": 10_529.3,
                                },
                                "utilised": {
                                    "delivery": 0,
                                    "debits": 0,
                                    "payout": 0,
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            (raw_dir / "2026-08-10.json").write_text(
                json.dumps(
                    {
                        "snapshot_date_ist": "2026-08-10",
                        "summary": {"account_value": 33_625.4},
                        "holdings": [
                            {
                                "tradingsymbol": "GOLDBEES",
                                "quantity": 136,
                                "t1_quantity": 0,
                                "used_quantity": 0,
                                "last_price": 124.57,
                            }
                        ],
                        "positions": {
                            "net": [
                                {
                                    "tradingsymbol": "GOLDBEES",
                                    "exchange": "NSE",
                                    "product": "CNC",
                                    "quantity": 6,
                                    "overnight_quantity": 0,
                                    "last_price": 124.58,
                                }
                            ],
                            "day": [],
                        },
                        "orders": [],
                        "trades": [],
                        "margins": {
                            "equity": {
                                "available": {
                                    "live_balance": 15_936.4,
                                    "opening_balance": 0,
                                    "intraday_payin": 16_684,
                                },
                                "utilised": {
                                    "delivery": 0,
                                    "debits": 747.6,
                                    "payout": 0,
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            (raw_dir / "2026-08-14.json").write_text(
                json.dumps(
                    {
                        "snapshot_date_ist": "2026-08-14",
                        "summary": {"account_value": 45_619.32},
                        "holdings": [
                            {
                                "tradingsymbol": "GOLDBEES",
                                "exchange": "NSE",
                                "quantity": 132,
                                "t1_quantity": 0,
                                "used_quantity": 6,
                                "last_price": 125.11,
                            }
                        ],
                        "positions": common_positions,
                        "orders": [
                            {
                                "tradingsymbol": "MON100",
                                "exchange": "NSE",
                                "product": "CNC",
                                "transaction_type": "BUY",
                                "status": "OPEN",
                                "pending_quantity": 22,
                                "price": 332.6,
                            }
                        ],
                        "trades": [],
                        "margins": {
                            "equity": {
                                "available": {
                                    "live_balance": 29_855.46,
                                    "opening_balance": 36_422,
                                },
                                "utilised": {
                                    "delivery": 0,
                                    "debits": 6_566.54,
                                    "payout": 0,
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            payload = build_dashboard_payload(ledger_dir)

            withdrawal = next(
                item
                for item in payload["cashflows"]
                if item["date"] == "2026-08-10"
            )
            self.assertEqual(withdrawal["contribution"], 16_684)
            self.assertEqual(withdrawal["withdrawal"], 10_529.3)
            latest = payload["latest"]
            self.assertEqual(latest["blocked_cash"], 6_566.54)
            self.assertEqual(latest["value"], 52_185.86)
            self.assertEqual(
                payload["coverage"]["cashflow_quality"],
                "includes_inferred_withdrawals",
            )


if __name__ == "__main__":
    unittest.main()
