from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from kiteconnect import KiteConnect

from signal_streaming.telegram_notifier import format_date_long, notify
from signal_streaming.vps_autologin import read_credentials


IST = ZoneInfo("Asia/Kolkata")
SCHEMA_VERSION = 4


SUMMARY_FIELDS = [
    "schema_version",
    "snapshot_date_ist",
    "snapshot_at_utc",
    "holdings_count",
    "total_quantity",
    "market_value",
    "same_day_cnc_market_value",
    "investment_value",
    "unrealized_pnl",
    "market_pnl_today",
    "equity_available_cash",
    "equity_live_balance",
    "account_value",
    "equity_opening_balance",
    "equity_collateral",
    "equity_utilised_debits",
    "equity_delivery_blocked",
    "pending_order_cash_blocked",
    "orders_count",
    "trades_count",
    "net_positions_count",
    "day_positions_count",
]

HOLDING_FIELDS = [
    "snapshot_date_ist",
    "snapshot_at_utc",
    "tradingsymbol",
    "exchange",
    "isin",
    "product",
    "instrument_token",
    "quantity",
    "t1_quantity",
    "total_quantity",
    "net_quantity",
    "used_quantity",
    "authorised_quantity",
    "opening_quantity",
    "collateral_quantity",
    "average_price",
    "last_price",
    "close_price",
    "market_value",
    "investment_value",
    "pnl",
    "day_change",
    "day_change_percentage",
    "discrepancy",
]

POSITION_FIELDS = [
    "snapshot_date_ist",
    "snapshot_at_utc",
    "position_set",
    "tradingsymbol",
    "exchange",
    "product",
    "instrument_token",
    "quantity",
    "overnight_quantity",
    "multiplier",
    "average_price",
    "close_price",
    "last_price",
    "value",
    "pnl",
    "m2m",
    "unrealised",
    "realised",
    "buy_quantity",
    "buy_price",
    "buy_value",
    "sell_quantity",
    "sell_price",
    "sell_value",
]

ORDER_FIELDS = [
    "snapshot_date_ist",
    "snapshot_at_utc",
    "order_id",
    "parent_order_id",
    "exchange_order_id",
    "status",
    "status_message",
    "tradingsymbol",
    "exchange",
    "transaction_type",
    "product",
    "order_type",
    "variety",
    "validity",
    "quantity",
    "filled_quantity",
    "pending_quantity",
    "cancelled_quantity",
    "price",
    "average_price",
    "trigger_price",
    "order_timestamp",
    "exchange_timestamp",
    "tag",
]

TRADE_FIELDS = [
    "snapshot_date_ist",
    "snapshot_at_utc",
    "trade_id",
    "order_id",
    "exchange_order_id",
    "tradingsymbol",
    "exchange",
    "transaction_type",
    "product",
    "quantity",
    "average_price",
    "fill_timestamp",
    "order_timestamp",
    "exchange_timestamp",
]

ACTIVE_ORDER_STATUSES = {
    "OPEN",
    "TRIGGER PENDING",
    "AMO REQ RECEIVED",
    "PUT ORDER REQ RECEIVED",
    "VALIDATION PENDING",
    "MODIFY VALIDATION PENDING",
    "MODIFY PENDING",
    "CANCEL PENDING",
}


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _integer(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def calculate_account_value(
    holdings_market_value: Any,
    live_balance: Any,
    same_day_cnc_market_value: Any,
    delivery_blocked: Any = 0,
    pending_order_cash_blocked: Any = 0,
) -> float:
    """Calculate the marked account value for the supported CNC workflow."""
    return round(
        _number(holdings_market_value)
        + _number(live_balance)
        + _number(same_day_cnc_market_value)
        + _number(delivery_blocked)
        + _number(pending_order_cash_blocked),
        2,
    )


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(
            payload,
            handle,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        handle.write("\n")
    temp.chmod(0o600)
    os.replace(temp, path)


def _replace_date_rows(
    path: Path,
    snapshot_date: str,
    rows: Iterable[dict[str, Any]],
    fieldnames: list[str],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    retained: list[dict[str, Any]] = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as handle:
            retained = [
                row
                for row in csv.DictReader(handle)
                if row.get("snapshot_date_ist") != snapshot_date
            ]

    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fieldnames,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(retained)
        writer.writerows(rows)
    temp.chmod(0o600)
    os.replace(temp, path)


def _holding_row(
    holding: dict[str, Any],
    snapshot_date: str,
    snapshot_at: str,
) -> dict[str, Any]:
    quantity = _integer(holding.get("quantity"))
    t1_quantity = _integer(holding.get("t1_quantity"))
    used_quantity = _integer(holding.get("used_quantity"))
    total_quantity = quantity + t1_quantity
    # Kite's holdings quantity is already reduced after a same-day sale.
    # used_quantity is audit metadata and must not be subtracted again.
    net_quantity = max(quantity, 0) + max(t1_quantity, 0)
    average_price = _number(holding.get("average_price"))
    last_price = _number(holding.get("last_price"))
    return {
        "snapshot_date_ist": snapshot_date,
        "snapshot_at_utc": snapshot_at,
        "tradingsymbol": _text(holding.get("tradingsymbol")),
        "exchange": _text(holding.get("exchange")),
        "isin": _text(holding.get("isin")),
        "product": _text(holding.get("product")),
        "instrument_token": _text(holding.get("instrument_token")),
        "quantity": quantity,
        "t1_quantity": t1_quantity,
        "total_quantity": total_quantity,
        "net_quantity": net_quantity,
        "used_quantity": used_quantity,
        "authorised_quantity": _integer(
            holding.get("authorised_quantity")
        ),
        "opening_quantity": _integer(holding.get("opening_quantity")),
        "collateral_quantity": _integer(
            holding.get("collateral_quantity")
        ),
        "average_price": round(average_price, 6),
        "last_price": round(last_price, 6),
        "close_price": round(_number(holding.get("close_price")), 6),
        "market_value": round(net_quantity * last_price, 2),
        "investment_value": round(net_quantity * average_price, 2),
        "pnl": round(_number(holding.get("pnl")), 2),
        "day_change": round(_number(holding.get("day_change")), 6),
        "day_change_percentage": round(
            _number(holding.get("day_change_percentage")),
            6,
        ),
        "discrepancy": bool(holding.get("discrepancy", False)),
    }


def _same_day_cnc_market_value(positions: dict[str, Any]) -> float:
    """Value CNC purchases that have not moved into holdings yet."""
    market_value = 0.0
    for item in positions.get("net", []) or []:
        if _text(item.get("product")).upper() != "CNC":
            continue
        if _text(item.get("exchange")).upper() not in {"NSE", "BSE"}:
            continue
        if _integer(item.get("overnight_quantity")) != 0:
            continue

        quantity = _integer(item.get("quantity"))
        if quantity <= 0:
            # Same-day sales are already reflected in holdings quantity and
            # the live cash balance, so the negative position is not added.
            continue

        multiplier = _number(item.get("multiplier")) or 1.0
        last_price = _number(item.get("last_price"))
        if last_price:
            market_value += quantity * multiplier * last_price
        else:
            market_value += _number(item.get("value")) + _number(
                item.get("pnl")
            )
    return round(market_value, 2)


def _pending_order_cash_blocked(
    orders: list[dict[str, Any]],
    utilised_debits: Any,
    delivery_blocked: Any = 0,
) -> float:
    """Return cash blocked by active CNC buy orders but not yet invested."""
    pending_notional = 0.0
    for order in orders:
        if _text(order.get("status")).upper() not in ACTIVE_ORDER_STATUSES:
            continue
        if _text(order.get("transaction_type")).upper() != "BUY":
            continue
        if _text(order.get("product")).upper() != "CNC":
            continue
        if _text(order.get("exchange")).upper() not in {"NSE", "BSE"}:
            continue
        pending_raw = order.get("pending_quantity")
        pending_quantity = _integer(
            order.get("quantity") if pending_raw is None else pending_raw
        )
        price = _number(order.get("price"))
        pending_notional += max(pending_quantity, 0) * max(price, 0)

    if pending_notional <= 0:
        return 0.0
    non_delivery_debits = max(
        _number(utilised_debits) - _number(delivery_blocked),
        0,
    )
    return round(min(pending_notional, non_delivery_debits), 2)


def _position_pnl(
    positions: dict[str, Any],
    position_set: str,
) -> float:
    return round(
        sum(
            _number(item.get("m2m"))
            for item in positions.get(position_set, []) or []
        ),
        2,
    )


def _position_rows(
    positions: dict[str, Any],
    snapshot_date: str,
    snapshot_at: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for position_set in ("net", "day"):
        for item in positions.get(position_set, []) or []:
            row = {
                "snapshot_date_ist": snapshot_date,
                "snapshot_at_utc": snapshot_at,
                "position_set": position_set,
            }
            for field in POSITION_FIELDS[3:]:
                row[field] = _text(item.get(field))
            rows.append(row)
    return rows


def _selected_rows(
    items: Iterable[dict[str, Any]],
    snapshot_date: str,
    snapshot_at: str,
    fieldnames: list[str],
) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        row = {
            "snapshot_date_ist": snapshot_date,
            "snapshot_at_utc": snapshot_at,
        }
        for field in fieldnames[2:]:
            row[field] = _text(item.get(field))
        rows.append(row)
    return rows


def capture_daily_ledger(
    api_key_file: Path,
    access_token_file: Path,
    ledger_dir: Path,
) -> dict[str, Any]:
    ledger_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    ledger_dir.chmod(0o700)
    lock_path = ledger_dir / ".daily_ledger.lock"

    with lock_path.open("a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        lock_path.chmod(0o600)

        now_utc = datetime.now(timezone.utc)
        now_ist = now_utc.astimezone(IST)
        snapshot_date = now_ist.date().isoformat()
        snapshot_at = now_utc.isoformat()

        try:
            api_key, _, _, _, _ = read_credentials(api_key_file)
            access_token = access_token_file.read_text(
                encoding="utf-8"
            ).strip()
            kite = KiteConnect(api_key=api_key)
            kite.set_access_token(access_token)

            holdings = kite.holdings()
            positions = kite.positions()
            margins = kite.margins()
            orders = kite.orders()
            trades = kite.trades()

            holding_rows = [
                _holding_row(item, snapshot_date, snapshot_at)
                for item in holdings
            ]
            position_rows = _position_rows(
                positions,
                snapshot_date,
                snapshot_at,
            )
            order_rows = _selected_rows(
                orders,
                snapshot_date,
                snapshot_at,
                ORDER_FIELDS,
            )
            trade_rows = _selected_rows(
                trades,
                snapshot_date,
                snapshot_at,
                TRADE_FIELDS,
            )

            equity = margins.get("equity", {}) or {}
            available = equity.get("available", {}) or {}
            utilised = equity.get("utilised", {}) or {}
            holdings_market_value = round(
                sum(_number(row["market_value"]) for row in holding_rows),
                2,
            )
            equity_available_cash = round(
                _number(available.get("cash")),
                2,
            )
            equity_live_balance = round(
                _number(available.get("live_balance")),
                2,
            )
            same_day_cnc_market_value = _same_day_cnc_market_value(
                positions
            )
            equity_delivery_blocked = round(
                max(_number(utilised.get("delivery")), 0),
                2,
            )
            pending_order_cash_blocked = _pending_order_cash_blocked(
                orders,
                utilised.get("debits"),
                equity_delivery_blocked,
            )
            holdings_day_pnl = round(
                sum(
                    _number(row["net_quantity"])
                    * _number(row["day_change"])
                    for row in holding_rows
                ),
                2,
            )
            positions_day_pnl = _position_pnl(positions, "day")
            summary_row = {
                "schema_version": SCHEMA_VERSION,
                "snapshot_date_ist": snapshot_date,
                "snapshot_at_utc": snapshot_at,
                "holdings_count": len(holding_rows),
                "total_quantity": sum(
                    _integer(row["net_quantity"])
                    for row in holding_rows
                ),
                "market_value": holdings_market_value,
                "same_day_cnc_market_value": same_day_cnc_market_value,
                "investment_value": round(
                    sum(
                        _number(row["investment_value"])
                        for row in holding_rows
                    ),
                    2,
                ),
                "unrealized_pnl": round(
                    sum(_number(row["pnl"]) for row in holding_rows),
                    2,
                ),
                "market_pnl_today": round(
                    holdings_day_pnl + positions_day_pnl,
                    2,
                ),
                "equity_available_cash": equity_available_cash,
                "equity_live_balance": equity_live_balance,
                "account_value": calculate_account_value(
                    holdings_market_value,
                    equity_live_balance,
                    same_day_cnc_market_value,
                    equity_delivery_blocked,
                    pending_order_cash_blocked,
                ),
                "equity_opening_balance": round(
                    _number(available.get("opening_balance")), 2
                ),
                "equity_collateral": round(
                    _number(available.get("collateral")), 2
                ),
                "equity_utilised_debits": round(
                    _number(utilised.get("debits")), 2
                ),
                "equity_delivery_blocked": equity_delivery_blocked,
                "pending_order_cash_blocked": pending_order_cash_blocked,
                "orders_count": len(order_rows),
                "trades_count": len(trade_rows),
                "net_positions_count": len(
                    positions.get("net", []) or []
                ),
                "day_positions_count": len(
                    positions.get("day", []) or []
                ),
            }

            _replace_date_rows(
                ledger_dir / "daily_account_summary.csv",
                snapshot_date,
                [summary_row],
                SUMMARY_FIELDS,
            )
            _replace_date_rows(
                ledger_dir / "daily_holdings.csv",
                snapshot_date,
                holding_rows,
                HOLDING_FIELDS,
            )
            _replace_date_rows(
                ledger_dir / "daily_positions.csv",
                snapshot_date,
                position_rows,
                POSITION_FIELDS,
            )
            _replace_date_rows(
                ledger_dir / "daily_orders.csv",
                snapshot_date,
                order_rows,
                ORDER_FIELDS,
            )
            _replace_date_rows(
                ledger_dir / "daily_trades.csv",
                snapshot_date,
                trade_rows,
                TRADE_FIELDS,
            )
            _atomic_json(
                ledger_dir / "raw" / f"{snapshot_date}.json",
                {
                    "schema_version": SCHEMA_VERSION,
                    "snapshot_date_ist": snapshot_date,
                    "snapshot_at_utc": snapshot_at,
                    "summary": summary_row,
                    "holdings": holdings,
                    "positions": positions,
                    "margins": margins,
                    "orders": orders,
                    "trades": trades,
                },
            )

            total_blocked_cash = (
                equity_delivery_blocked + pending_order_cash_blocked
            )
            blocked_cash_line = (
                f"Temporarily blocked cash: ₹{total_blocked_cash:,.2f}\n"
                if total_blocked_cash
                else ""
            )
            notify(
                "Today's account summary\n\n"
                f"Date: {format_date_long(snapshot_date)}\n"
                f"Current account value: ₹"
                f"{summary_row['account_value']:,.2f}\n"
                f"Settled holdings: ₹{summary_row['market_value']:,.2f}\n"
                f"Today's CNC positions: ₹"
                f"{summary_row['same_day_cnc_market_value']:,.2f}\n"
                f"Current cash balance: ₹"
                f"{summary_row['equity_live_balance']:,.2f}\n"
                f"{blocked_cash_line}"
                f"Market P&L today: ₹"
                f"{summary_row['market_pnl_today']:,.2f}\n"
                f"Orders: {len(order_rows)} | Trades: {len(trade_rows)}"
            )
            return summary_row
        except Exception as exc:
            notify(
                "The daily account ledger could not be prepared\n\n"
                f"Ledger date: {format_date_long(snapshot_date)}\n"
                f"Reason category: {type(exc).__name__}\n"
                "Please check the daily-ledger service log on Jarvis."
            )
            raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Capture an idempotent daily Kite account ledger."
    )
    parser.add_argument("--api-key-file", default="api_key.txt")
    parser.add_argument("--access-token-file", default="access_token.txt")
    parser.add_argument("--ledger-dir", default="ledger")
    args = parser.parse_args()

    summary = capture_daily_ledger(
        Path(args.api_key_file),
        Path(args.access_token_file),
        Path(args.ledger_dir),
    )
    print(
        "Daily ledger captured for "
        f"{summary['snapshot_date_ist']} "
        f"({summary['holdings_count']} holdings)"
    )


if __name__ == "__main__":
    main()
