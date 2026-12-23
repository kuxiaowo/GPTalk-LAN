"""Synthetic v2 memberships and an isolated loopback provider."""

from http.client import HTTPConnection
from io import StringIO
from urllib.parse import urlsplit
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from bridge import room_binding, rpc, serve
from provider import Provider
from viewer import Viewer


class ViewerTests(unittest.TestCase):
    def start(self, server):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        port = self.start(Provider(("127.0.0.1", 0), None, None, root / "db"))
        self.url = f"http://127.0.0.1:{port}"
        (root / "client.json").write_text(json.dumps({"url": self.url}))
        self.directory = root / "members"
        self.directory.mkdir()
        self.viewer = Viewer(root)
        self.port = self.start(self.viewer)
        self.room = "abc123456789"
        self.path = "/api/" + self.room
        self.host = self.member(self.room, local=False)
        self.guest = self.member(self.room, host=self.host)

    def member(self, room, host=None, local=True):
        target = str(uuid4())
        binding = room_binding(self.url, target, room)
        config = dict(
            url=self.url,
            room=room,
            binding=binding,
            session=secrets.token_urlsafe(32),
            invite=host["invite"] if host else secrets.token_urlsafe(24),
        )
        result = rpc(config, "join" if host else "create")
        self.assertNotIn("error", result)
        if local:
            (self.directory / (binding + ".key")).write_text(config["session"])
            (self.directory / f"{target}.{room}.active").write_text(
                "a" * 32 + " paused"
            )
        return config

    def get(self, path, status=200, **headers):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers.setdefault("Authorization", "Bearer " + self.viewer.token)
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status)
            for secret in ("binding", "session", "invite"):
                self.assertNotIn(self.guest[secret].encode(), data)
            self.assertNotIn(self.viewer.token.encode(), data)
            if response.getheader("Content-Type") == "application/json":
                return json.loads(data)
            return data
        finally:
            conn.close()

    def test_open_viewer_tool(self):
        output = StringIO()
        urls = []

        def launch(url):
            urls.append(url)
            address = urlsplit(url)
            self.assertEqual(address.hostname, "127.0.0.1")
            conn = HTTPConnection(address.hostname, address.port, timeout=3)
            try:
                conn.request(
                    "GET",
                    "/api/rooms",
                    headers={"Authorization": "Bearer " + address.fragment},
                )
                rooms = json.loads(conn.getresponse().read())["rooms"]
                self.assertEqual(rooms[0]["room"], self.room)
            finally:
                conn.close()
            return len(urls) == 1

        with (
            patch("bridge.sys.stdin") as stdin,
            patch("bridge.sys.stdout", output),
            patch("webbrowser.open_new_tab", side_effect=launch),
        ):
            stdin.buffer = [json.dumps(dict(id=1, method="tools/list"))] + [
                json.dumps(
                    dict(
                        id=i,
                        method="tools/call",
                        params=dict(name="open_viewer", arguments=args),
                    )
                )
                for i, args in enumerate([{}, {}, {"url": "ignored"}], 2)
            ]
            serve(self.directory.parent / "client.json", client=True)
        listing, *calls = [
            json.loads(line)["result"] for line in output.getvalue().splitlines()
        ]
        self.assertIn("open_viewer", {tool["name"] for tool in listing["tools"]})
        self.assertEqual(len(urls), 2)
        self.assertEqual(urls[0], urls[1])
        self.assertNotIn(urlsplit(urls[0]).fragment, output.getvalue())
        results = [json.loads(call["content"][0]["text"]) for call in calls]
        self.assertEqual(results[0], {"opened": True})
        self.assertEqual(results[1]["error"], "BROWSER_UNAVAILABLE")
        self.assertEqual(results[2]["error"], "INVALID_ARGUMENTS")

    def test_access(self):
        self.get("/")
        self.get("/api/rooms", 403, Authorization="")
        self.get(self.path + "/history", 403, Authorization="Bearer wrong")
        self.get("/api/rooms", 403, Host="example.org")
        self.get("/api/rooms", 403, Origin="https://example.org")
        self.get(self.path + "/ack", 404)
        self.get("/../.local/client.json", 404)
        self.assertEqual(self.get("/api/rooms")["rooms"][0]["room"], self.room)
        self.assertEqual(rpc(self.host, "kick", member_id=2), {"kicked": 2})
        self.assertEqual(self.get("/api/rooms")["rooms"], [])
        for action in ("/history", "/files", "/files/1"):
            self.get(self.path + action, 404)
        self.assertEqual(len(list(self.directory.glob("*.active"))), 1)

    def test_history(self):
        self.host["invite"] = rpc(self.host, "invite")["invite"]
        self.member(self.room, host=self.host)
        for i in range(51):
            self.assertEqual(
                rpc(self.host, "send", mid=str(i), text=str(i)), {"sent": i + 1}
            )
        self.assertEqual(len(self.get("/api/rooms")["rooms"]), 1)
        before = rpc(self.guest, "wait", seconds=0)
        with patch("viewer.rpc", wraps=rpc) as calls:
            page = self.get(self.path + "/history")
            first = self.get(self.path + "/history/1")
            self.assertEqual(
                [c.args[1] for c in calls.call_args_list], ["status", "history"] * 2
            )
        self.assertEqual(
            [i["seq"] for i in first["items"] + page["items"]], list(range(1, 52))
        )
        self.assertEqual(rpc(self.guest, "status")["unread_count"], 51)
        self.assertEqual(rpc(self.guest, "wait", seconds=0), before)

    def test_download(self):
        other = self.member("111111111111", local=False)

        def upload(config):
            return rpc(config, "upload_file", filename="附件.txt", data="YWJj")[
                "file_id"
            ]

        foreign = upload(other)
        fid = upload(self.host)
        self.get("/api/111111111111/files", 404)
        self.get(self.path + f"/files/{foreign}", 404)
        self.assertEqual(self.get(self.path + "/files")[0]["file_id"], fid)
        path = self.path + f"/files/{fid}"
        self.assertEqual(self.get(path), b"abc")
        packet = rpc(self.guest, "file", file_id=fid)
        with patch(
            "viewer.rpc", side_effect=[rpc(self.guest, "status"), dict(packet, data="")]
        ):
            self.get(path, 502)
        next(self.directory.glob("*.active")).unlink()
        self.get(path, 404)
