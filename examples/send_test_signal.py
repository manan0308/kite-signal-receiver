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


async def send(url: str) -> dict[str, Any]:
    signal_id = (
        "connection-test-"
        + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    )
    payload = {
        "schema_version": 1,
        "message_type": "test_signal",
        "signal_id": signal_id,
    }
    async with connect(url, ping_interval=20, ping_timeout=20) as websocket:
        await websocket.send(json.dumps(payload))
        response = json.loads(await websocket.recv())
    return {"payload": payload, "acknowledgement": response}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Test the receiver without logging into Kite or trading."
    )
    parser.add_argument("--config", default="sender_config.json")
    parser.add_argument("--url")
    args = parser.parse_args()
    result = asyncio.run(send(load_url(args.config, args.url)))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
