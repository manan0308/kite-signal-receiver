from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import time
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from websockets.legacy.server import serve
from websockets.exceptions import ConnectionClosed

from signal_streaming.kite_executor import KiteSignalExecutor, load_json
from signal_streaming.telegram_notifier import (
    format_date_long,
    format_trades,
    notify,
)


def load_state(path: str | Path) -> dict:
    state_path = Path(path)
    if not state_path.exists():
        return {"processed_signal_ids": []}
    with state_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_state(path: str | Path, state: dict) -> None:
    state_path = Path(path)
    temp_path = state_path.with_suffix(state_path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os_replace(temp_path, state_path)


def os_replace(source: Path, target: Path) -> None:
    source.replace(target)


def api_key_from_path(path: str) -> str | None:
    parsed = urlparse(path)
    query = parse_qs(parsed.query)
    values = query.get("api_key", [])
    return values[0] if values else None


def request_path(path: str) -> str:
    return urlparse(path).path


def _order_units(quantity: int) -> str:
    return "unit" if quantity == 1 else "units"


def _order_action(order: dict, quantity: int) -> str:
    transaction = str(order.get("transaction", "")).upper()
    verb = "Buy" if transaction == "BUY" else "Sell"
    symbol = str(order.get("symbol", "Unknown"))
    return f"{verb} {quantity} {_order_units(quantity)} of {symbol}"


def _completed_action(order: dict, quantity: int) -> str:
    transaction = str(order.get("transaction", "")).upper()
    verb = "Bought" if transaction == "BUY" else "Sold"
    symbol = str(order.get("symbol", "Unknown"))
    action = f"{verb} {quantity} {_order_units(quantity)} of {symbol}"
    average_price = float(order.get("average_price", 0) or 0)
    if average_price > 0:
        action += f" at an average price of ₹{average_price:,.2f}"
    return action


def _format_order_results(orders: list[dict]) -> str:
    lines: list[str] = []
    for order in orders:
        status = str(order.get("broker_status", "UNKNOWN")).upper()
        requested = int(order.get("requested_qty", 0) or 0)
        filled = int(order.get("filled_qty", 0) or 0)
        pending = int(order.get("pending_qty", 0) or 0)
        reason = str(order.get("status_message", "")).strip()

        if status == "COMPLETE" and filled == requested:
            lines.append(f"Completed: {_completed_action(order, filled)}")
        elif status == "REJECTED":
            lines.append(f"Rejected: {_order_action(order, requested)}")
            if reason:
                lines.append(f"Reason: {reason}")
        elif filled > 0:
            lines.append(
                "Partially filled: "
                f"{_completed_action(order, filled)}; "
                f"{pending} {_order_units(pending)} remain"
            )
            if reason:
                lines.append(f"Broker message: {reason}")
        elif status in {
            "OPEN",
            "TRIGGER PENDING",
            "VALIDATION PENDING",
            "PUT ORDER REQ RECEIVED",
            "AMO REQ RECEIVED",
        }:
            lines.append(f"Pending: {_order_action(order, requested)}")
        elif status == "CANCELLED":
            lines.append(f"Cancelled: {_order_action(order, requested)}")
            if reason:
                lines.append(f"Reason: {reason}")
        else:
            lines.append(f"Status unconfirmed: {_order_action(order, requested)}")
            if reason:
                lines.append(f"Details: {reason}")
    return "\n".join(lines)


def signal_result_notification(
    signal: dict,
    result: dict,
) -> str:
    status = str(result.get("status", "unknown"))
    attempted_orders = int(result.get("attempted_orders", 0) or 0)
    action = format_trades(result.get("trades", {}))
    signal_date = format_date_long(
        signal.get("signal_date") or signal.get("created_at_utc")
    )

    placed_orders = result.get("placed_orders", []) or []
    broker_statuses = [
        str(order.get("broker_status", "UNKNOWN")).upper()
        for order in placed_orders
    ]
    completed_count = broker_statuses.count("COMPLETE")

    if status == "dry_run":
        title = "Signal checked in dry-run mode"
        closing = "No order was sent to Kite."
    elif attempted_orders == 0:
        title = "No portfolio changes were needed"
        closing = "The account already matches the requested positions."
    elif placed_orders and completed_count == len(placed_orders):
        title = (
            "Order completed in Kite"
            if len(placed_orders) == 1
            else "All orders completed in Kite"
        )
        closing = "Kite confirms the completed quantities shown above."
    elif placed_orders and completed_count:
        title = "Some orders completed; others need attention"
        closing = (
            "Completed orders will not be repeated. Other orders will not "
            "be retried automatically."
        )
    elif placed_orders and set(broker_statuses) == {"REJECTED"}:
        title = (
            "Order rejected by Kite"
            if len(placed_orders) == 1
            else "Orders rejected by Kite"
        )
        closing = "Rejected orders will not be retried automatically."
    elif status == "completed":
        title = "Order completed in Kite"
        closing = "Kite confirms the requested quantity was filled."
    elif status == "rejected":
        title = "Order rejected by Kite"
        closing = "The rejected order will not be retried automatically."
    elif status == "pending":
        title = "Order is pending in Kite"
        closing = (
            "The order is still open and may fill later. Check the Kite "
            "order book before taking another action."
        )
    elif status == "submitted":
        title = "Order request sent to Kite"
        closing = (
            "Kite accepted the request, but the final exchange status was "
            "not available yet. Confirm it in the Kite order book."
        )
    elif status == "uncertain":
        title = "Order status could not be confirmed"
        closing = (
            "Jarvis could not confirm whether Kite accepted the request. "
            "It will not retry automatically; check the Kite order book."
        )
    else:
        title = "Order needs attention"
        closing = (
            "One or more order requests were not confirmed. No automatic "
            "retry will be made."
        )

    if placed_orders:
        details = "Order results\n" + _format_order_results(placed_orders)
    else:
        details = "Planned changes\n" + action

    return (
        f"{title}\n\n"
        f"{details}\n\n"
        f"Date: {signal_date}\n"
        f"Signal ID: {signal['signal_id']}\n"
        f"Order attempts: {attempted_orders}\n"
        f"{closing}"
    )


async def send_json_safely(websocket, payload: dict) -> bool:
    try:
        await websocket.send(json.dumps(payload, sort_keys=True))
        return True
    except ConnectionClosed:
        logging.warning(
            "Sender disconnected before acknowledgement could be delivered"
        )
        return False


async def handle_signal(websocket, path: str, config: dict) -> None:
    if request_path(path) != config.get("websocket_path", "/ws/signals"):
        await websocket.close(code=1008, reason="invalid path")
        return

    expected_api_key = config["expected_api_key"]
    supplied_api_key = api_key_from_path(path)
    if (
        not supplied_api_key
        or not hmac.compare_digest(supplied_api_key, expected_api_key)
    ):
        await websocket.close(code=1008, reason="invalid api_key")
        return

    state_file = config.get("state_file", "processed_signals.json")
    allow_replay = bool(config.get("allow_replay", False))
    max_message_size = int(
        config.get("max_message_size_bytes", 65536)
    )
    max_messages_per_minute = int(
        config.get("max_messages_per_minute", 120)
    )
    message_times: deque[float] = deque()

    async for raw_message in websocket:
        if len(raw_message.encode("utf-8")) > max_message_size:
            logging.warning("Oversized signal message rejected")
            await send_json_safely(
                websocket,
                {"status": "error", "error": "Message too large"},
            )
            continue

        now = time.monotonic()
        cutoff = now - 60
        while message_times and message_times[0] <= cutoff:
            message_times.popleft()
        if len(message_times) >= max_messages_per_minute:
            logging.warning("Signal rate limit exceeded")
            await send_json_safely(
                websocket,
                {"status": "error", "error": "Rate limit exceeded"},
            )
            continue
        message_times.append(now)

        try:
            signal = json.loads(raw_message)
        except json.JSONDecodeError:
            logging.warning("Invalid JSON signal rejected")
            await send_json_safely(
                websocket,
                {"status": "error", "error": "Invalid JSON"},
            )
            continue
        if not isinstance(signal, dict):
            logging.warning("Non-object JSON signal rejected")
            await send_json_safely(
                websocket,
                {"status": "error", "error": "Signal must be a JSON object"},
            )
            continue

        try:
            signal_id = signal["signal_id"]

            if signal.get("message_type") == "test_signal" or signal.get("type") == "test_signal":
                logging.info("Test signal acknowledged | %s", signal_id)
                await send_json_safely(websocket, {
                    "status": "ok",
                    "message_type": "test_ack",
                    "signal_id": signal_id,
                    "received": signal,
                })
                continue

            state = load_state(state_file)
            processed_ids = set(state.get("processed_signal_ids", []))

            if signal_id in processed_ids and not allow_replay:
                logging.info("Duplicate signal ignored | %s", signal_id)
                await send_json_safely(
                    websocket,
                    {"status": "duplicate", "signal_id": signal_id},
                )
                continue

            executor = KiteSignalExecutor(config)
            result = executor.execute(signal)

            state = load_state(state_file)
            processed_ids = list(dict.fromkeys(state.get("processed_signal_ids", []) + [signal_id]))
            state["processed_signal_ids"] = processed_ids[-500:]
            save_state(state_file, state)

            notify(signal_result_notification(signal, result))
            await send_json_safely(
                websocket,
                {"status": "ok", "result": result},
            )
        except Exception as exc:
            logging.exception("Signal handling failed")
            notify(
                "Signal processing failed\n\n"
                f"Signal ID: {signal.get('signal_id', 'Unknown')}\n"
                f"Reason category: {type(exc).__name__}\n"
                "No order will be retried automatically. Check Kite and the "
                "Jarvis receiver log."
            )
            await send_json_safely(
                websocket,
                {"status": "error", "error": str(exc)},
            )


async def run_server(config_path: str) -> None:
    config = load_json(config_path)
    log_file = config.get("log_file", "signal_receiver.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.FileHandler(log_file), logging.StreamHandler()],
    )

    host = config.get("host", "0.0.0.0")
    port = int(config.get("port", 8765))
    max_message_size = int(
        config.get("max_message_size_bytes", 65536)
    )

    async def handler(websocket, path):
        await handle_signal(websocket, path, config)

    logging.info("Starting signal receiver on %s:%s%s", host, port, config.get("websocket_path", "/ws/signals"))
    async with serve(
        handler,
        host,
        port,
        ping_interval=20,
        ping_timeout=20,
        max_size=max_message_size,
    ):
        await asyncio.Future()


def main() -> None:
    parser = argparse.ArgumentParser(description="Receive streamed trading signals and execute them through Kite.")
    parser.add_argument("--config", default="receiver_config.json")
    args = parser.parse_args()
    asyncio.run(run_server(args.config))


if __name__ == "__main__":
    main()
