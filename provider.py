"""Optional LAN service for trusted networks. Never launched by the client installer."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sqlite3
import ssl
import group
import time

from server import run


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ssl.SSLError, ConnectionError, TimeoutError):
            return

    def do_POST(self):
        if (
            self.path != "/gptalk"
            or self.headers.get_content_type() != "application/json"
        ):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 15 * 1024 * 1024:
                self.send_error(413)
                return
            q = json.loads(self.rfile.read(length))
            if not isinstance(q, dict):
                raise ValueError
            if q.get("op") == "ping":
                result = {"gptalk": 1}
            elif isinstance(q.get("op"), str) and q["op"].startswith("v2_"):
                q["op"] = q["op"][3:]
                result = group.run(self.server.groups, q)
            else:
                result = run(q, web_dir=self.server.data)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
            result = {
                "error": (
                    str(exc)
                    if re.fullmatch("[A-Z_]{1,50}", str(exc))
                    else "INVALID_INPUT"
                )
            }
        except sqlite3.Error:
            result = {"error": "DATABASE_ERROR"}
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)


class Provider(ThreadingHTTPServer):
    def __init__(self, address, cert, key, data):
        self.data = data
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.groups = data / "groups.db"
        group.initialize(self.groups)
        self.cleanup_at = time.monotonic() + 5
        self.context = None
        if cert is None and key is None:
            if address[0] != "127.0.0.1":
                raise ValueError(
                    "HTTP backend must bind to 127.0.0.1 behind a local proxy"
                )
        else:
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.load_cert_chain(cert, key)
        super().__init__(address, Handler)

    def service_actions(self):
        if time.monotonic() >= self.cleanup_at:
            self.cleanup_at = time.monotonic() + 5
            try:
                group.sweep(self.groups)
            except sqlite3.OperationalError:
                pass

    def get_request(self):
        sock, peer = super().get_request()
        sock.settimeout(30)
        if self.context is None:
            return sock, peer
        return (
            self.context.wrap_socket(
                sock, server_side=True, do_handshake_on_connect=False
            ),
            peer,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8443)
    p.add_argument("--cert")
    p.add_argument("--key")
    p.add_argument(
        "--http",
        action="store_true",
        help="Plain HTTP on 127.0.0.1 behind a local proxy",
    )
    p.add_argument(
        "--data",
        type=Path,
        default=Path(__file__).resolve().parent / ".local" / "provider",
    )
    args = p.parse_args()
    if args.http and (args.cert or args.key or args.bind != "127.0.0.1"):
        p.error("--http requires loopback and no TLS arguments")
    if not args.http and not (args.cert and args.key):
        p.error("Provide --cert and --key, or explicitly request --http")
    with Provider((args.bind, args.port), args.cert, args.key, args.data) as server:
        server.serve_forever()
