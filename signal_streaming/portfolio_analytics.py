from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _integer(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _round(value: float) -> float:
    return round(value, 2)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def xnpv(
    rate: float,
    cashflows: Iterable[tuple[date, float]],
) -> float:
    flows = list(cashflows)
    if not flows or rate <= -1:
        return math.inf
    origin = min(item[0] for item in flows)
    return sum(
        amount / ((1 + rate) ** ((flow_date - origin).days / 365.0))
        for flow_date, amount in flows
    )


def xirr(
    cashflows: Iterable[tuple[date, float]],
) -> float | None:
    flows = sorted(cashflows)
    if (
        len(flows) < 2
        or not any(amount < 0 for _, amount in flows)
        or not any(amount > 0 for _, amount in flows)
        or flows[0][0] == flows[-1][0]
    ):
        return None

    low = -0.999999
    high = 10.0
    low_value = xnpv(low, flows)
    high_value = xnpv(high, flows)
    while low_value * high_value > 0 and high < 1_000_000:
        high *= 10
        high_value = xnpv(high, flows)
    if low_value * high_value > 0:
        return None

    for _ in range(240):
        midpoint = (low + high) / 2
        value = xnpv(midpoint, flows)
        if abs(value) < 1e-8:
            return midpoint
        if low_value * value <= 0:
            high = midpoint
        else:
            low = midpoint
            low_value = value
    return (low + high) / 2


def _summary_value(row: dict[str, str]) -> float:
    account_value = row.get("account_value")
    if account_value not in (None, ""):
        return _number(account_value)
    return _number(row.get("account_nav_estimate"))


def load_snapshots(ledger_dir: Path) -> list[dict[str, Any]]:
    rows = _read_csv(ledger_dir / "daily_account_summary.csv")
    snapshots: list[dict[str, Any]] = []
    for row in rows:
        snapshot_date = row.get("snapshot_date_ist", "")
        try:
            date.fromisoformat(snapshot_date)
        except ValueError:
            continue
        value = _summary_value(row)
        if value <= 0:
            continue
        snapshots.append(
            {
                "date": snapshot_date,
                "timestamp": row.get("snapshot_at_utc", ""),
                "value": _round(value),
                "settled_holdings": _round(
                    _number(row.get("market_value"))
                ),
                "same_day_cnc": _round(
                    _number(row.get("same_day_cnc_market_value"))
                ),
                "cash_balance": _round(
                    _number(
                        row.get("equity_live_balance")
                        or row.get("equity_available_cash")
                    )
                ),
                "market_pnl": _round(
                    _number(
                        row.get("market_pnl_today")
                        or row.get("day_pnl_estimate")
                    )
                ),
                "orders": _integer(row.get("orders_count")),
                "trades": _integer(row.get("trades_count")),
            }
        )
    snapshots.sort(key=lambda item: item["date"])
    return snapshots


def load_cashflows(ledger_dir: Path) -> list[dict[str, Any]]:
    by_date: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "contribution": 0.0,
            "withdrawal": 0.0,
            "sources": set(),
        }
    )
    for path in sorted((ledger_dir / "raw").glob("*.json")):
        payload = _read_json(path)
        snapshot_date = str(
            payload.get("snapshot_date_ist")
            or payload.get("summary", {}).get("snapshot_date_ist")
            or path.stem
        )
        try:
            date.fromisoformat(snapshot_date)
        except ValueError:
            continue
        equity = payload.get("margins", {}).get("equity", {}) or {}
        available = equity.get("available", {}) or {}
        utilised = equity.get("utilised", {}) or {}
        contribution = max(_number(available.get("intraday_payin")), 0)
        withdrawal = max(_number(utilised.get("payout")), 0)
        if contribution or withdrawal:
            item = by_date[snapshot_date]
            item["contribution"] += contribution
            item["withdrawal"] += withdrawal
            item["sources"].add("Kite daily snapshot")

    for row in _read_csv(ledger_dir / "manual_cashflows.csv"):
        flow_date = row.get("date", "")
        try:
            date.fromisoformat(flow_date)
        except ValueError:
            continue
        amount = _number(row.get("amount"))
        kind = row.get("type", "contribution").strip().lower()
        item = by_date[flow_date]
        if kind == "withdrawal":
            item["withdrawal"] += abs(amount)
        else:
            item["contribution"] += abs(amount)
        item["sources"].add(row.get("note") or "Manual cash flow")

    result = []
    for flow_date, item in sorted(by_date.items()):
        net = item["contribution"] - item["withdrawal"]
        result.append(
            {
                "date": flow_date,
                "contribution": _round(item["contribution"]),
                "withdrawal": _round(item["withdrawal"]),
                "net": _round(net),
                "source": ", ".join(sorted(item["sources"])),
            }
        )
    return result


def _latest_raw(ledger_dir: Path, snapshot_date: str) -> dict[str, Any]:
    return _read_json(ledger_dir / "raw" / f"{snapshot_date}.json")


def _asset_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    assets: dict[tuple[str, str], dict[str, Any]] = {}
    for item in payload.get("holdings", []) or []:
        quantity = max(
            _integer(item.get("quantity"))
            + _integer(item.get("t1_quantity"))
            - _integer(item.get("used_quantity")),
            0,
        )
        last_price = _number(item.get("last_price"))
        value = quantity * last_price
        if quantity <= 0 or value <= 0:
            continue
        key = (
            str(item.get("exchange") or ""),
            str(item.get("tradingsymbol") or ""),
        )
        assets[key] = {
            "symbol": key[1],
            "exchange": key[0],
            "quantity": quantity,
            "last_price": _round(last_price),
            "value": _round(value),
            "pnl": _round(_number(item.get("pnl"))),
            "status": "Settled",
        }

    for item in payload.get("positions", {}).get("net", []) or []:
        if str(item.get("product") or "").upper() != "CNC":
            continue
        if str(item.get("exchange") or "").upper() not in {"NSE", "BSE"}:
            continue
        if _integer(item.get("overnight_quantity")) != 0:
            continue
        quantity = _integer(item.get("quantity"))
        if quantity <= 0:
            continue
        multiplier = _number(item.get("multiplier")) or 1
        last_price = _number(item.get("last_price"))
        value = quantity * multiplier * last_price
        key = (
            str(item.get("exchange") or ""),
            str(item.get("tradingsymbol") or ""),
        )
        assets[key] = {
            "symbol": key[1],
            "exchange": key[0],
            "quantity": quantity,
            "last_price": _round(last_price),
            "value": _round(value),
            "pnl": _round(_number(item.get("pnl"))),
            "status": "Bought today",
        }

    return sorted(
        assets.values(),
        key=lambda item: item["value"],
        reverse=True,
    )


def _trade_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in payload.get("trades", []) or []:
        rows.append(
            {
                "symbol": str(item.get("tradingsymbol") or ""),
                "exchange": str(item.get("exchange") or ""),
                "side": str(item.get("transaction_type") or ""),
                "quantity": _integer(item.get("quantity")),
                "price": _round(_number(item.get("average_price"))),
                "time": str(
                    item.get("fill_timestamp")
                    or item.get("exchange_timestamp")
                    or item.get("order_timestamp")
                    or ""
                ),
            }
        )
    return rows[-20:][::-1]


def _unitised_series(
    snapshots: list[dict[str, Any]],
    cashflows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    flow_by_date = {
        item["date"]: _number(item["net"]) for item in cashflows
    }
    units = 0.0
    unit_price = 100.0
    series = []
    for index, snapshot in enumerate(snapshots):
        value = _number(snapshot["value"])
        flow = flow_by_date.get(snapshot["date"], 0.0)
        if index == 0:
            capital = flow if flow > 0 else value
            units = capital / 100 if capital else 0
        elif flow and unit_price:
            units += flow / unit_price
        if units:
            unit_price = value / units
        series.append(
            {
                "date": snapshot["date"],
                "value": _round(value),
                "unit_price": round(unit_price, 6),
                "net_flow": _round(flow),
            }
        )
    return series


def build_dashboard_payload(ledger_dir: Path) -> dict[str, Any]:
    snapshots = load_snapshots(ledger_dir)
    cashflows = load_cashflows(ledger_dir)
    if not snapshots:
        return {
            "status": "waiting_for_data",
            "message": "No positive account snapshots are available yet.",
            "snapshots": [],
            "cashflows": cashflows,
        }

    latest = snapshots[-1]
    first = snapshots[0]
    raw = _latest_raw(ledger_dir, latest["date"])
    assets = _asset_rows(raw)
    trades = _trade_rows(raw)
    series = _unitised_series(snapshots, cashflows)

    contributions = sum(_number(item["contribution"]) for item in cashflows)
    withdrawals = sum(_number(item["withdrawal"]) for item in cashflows)
    net_contributions = contributions - withdrawals
    profit = _number(latest["value"]) - net_contributions
    absolute_return = (
        profit / net_contributions if net_contributions > 0 else None
    )

    investor_flows = [
        (
            date.fromisoformat(item["date"]),
            -_number(item["net"]),
        )
        for item in cashflows
        if _number(item["net"])
    ]
    investor_flows.append(
        (date.fromisoformat(latest["date"]), _number(latest["value"]))
    )
    annualised_return = xirr(investor_flows)

    unit_returns = []
    peak = 0.0
    max_drawdown = 0.0
    drawdown_series = []
    for index, item in enumerate(series):
        unit_price = _number(item["unit_price"])
        if index:
            previous = _number(series[index - 1]["unit_price"])
            if previous:
                unit_returns.append(unit_price / previous - 1)
        peak = max(peak, unit_price)
        drawdown = unit_price / peak - 1 if peak else 0
        max_drawdown = min(max_drawdown, drawdown)
        drawdown_series.append(
            {
                "date": item["date"],
                "drawdown": round(drawdown, 8),
            }
        )

    volatility = None
    if len(unit_returns) >= 2:
        mean = sum(unit_returns) / len(unit_returns)
        variance = sum(
            (item - mean) ** 2 for item in unit_returns
        ) / (len(unit_returns) - 1)
        volatility = math.sqrt(variance) * math.sqrt(252)

    sharpe = None
    if volatility and unit_returns:
        annual_return = (sum(unit_returns) / len(unit_returns)) * 252
        sharpe = annual_return / volatility

    allocation_assets = [
        {
            "symbol": item["symbol"],
            "value": item["value"],
        }
        for item in assets
    ]
    if _number(latest["cash_balance"]) > 0:
        allocation_assets.append(
            {
                "symbol": "Cash",
                "value": _round(_number(latest["cash_balance"])),
            }
        )
    allocation_total = sum(
        _number(item["value"]) for item in allocation_assets
    )
    allocation = [
        {
            "symbol": item["symbol"],
            "value": item["value"],
            "weight": (
                _number(item["value"]) / allocation_total
                if allocation_total
                else 0
            ),
        }
        for item in allocation_assets
    ]

    return {
        "status": "ok",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "coverage": {
            "start": first["date"],
            "end": latest["date"],
            "snapshot_count": len(snapshots),
            "day_count": (
                date.fromisoformat(latest["date"])
                - date.fromisoformat(first["date"])
            ).days,
        },
        "latest": latest,
        "metrics": {
            "account_value": _round(_number(latest["value"])),
            "net_contributions": _round(net_contributions),
            "profit": _round(profit),
            "absolute_return": absolute_return,
            "xirr": annualised_return,
            "max_drawdown": max_drawdown,
            "annualised_volatility": volatility,
            "sharpe": sharpe,
            "positive_days": sum(1 for item in unit_returns if item > 0),
            "negative_days": sum(1 for item in unit_returns if item < 0),
        },
        "series": series,
        "drawdowns": drawdown_series,
        "cashflows": cashflows,
        "assets": assets,
        "allocation": allocation,
        "trades": trades,
    }
