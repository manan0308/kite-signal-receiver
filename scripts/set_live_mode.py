from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Enable or disable real Kite order placement."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable", action="store_true")
    group.add_argument("--disable", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument(
        "--config",
        default="/opt/signal-streaming/receiver_config.json",
    )
    args = parser.parse_args()

    if args.enable and not args.yes:
        raise SystemExit(
            "Live mode places real orders. Re-run with --enable --yes."
        )

    path = Path(args.config)
    config = json.loads(path.read_text(encoding="utf-8"))
    live = bool(args.enable)
    config["executor"]["dry_run"] = not live
    config["executor"]["place_orders"] = live
    if live:
        config["executor"]["sell_liquidcase_for_cash"] = False
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(path)
    print(
        "Live order placement enabled."
        if live
        else "Dry-run mode enabled."
    )
    print("Restart trading-signal-receiver.service to apply the change.")


if __name__ == "__main__":
    main()
