"""Local API used by the browser extension (127.0.0.1 only).

Security: only browser extensions (Origin chrome-extension://...) and non-browser local
programs (no Origin header) are accepted, POST + custom header only. A normal web page can
never talk to it, even through DNS rebinding.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .utils import APP_NAME, APP_VERSION

EXT_SCHEMES = ("chrome-extension://", "moz-extension://", "edge-extension://")


class ApiServer:
    def __init__(self, port: int, on_add, on_show):
        self.port = port
        self.on_add = on_add
        self.on_show = on_show
        self.httpd = None

    def start(self) -> bool:
        api = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _origin_ok(self):
                o = self.headers.get("Origin")
                host = (self.headers.get("Host") or "").split(":")[0]
                if host not in ("127.0.0.1", "localhost"):
                    return False
                return o is None or o.startswith(EXT_SCHEMES)

            def _send(self, code, obj=None):
                body = json.dumps(obj if obj is not None else {}).encode()
                self.send_response(code)
                o = self.headers.get("Origin")
                if o and o.startswith(EXT_SCHEMES):
                    self.send_header("Access-Control-Allow-Origin", o)
                    self.send_header("Access-Control-Allow-Headers", "Content-Type, X-SSDM")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._send(204 if self._origin_ok() else 403)

            def do_GET(self):
                if not self._origin_ok():
                    return self._send(403, {"error": "forbidden"})
                if self.path.startswith("/ping"):
                    return self._send(200, {"app": APP_NAME, "version": APP_VERSION})
                self._send(404, {"error": "not found"})

            def do_POST(self):
                if not self._origin_ok() or self.headers.get("X-SSDM") != "1":
                    return self._send(403, {"error": "forbidden"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    data = json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}")
                except (ValueError, OSError):
                    return self._send(400, {"error": "bad json"})
                if self.path == "/add":
                    if not isinstance(data, dict) or not str(data.get("url", "")).startswith(("http://", "https://")):
                        return self._send(400, {"error": "bad url"})
                    api.on_add(data)
                    return self._send(200, {"ok": True})
                if self.path == "/show":
                    api.on_show()
                    return self._send(200, {"ok": True})
                self._send(404, {"error": "not found"})

        try:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError:
            return False
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="ssdm-api").start()
        return True

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
