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
    rejected_reasons = [
        str(order.get("status_message", "")).strip()
        for order in placed_orders
        if str(order.get("broker_status", "")).upper() == "REJECTED"
        and str(order.get("status_message", "")).strip()
    ]

    if status == "dry_run":
        title = "Signal checked in dry-run mode"
        closing = "No order was sent to Kite."
    elif attempted_orders == 0:
        title = "No portfolio changes were needed"
        closing = "The account already matches the requested positions."
    elif status == "completed":
        title = "Order filled in Kite"
        closing = "Kite confirms the requested quantity was filled."
    elif status == "rejected":
        title = "Kite rejected the order"
        closing = (
            rejected_reasons[0]
            if rejected_reasons
            else "Kite rejected the request without a detailed reason."
        )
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

    return (
        f"{title}\n\n"
        f"{action}\n"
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
