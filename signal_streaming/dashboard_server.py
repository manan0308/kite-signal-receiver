from __future__ import annotations

import argparse
import json
import logging
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from signal_streaming.portfolio_analytics import build_dashboard_payload


class DashboardHandler(SimpleHTTPRequestHandler):
    static_dir: Path
    ledger_dir: Path

    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            directory=str(self.static_dir),
            **kwargs,
        )

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'none'",
        )

    def end_headers(self) -> None:
        self._security_headers()
        super().end_headers()

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            self._json({"status": "ok"})
            return
        if path == "/api/portfolio":
            try:
                self._json(build_dashboard_payload(self.ledger_dir))
            except Exception as exc:
                logging.exception("Portfolio dashboard data failed")
                self._json(
                    {
                        "status": "error",
                        "error": type(exc).__name__,
                    },
                    status=500,
                )
            return
        if path == "/":
            self.path = "/index.html"
        super().do_GET()

    def log_message(self, format: str, *args) -> None:
        logging.info("%s - %s", self.address_string(), format % args)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve the private portfolio analytics dashboard."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--ledger-dir", default="ledger")
    parser.add_argument(
        "--static-dir",
        default=str(
            Path(__file__).resolve().parent.parent / "dashboard" / "static"
        ),
    )
    args = parser.parse_args()

    DashboardHandler.static_dir = Path(args.static_dir).resolve()
    DashboardHandler.ledger_dir = Path(args.ledger_dir).resolve()
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    logging.info(
        "Portfolio dashboard listening on http://%s:%s",
        args.host,
        args.port,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
