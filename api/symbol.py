"""Vercel Python Serverless Function: GET /api/symbol"""

from __future__ import annotations

import json
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import engine  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        symbol = (qs.get("symbol", ["BTCUSD"])[0] or "BTCUSD").upper()
        tf = (qs.get("tf", ["15m"])[0] or "15m").lower()
        mode = (qs.get("mode", ["smc_fvg"])[0] or "smc_fvg").lower()
        direction = (qs.get("dir", ["both"])[0] or "both").lower()

        try:
            data = engine.analyze_symbol(symbol=symbol, tf=tf, mode=mode, include_chart=True, direction=direction)
            raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "s-maxage=4, stale-while-revalidate=6")
            self.end_headers()
            self.wfile.write(raw)
        except Exception as exc:
            traceback.print_exc()
            raw = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(raw)
