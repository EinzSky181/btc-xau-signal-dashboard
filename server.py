"""
Local Web Server & JSON API for BTC & XAUUSD Buy Entry Signal Dashboard.
Zero external dependencies (pure Python stdlib ThreadingHTTPServer).
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "public") if (BASE_DIR / "public").is_dir() else (BASE_DIR / "static")

sys.path.insert(0, str(BASE_DIR))
import engine  # noqa: E402


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Quiet clean access logs for API/errors only (never crash if stdout pipe closes)
        try:
            if args and isinstance(args[0], str) and "/api/" in args[0]:
                sys.stdout.write(f"[API] {self.address_string()} - {format % args}\n")
                sys.stdout.flush()
        except OSError:
            pass

    def _send_bytes(
        self,
        body: bytes,
        content_type: str,
        status: int = HTTPStatus.OK,
        cache_control: str = "no-cache",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        if not os.environ.get("VERCEL"):
            self.send_header("Connection", "close")
            self.close_connection = True
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj: object, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(raw, "application/json; charset=utf-8", status=status)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json({"ok": True, "service": "btc-xau-signal-dashboard"})
            return

        if path == "/api/dashboard":
            symbol = (qs.get("symbol", ["BTCUSD"])[0] or "BTCUSD").upper()
            tf = (qs.get("tf", ["15m"])[0] or "15m").lower()
            mode = (qs.get("mode", ["smc_fvg"])[0] or "smc_fvg").lower()
            direction = (qs.get("dir", ["both"])[0] or "both").lower()
            try:
                data = engine.get_full_dashboard_data(
                    active_symbol=symbol, tf=tf, mode=mode, direction=direction
                )
                self._send_json(data)
            except Exception as exc:
                traceback.print_exc()
                self._send_json(
                    {"error": str(exc), "detail": "Failed to fetch live market data"},
                    status=HTTPStatus.BAD_GATEWAY,
                )
            return

        if path == "/api/symbol":
            symbol = (qs.get("symbol", ["BTCUSD"])[0] or "BTCUSD").upper()
            tf = (qs.get("tf", ["15m"])[0] or "15m").lower()
            mode = (qs.get("mode", ["smc_fvg"])[0] or "smc_fvg").lower()
            direction = (qs.get("dir", ["both"])[0] or "both").lower()
            try:
                data = engine.analyze_symbol(
                    symbol=symbol, tf=tf, mode=mode, include_chart=True, direction=direction
                )
                self._send_json(data)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
            return

        # Static file serving
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        safe_path = (STATIC_DIR / rel).resolve()
        if not str(safe_path).startswith(str(STATIC_DIR.resolve())) or not safe_path.is_file():
            self._send_bytes(b"Not Found", "text/plain; charset=utf-8", status=HTTPStatus.NOT_FOUND)
            return

        mime, _ = mimetypes.guess_type(str(safe_path))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime = f"{mime}; charset=utf-8"

        cache_hdr = "public, max-age=86400" if "/vendor/" in path else "no-cache"
        self._send_bytes(safe_path.read_bytes(), mime, cache_control=cache_hdr)


DashboardHandler = handler


def main() -> None:
    host = os.environ.get("DASHBOARD_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("DASHBOARD_PORT", "8765")))
    server = ThreadingHTTPServer((host, port), handler)
    print(f"BTC & XAUUSD Buy Entry Dashboard running at http://127.0.0.1:{port} (bound {host}:{port})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down dashboard server...", flush=True)
        server.server_close()


if __name__ == "__main__":
    main()
