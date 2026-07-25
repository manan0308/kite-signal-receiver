from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from websockets.legacy.client import connect


def load_url(config_path: str | Path, explicit_url: str | None) -> str:
    if explicit_url:
        return explicit_url
    with Path(config_path).open("r", encoding="utf-8") as handle:
        return json.load(handle)["websocket_url"]


async def send_manual_order(
    url: str,
    symbol: str,
    transaction: str,
    quantity: int,
    signal_id: str,
) -> dict[str, Any]:
    payload = {
        "schema_version": 1,
        "type": "manual_order",
        "signal_id": signal_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol.upper(),
        "transaction_type": transaction.upper(),
        "quantity": int(quantity),
    }
    async with connect(url, ping_interval=20, ping_timeout=20) as websocket:
        await websocket.send(
            json.dumps(payload, separators=(",", ":"), sort_keys=True)
        )
        response = json.loads(await websocket.recv())
    return {"payload": payload, "acknowledgement": response}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Send an exact manual order to the VPS receiver."
    )
    parser.add_argument("--config", default="sender_config.json")
    parser.add_argument("--url")
    parser.add_argument("--symbol", required=True)
    parser.add_argument(
        "--transaction",
        choices=["BUY", "SELL"],
        required=True,
    )
    parser.add_argument("--quantity", type=int, required=True)
    parser.add_argument("--signal-id")
    args = parser.parse_args()
    signal_id = args.signal_id or (
        f"manual-{args.transaction.lower()}-{args.symbol.upper()}-"
        f"{args.quantity}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    )
    result = asyncio.run(
        send_manual_order(
            load_url(args.config, args.url),
            args.symbol,
            args.transaction,
            args.quantity,
            signal_id,
        )
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
