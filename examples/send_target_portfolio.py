from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from websockets.legacy.client import connect


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


async def send(
    url: str,
    positions: dict[str, int],
) -> dict[str, Any]:
    signal_id = (
        "target-portfolio-"
        + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    )
    payload = {
        "schema_version": 1,
        "type": "target_portfolio",
        "signal_id": signal_id,
        "signal_date": date.today().isoformat(),
        "sizing_mode": "sender_scaled",
        "target_positions_by_scrip": positions,
    }
    async with connect(url, ping_interval=20, ping_timeout=20) as websocket:
        await websocket.send(json.dumps(payload))
        response = json.loads(await websocket.recv())
    return {"payload": payload, "acknowledgement": response}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Send desired final holdings to the VPS receiver."
    )
    parser.add_argument("--config", default="sender_config.json")
    parser.add_argument(
        "--positions",
        required=True,
        help="JSON file containing symbol-to-final-quantity mappings.",
    )
    args = parser.parse_args()
    config = load_json(args.config)
    positions = load_json(args.positions)
    result = asyncio.run(send(config["websocket_url"], positions))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
