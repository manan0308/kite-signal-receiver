from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from signal_streaming.daily_ledger import (
    HOLDING_FIELDS,
    SCHEMA_VERSION,
    SUMMARY_FIELDS,
    _holding_row,
    _number,
    _pending_order_cash_blocked,
    _position_pnl,
    _same_day_cnc_market_value,
    calculate_account_value,
)


def _write_csv(
    path: Path,
    fieldnames: list[str],
    rows: list[dict[str, Any]],
) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fieldnames,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)
    temp.chmod(0o600)
    os.replace(temp, path)


def rebuild(ledger_dir: Path) -> int:
    summary_rows: list[dict[str, Any]] = []
    holding_rows: list[dict[str, Any]] = []
    for path in sorted((ledger_dir / "raw").glob("*.json")):
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        snapshot_date = str(
            payload.get("snapshot_date_ist") or path.stem
        )
        snapshot_at = str(payload.get("snapshot_at_utc") or "")
        holdings = payload.get("holdings", []) or []
        positions = payload.get("positions", {}) or {}
        margins = payload.get("margins", {}) or {}
        orders = payload.get("orders", []) or []
        trades = payload.get("trades", []) or []

        current_holding_rows = [
            _holding_row(item, snapshot_date, snapshot_at)
            for item in holdings
        ]
        holding_rows.extend(current_holding_rows)
        equity = margins.get("equity", {}) or {}
        available = equity.get("available", {}) or {}
        utilised = equity.get("utilised", {}) or {}
        holdings_value = round(
            sum(_number(item["market_value"]) for item in current_holding_rows),
            2,
        )
        same_day_value = _same_day_cnc_market_value(positions)
        live_balance = round(_number(available.get("live_balance")), 2)
        delivery_blocked = round(
            max(_number(utilised.get("delivery")), 0),
            2,
        )
        pending_cash = _pending_order_cash_blocked(
            orders,
            utilised.get("debits"),
            delivery_blocked,
        )
        holdings_day_pnl = sum(
            _number(item["net_quantity"]) * _number(item["day_change"])
            for item in current_holding_rows
        )

        summary = dict(payload.get("summary", {}) or {})
        summary.update(
            {
                "schema_version": SCHEMA_VERSION,
                "snapshot_date_ist": snapshot_date,
                "snapshot_at_utc": snapshot_at,
                "holdings_count": len(current_holding_rows),
                "total_quantity": sum(
                    int(item["net_quantity"]) for item in current_holding_rows
                ),
                "market_value": holdings_value,
                "same_day_cnc_market_value": same_day_value,
                "investment_value": round(
                    sum(
                        _number(item["investment_value"])
                        for item in current_holding_rows
                    ),
                    2,
                ),
                "unrealized_pnl": round(
                    sum(_number(item["pnl"]) for item in current_holding_rows),
                    2,
                ),
                "market_pnl_today": round(
                    holdings_day_pnl + _position_pnl(positions, "day"),
                    2,
                ),
                "equity_available_cash": round(
                    _number(available.get("cash")),
                    2,
                ),
                "equity_live_balance": live_balance,
                "account_value": calculate_account_value(
                    holdings_value,
                    live_balance,
                    same_day_value,
                    delivery_blocked,
                    pending_cash,
                ),
                "equity_opening_balance": round(
                    _number(available.get("opening_balance")),
                    2,
                ),
                "equity_collateral": round(
                    _number(available.get("collateral")),
                    2,
                ),
                "equity_utilised_debits": round(
                    _number(utilised.get("debits")),
                    2,
                ),
                "equity_delivery_blocked": delivery_blocked,
                "pending_order_cash_blocked": pending_cash,
                "orders_count": len(orders),
                "trades_count": len(trades),
                "net_positions_count": len(positions.get("net", []) or []),
                "day_positions_count": len(positions.get("day", []) or []),
            }
        )
        summary_rows.append(summary)

    _write_csv(
        ledger_dir / "daily_account_summary.csv",
        SUMMARY_FIELDS,
        summary_rows,
    )
    _write_csv(
        ledger_dir / "daily_holdings.csv",
        HOLDING_FIELDS,
        holding_rows,
    )
    return len(summary_rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rebuild corrected account and holdings CSVs from raw JSON."
    )
    parser.add_argument("--ledger-dir", default="ledger")
    args = parser.parse_args()
    count = rebuild(Path(args.ledger_dir))
    print(f"Rebuilt {count} daily ledger summaries")


if __name__ == "__main__":
    main()
