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


if __name__ == "__main__":
    unittest.main()
