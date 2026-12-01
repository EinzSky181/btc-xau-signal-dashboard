"""Vercel Python Serverless Function: GET /api/health"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        raw = json.dumps({"ok": True, "service": "btc-xau-signal-dashboard", "platform": "vercel"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(raw)
