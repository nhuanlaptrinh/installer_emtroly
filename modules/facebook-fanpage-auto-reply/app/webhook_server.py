# -*- coding: utf-8 -*-
"""Optional local Meta Webhook HTTP server (127.0.0.1) for real-time updates via tunnel."""

from __future__ import annotations

import hmac
import http.server
import json
import threading
import urllib.parse
from typing import Any

from .config import AppConfig
from .database import FanpageDatabase
from .engine import FanpageEngine
from .graph_api import verify_hub_signature


MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024


def create_webhook_server(
    config: AppConfig,
    db: FanpageDatabase,
    engine: FanpageEngine,
    *,
    host: str | None = None,
    port: int | None = None,
    sync_processing: bool = False,
) -> http.server.ThreadingHTTPServer:
    bind_host = host or config.webhook_host or "127.0.0.1"
    bind_port = config.webhook_port if port is None else port

    class WebhookHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "app": "fanpage-auto-reply",
                        "page_id": config.meta_page_id,
                        "paused": config.paused,
                        "dry_run": config.dry_run,
                    },
                )
                return
            if parsed.path != "/webhook/facebook":
                self._send_json(404, {"error": "Not found"})
                return

            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            mode = (params.get("hub.mode") or [""])[0]
            token = (params.get("hub.verify_token") or [""])[0]
            challenge = (params.get("hub.challenge") or [""])[0]
            expected = config.meta_verify_token.strip()

            if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
                raw = challenge.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self._send_json(403, {"error": "Verify token mismatch"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/webhook/facebook":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                content_len = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return
            if content_len <= 0 or content_len > MAX_WEBHOOK_BODY_BYTES:
                self._send_json(413, {"error": "Payload size out of bounds"})
                return

            raw_body = self.rfile.read(content_len)
            sig256 = self.headers.get("X-Hub-Signature-256", "")
            sig1 = self.headers.get("X-Hub-Signature", "")
            if not verify_hub_signature(raw_body, sig256, config.meta_app_secret, sig1):
                db.log_activity("WARN", "webhook_bad_sig", "Chữ ký X-Hub-Signature-256 không khớp")
                self._send_json(403, {"error": "Invalid signature"})
                return

            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._send_json(400, {"error": "Invalid JSON"})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "JSON object required"})
                return

            if sync_processing:
                engine.process_webhook_payload(payload)
            else:
                threading.Thread(
                    target=engine.process_webhook_payload,
                    args=(payload,),
                    daemon=True,
                ).start()
            self._send_json(200, {"ok": True})

    return http.server.ThreadingHTTPServer((bind_host, bind_port), WebhookHandler)
