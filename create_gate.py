"""Loopback reverse-proxy backend that checks a password for room creation."""

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

from transport import (
    CREATE_OPS,
    CREATE_PASSWORD_HEADER,
    MAX_RPC_BYTES,
    post,
    read_create_password,
)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            return

    def do_POST(self):
        if self.path != "/gptalk" or self.headers.get_content_type() != "application/json":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_RPC_BYTES:
                self.send_error(413)
                return
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError
            data = json.loads(body)
            if not isinstance(data, dict) or not isinstance(data.get("op"), str):
                raise ValueError
        except (ValueError, RecursionError):
            self.reply({"error": "INVALID_INPUT"})
            return
        if data["op"] in CREATE_OPS:
            passwords = self.headers.get_all(CREATE_PASSWORD_HEADER, [])
            if len(passwords) != 1 or not hmac.compare_digest(
                passwords[0].encode("utf8"), self.server.password
            ):
                self.reply({"error": "CREATE_PASSWORD_REQUIRED"})
                return
        try:
            result = post(self.server.upstream, data)
        except (OSError, ValueError, RecursionError):
            result = {"error": "UPSTREAM_UNAVAILABLE"}
        self.reply(result)

    def reply(self, result):
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)


class CreateGate(ThreadingHTTPServer):
    def __init__(self, port, upstream_port, password):
        self.upstream = {"url": f"http://127.0.0.1:{upstream_port}"}
        self.password = password.encode("ascii")
        super().__init__(("127.0.0.1", port), Handler)

    def get_request(self):
        sock, peer = super().get_request()
        sock.settimeout(30)
        return sock, peer


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18767)
    parser.add_argument("--upstream-port", type=int, default=18766)
    parser.add_argument("--password-file", type=Path, required=True)
    args = parser.parse_args()
    with CreateGate(
        args.port, args.upstream_port, read_create_password(args.password_file)
    ) as gate:
        gate.serve_forever()
