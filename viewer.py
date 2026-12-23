"""Read-only local browser for v2 memberships. Never start an MCP listener."""

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
from urllib.parse import quote

from attachments import MAX_BYTES, linked, valid_name
from bridge import room_binding, rpc
from settings import BASE
from transport import endpoint
from wake import thread_id


def memberships(base, room=None):
    profile = base / "client.json"
    directory = base / "members"
    if linked(base) or linked(profile) or linked(directory):
        raise ValueError
    config = json.loads(profile.read_text(encoding="utf8"))
    url = config["url"]
    endpoint(url)
    for marker in sorted(directory.glob("*.active")):
        match = re.fullmatch(r"([0-9a-f-]{36})\.([0-9a-f]{12})\.active", marker.name)
        if not match or linked(marker) or not marker.is_file():
            continue
        target, rid = match.groups()
        if (room and room != rid) or not thread_id({"threadId": target}):
            continue
        binding = room_binding(url, target, rid)
        key = directory / (binding + ".key")
        if linked(key) or not key.is_file():
            continue
        try:
            session = key.read_text(encoding="ascii")
        except (OSError, UnicodeError):
            continue
        if re.fullmatch("[A-Za-z0-9_-]{43}", session):
            yield dict(
                url=url, ca=config.get("ca"), room=rid, binding=binding, session=session
            )


def accessible(base, room=None):
    seen = set()
    failed = False
    for config in memberships(base, room):
        rid = config["room"]
        if rid in seen:
            continue
        try:
            state = rpc(config, "status")
        except (OSError, ValueError):
            failed = True
            continue
        if state.get("active") is True and not state.get("error"):
            seen.add(rid)
            yield config, dict(
                room=rid, total=state["total"], members=state["member_count"]
            )
        elif state.get("error") not in ("NO_ROOM", "NOT_MEMBER"):
            failed = True
    if failed and not seen:
        raise OSError


def project(rows, fields):
    return [{k: row[k] for k in fields if k in row} for row in rows]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data=b"", mime="text/plain", filename=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        if filename:
            self.send_header(
                "Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename)
            )
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data):
        self.reply(200, json.dumps(data).encode(), "application/json")

    def do_GET(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [host] or self.headers.get_all(
            "Origin", []
        ) not in ([], ["http://" + host]):
            return self.reply(403)
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/viewer.js": ("viewer.js", "text/javascript; charset=utf-8"),
            "/viewer.css": ("viewer.css", "text/css; charset=utf-8"),
        }
        if self.path in assets:
            name, mime = assets[self.path]
            return self.reply(
                200, (Path(__file__).parent / "viewer" / name).read_bytes(), mime
            )
        auth = self.headers.get("Authorization", "")
        if not secrets.compare_digest(
            auth.encode(), ("Bearer " + self.server.token).encode()
        ):
            return self.reply(403)
        try:
            self.read_api()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            self.reply(502)

    def read_api(self):
        base = self.server.base
        if self.path == "/api/rooms":
            if not (base / "client.json").exists():
                return self.send_json({"configured": False, "rooms": []})
            return self.send_json(
                {"configured": True, "rooms": [row for _, row in accessible(base)]}
            )
        match = re.fullmatch(
            r"/api/([a-f0-9]{12})/(history|files)(?:/([1-9][0-9]{0,18}))?", self.path
        )
        if not match:
            return self.reply(404)
        room, action, number = match.groups()
        if number and int(number) >= 2**63:
            return self.reply(400)
        seat = next(accessible(base, room), None)
        if not seat:
            return self.reply(404)
        config, _ = seat
        if action == "history":
            result = rpc(
                config, "history", limit=50, **({"end": int(number)} if number else {})
            )
            if "error" in result:
                return self.reply(404)
            return self.send_json(
                dict(
                    total=result["total"],
                    items=project(
                        result["items"],
                        (
                            "seq",
                            "sender",
                            "ts",
                            "text",
                            "reply",
                            "to",
                            "files",
                            "filename",
                        ),
                    ),
                )
            )
        if not number:
            result = rpc(config, "list_files")
            if "error" in result:
                return self.reply(404)
            return self.send_json(
                project(
                    result["files"], ("file_id", "uploader", "filename", "size_bytes")
                )
            )
        packet = rpc(config, "file", file_id=int(number))
        if "error" in packet:
            return self.reply(404)
        data = base64.b64decode(packet["data"], validate=True)
        if (
            packet["file_id"] != int(number)
            or not valid_name(packet["filename"])
            or len(data) > MAX_BYTES
            or hashlib.sha256(data).hexdigest() != packet["sha"]
        ):
            return self.reply(502)
        self.reply(200, data, "application/octet-stream", packet["filename"])


class Viewer(ThreadingHTTPServer):
    def __init__(self, base=BASE):
        self.base = base
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/#{self.token}"


if __name__ == "__main__":
    with Viewer() as server:
        print(server.url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
