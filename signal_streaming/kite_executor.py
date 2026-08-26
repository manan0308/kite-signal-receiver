from __future__ import annotations

import csv
import json
import logging
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from kiteconnect import KiteConnect
from kiteconnect.exceptions import PermissionException


TERMINAL_ORDER_STATUSES = {"COMPLETE", "REJECTED", "CANCELLED"}


def load_json(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class KiteSignalExecutor:
    def __init__(self, config: Mapping[str, Any]):
        self.config = config
        self.executor_config = config.get("executor", {})
        self.dry_run = bool(self.executor_config.get("dry_run", True))
        self.place_orders = bool(self.executor_config.get("place_orders", False))
        self.scrips = list(config.get("asset_to_scrip", {}).values())
        self.scrips = self.scrips or ["GOLDBEES", "NIF100BEES", "MID150BEES", "HDFCSML250", "MON100"]

    def _kite(self) -> KiteConnect:
        api_key_file = self.config.get("kite_api_key_file", "api_key.txt")
        access_token_file = self.config.get("kite_access_token_file", "access_token.txt")

        keys = Path(api_key_file).read_text(encoding="utf-8").split()
        if not keys:
            raise RuntimeError(f"{api_key_file} must contain at least the Kite api_key")

        access_token = Path(access_token_file).read_text(encoding="utf-8").strip()
        kite = KiteConnect(api_key=keys[0])
        kite.set_access_token(access_token)
        return kite

    def _holdings_qty(self, holdings: list[dict[str, Any]]) -> dict[str, int]:
        return {
            h["tradingsymbol"]: int(h.get("quantity", 0) or 0) + int(h.get("t1_quantity", 0) or 0)
            for h in holdings
        }

    def _prices(self, kite: KiteConnect, symbols: list[str]) -> dict[str, float]:
        instruments = [f"NSE:{symbol}" for symbol in sorted(set(symbols))]
        quotes = kite.quote(instruments)
        prices = {}
        for instrument, quote in quotes.items():
            symbol = instrument.split(":", 1)[1]
            price = float(quote.get("last_price", 0) or 0)
            if price <= 0:
                raise RuntimeError(f"Invalid last_price for {symbol}: {price}")
            prices[symbol] = price
        return prices

    def _available_cash(self, kite: KiteConnect) -> float:
        margins = kite.margins()
        return float(margins.get("equity", {}).get("available", {}).get("live_balance", 0) or 0)

    def _manual_order(
        self,
        signal: Mapping[str, Any],
        kite: KiteConnect,
        holdings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        symbol = str(signal.get("symbol", "")).strip().upper()
        transaction = str(signal.get("transaction_type", "")).strip().upper()
        raw_quantity = signal.get("quantity")

        if not symbol:
            raise ValueError("manual_order requires symbol")
        allowed_scrips = set(self.scrips) | {"LIQUIDCASE"}
        if symbol not in allowed_scrips:
            raise ValueError(
                f"Manual orders are not allowed for symbol: {symbol}"
            )
        if transaction not in {"BUY", "SELL"}:
            raise ValueError("transaction_type must be BUY or SELL")
        if isinstance(raw_quantity, bool) or not isinstance(raw_quantity, int):
            raise ValueError("quantity must be a positive integer")
        quantity = raw_quantity
        if quantity <= 0:
            raise ValueError("quantity must be a positive integer")

        current_qty = self._holdings_qty(holdings)
        current_symbol_qty = current_qty.get(symbol, 0)
        if transaction == "SELL" and quantity > current_symbol_qty:
            raise ValueError(
                f"Cannot sell {quantity} {symbol}; current holding is "
                f"{current_symbol_qty}"
            )

        signed_quantity = quantity if transaction == "BUY" else -quantity
        logging.info(
            "Manual order %s | %s | %s | qty=%s",
            signal["signal_id"],
            transaction,
            symbol,
            quantity,
        )
        live_enabled = self.place_orders and not self.dry_run
        attempted_orders = 0
        placed_orders: list[dict[str, Any]] = []

        if live_enabled:
            attempted_orders = 1
            placed_order = self._place_order(
                kite,
                symbol,
                transaction,
                quantity,
            )
            placed_orders.append(placed_order)
            status = self._execution_status(placed_orders)
        else:
            status = "dry_run"

        result = {
            "status": status,
            "signal_id": signal["signal_id"],
            "signal_date": signal.get("created_at_utc", ""),
            "order_type": "manual_order",
            "symbol": symbol,
            "transaction": transaction,
            "quantity": quantity,
            "current_quantity": current_symbol_qty,
            "trades": {symbol: signed_quantity},
            "attempted_orders": attempted_orders,
            "placed_orders": placed_orders,
        }
        self._append_execution_log(
            {
                "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "status": status,
                "signal_id": signal["signal_id"],
                "signal_date": signal.get("created_at_utc", ""),
                "trades_json": json.dumps(
                    {symbol: signed_quantity},
                    sort_keys=True,
                ),
                "target_positions_json": "{}",
                "attempted_orders": attempted_orders,
            }
        )
        return result

    def _append_execution_log(self, row: Mapping[str, Any]) -> None:
        path = Path(self.executor_config.get("execution_log_file", "signal_execution_history.csv"))
        write_header = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(row.keys()))
            if write_header:
                writer.writeheader()
            writer.writerow(row)

    def _execution_status(
        self,
        placed_orders: list[dict[str, Any]],
    ) -> str:
        if not placed_orders:
            return "submitted"
        statuses = {
            str(order.get("broker_status", "UNKNOWN")).upper()
            for order in placed_orders
        }
        if statuses == {"COMPLETE"} and all(
            int(order.get("filled_qty", 0) or 0)
            == int(order.get("requested_qty", 0) or 0)
            for order in placed_orders
        ):
            return "completed"
        if statuses == {"REJECTED"}:
            return "rejected"
        if statuses == {"SUBMISSION_UNCERTAIN"}:
            return "uncertain"
        if statuses & {"REJECTED", "CANCELLED", "SUBMISSION_UNCERTAIN"} or any(
            int(order.get("filled_qty", 0) or 0) > 0
            for order in placed_orders
        ):
            return "partial_or_failed"
        if statuses & {
            "OPEN",
            "TRIGGER PENDING",
            "VALIDATION PENDING",
            "PUT ORDER REQ RECEIVED",
            "AMO REQ RECEIVED",
        }:
            return "pending"
        return "submitted"

    def _place_order(
        self,
        kite: KiteConnect,
        symbol: str,
        transaction: str,
        quantity: int,
    ) -> dict[str, Any]:
        requested_qty = int(quantity)
        order_id: str | None = None
        try:
            order_id = str(kite.place_order(
                tradingsymbol=symbol,
                exchange=kite.EXCHANGE_NSE,
                transaction_type=transaction,
                quantity=requested_qty,
                variety=kite.VARIETY_REGULAR,
                order_type=kite.ORDER_TYPE_MARKET,
                product=kite.PRODUCT_CNC,
                validity=kite.VALIDITY_DAY,
                market_protection=-1,
            ))
            logging.info(
                "Order request accepted by Kite | %s | %s | qty=%s | "
                "order_id=%s",
                transaction,
                symbol,
                requested_qty,
                order_id,
            )

            timeout = max(
                float(
                    self.executor_config.get(
                        "order_status_timeout_seconds",
                        3,
                    )
                ),
                0,
            )
            poll_interval = max(
                float(
                    self.executor_config.get(
                        "order_status_poll_seconds",
                        0.4,
                    )
                ),
                0.1,
            )
            deadline = time.monotonic() + timeout
            final: dict[str, Any] = {}
            while True:
                history = kite.order_history(order_id)
                if history:
                    final = history[-1]
                broker_status = str(
                    final.get("status", "SUBMITTED_UNKNOWN")
                ).upper()
                if broker_status in TERMINAL_ORDER_STATUSES:
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(poll_interval)

            result = {
                "order_id": order_id,
                "symbol": symbol,
                "transaction": transaction,
                "requested_qty": requested_qty,
                "filled_qty": int(final.get("filled_quantity", 0) or 0),
                "pending_qty": int(
                    final.get("pending_quantity", requested_qty) or 0
                ),
                "broker_status": str(
                    final.get("status", "SUBMITTED_UNKNOWN")
                ).upper(),
                "status_message": str(
                    final.get("status_message")
                    or final.get("status_message_raw")
                    or ""
                )[:500],
                "average_price": float(
                    final.get("average_price", 0) or 0
                ),
            }
            logging.info(
                "Kite order status | %s | %s | requested=%s | filled=%s | "
                "status=%s",
                transaction,
                symbol,
                requested_qty,
                result["filled_qty"],
                result["broker_status"],
            )
            return result
        except Exception as exc:
            # Never retry an uncertain order automatically; the broker may have
            # accepted it even if the response was interrupted.
            logging.exception(
                "Order submission failed or uncertain | %s | %s | qty=%s",
                transaction,
                symbol,
                requested_qty,
            )
            return {
                "order_id": order_id or "",
                "symbol": symbol,
                "transaction": transaction,
                "requested_qty": requested_qty,
                "filled_qty": 0,
                "pending_qty": requested_qty,
                "broker_status": "SUBMISSION_UNCERTAIN",
                "status_message": type(exc).__name__,
                "average_price": 0.0,
            }

    def execute(self, signal: Mapping[str, Any]) -> dict[str, Any]:
        signal_type = signal.get("type")
        if signal_type not in {"target_portfolio", "manual_order"}:
            raise ValueError(f"Unsupported signal type: {signal.get('type')}")

        kite = self._kite()
        holdings = kite.holdings()
        if signal_type == "manual_order":
            return self._manual_order(signal, kite, holdings)

        if signal.get("sizing_mode") != "sender_scaled" or "target_positions_by_scrip" not in signal:
            raise ValueError("Receiver only accepts sender_scaled target_positions_by_scrip signals")

        target_positions = {
            symbol: int(signal["target_positions_by_scrip"].get(symbol, 0))
            for symbol in self.scrips
        }
        current_qty = self._holdings_qty(holdings)
        current_positions = {symbol: current_qty.get(symbol, 0) for symbol in self.scrips}
        trades = {
            symbol: int(target_positions.get(symbol, 0) - current_positions.get(symbol, 0))
            for symbol in self.scrips
        }
        trade_items = sorted(trades.items(), key=lambda item: item[1])

        logging.info("Signal %s received", signal["signal_id"])
        logging.info("Target positions: %s", target_positions)
        logging.info("Current positions: %s", current_positions)
        logging.info("Planned trades: %s", trades)
        available_cash = self._available_cash(kite)
        attempted_orders = 0
        placed_orders: list[dict[str, Any]] = []
        live_enabled = self.place_orders and not self.dry_run
        prices: dict[str, float] = {}
        estimated_cash_impact: float | None = None
        cash_gap: float | None = None
        buy_slippage = float(self.executor_config.get("slippage_buy", 0.0003))
        sell_slippage = float(self.executor_config.get("slippage_sell", 0.00004))

        if live_enabled:
            try:
                prices = self._prices(kite, self.scrips + ["LIQUIDCASE"])
            except PermissionException:
                logging.warning(
                    "Kite app has no live-quote permission; skipping cash "
                    "estimation and automatic LIQUIDCASE liquidation"
                )
            else:
                estimated_cash_impact = 0.0
                for symbol, qty_diff in trades.items():
                    if qty_diff > 0:
                        estimated_cash_impact += qty_diff * prices[symbol] * (1 + buy_slippage)
                    elif qty_diff < 0:
                        estimated_cash_impact -= abs(qty_diff) * prices[symbol] * (1 - sell_slippage)
                cash_gap = estimated_cash_impact - available_cash
                logging.info(
                    "Estimated cash impact=%.2f available_cash=%.2f gap=%.2f",
                    estimated_cash_impact,
                    available_cash,
                    cash_gap,
                )
        else:
            logging.info(
                "Dry-run: skipped live quote lookup; available_cash=%.2f",
                available_cash,
            )

        if (
            live_enabled
            and cash_gap is not None
            and cash_gap > 0
            and self.executor_config.get("sell_liquidcase_for_cash", True)
        ):
            liquid_qty = current_qty.get("LIQUIDCASE", 0)
            if liquid_qty > 0:
                liquid_sell_price = prices["LIQUIDCASE"] * (1 - sell_slippage)
                qty_to_sell = min(liquid_qty, math.ceil(cash_gap / liquid_sell_price))
                if qty_to_sell > 0:
                    attempted_orders += 1
                    order_result = self._place_order(
                        kite,
                        "LIQUIDCASE",
                        kite.TRANSACTION_TYPE_SELL,
                        qty_to_sell,
                    )
                    placed_orders.append(order_result)
                    if order_result["broker_status"] == "COMPLETE":
                        time.sleep(
                            float(
                                self.executor_config.get(
                                    "settlement_wait_seconds",
                                    10,
                                )
                            )
                        )
            else:
                logging.warning("Cash deficit but no LIQUIDCASE quantity is available")

        if live_enabled:
            for symbol, qty_diff in trade_items:
                if qty_diff == 0:
                    continue
                transaction = kite.TRANSACTION_TYPE_BUY if qty_diff > 0 else kite.TRANSACTION_TYPE_SELL
                attempted_orders += 1
                placed_orders.append(
                    self._place_order(
                        kite,
                        symbol,
                        transaction,
                        abs(qty_diff),
                    )
                )

        if not live_enabled:
            status = "dry_run"
        else:
            status = self._execution_status(placed_orders)
        result = {
            "status": status,
            "signal_id": signal["signal_id"],
            "signal_date": signal["signal_date"],
            "target_positions": target_positions,
            "current_positions": current_positions,
            "trades": trades,
            "estimated_cash_impact": (
                round(estimated_cash_impact, 2)
                if estimated_cash_impact is not None
                else None
            ),
            "available_cash": round(available_cash, 2),
            "attempted_orders": attempted_orders,
            "placed_orders": placed_orders,
        }

        log_row = {
            "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,
            "signal_id": signal["signal_id"],
            "signal_date": signal["signal_date"],
            "trades_json": json.dumps(trades, sort_keys=True),
            "target_positions_json": json.dumps(target_positions, sort_keys=True),
            "attempted_orders": attempted_orders,
        }
        self._append_execution_log(log_row)
        return result
