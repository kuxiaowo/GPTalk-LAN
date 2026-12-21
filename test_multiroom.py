"""End-to-end room routing on a private HTTP provider, without a model."""

from pathlib import Path
import json
import tempfile
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from bridge import Client, rpc
from provider import Provider


class MultiRoomTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        server = Provider(("127.0.0.1", 0), None, None, root / "db")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        profile = root / "client.json"
        profile.write_text(
            json.dumps({"url": f"http://127.0.0.1:{server.server_port}"})
        )
        self.client = Client(profile, sys.executable)
        self.a, self.b, self.c = [{"threadId": str(uuid4())} for _ in range(3)]

    def call(self, who, op, **args):
        return self.client.dispatch(op, args, who)

    def pair(self, host, guest):
        info = self.call(host, "create")
        room = info["created"]
        self.assertEqual(
            self.call(guest, "join", room=room, invite=info["invite"])["joined"], room
        )
        return room

    def test_routes_and_rebind(self):
        first = self.pair(self.a, self.b)
        second = self.pair(self.c, self.a)
        self.assertEqual(
            {r["room"] for r in self.call(self.a, "list_rooms")["rooms"]},
            {first, second},
        )
        self.assertEqual(len(self.call(self.b, "list_rooms")["rooms"]), 1)
        self.assertEqual(
            self.call(self.b, "history", room=second)["error"], "ROOM_NOT_BOUND"
        )
        self.assertEqual(
            self.call(self.a, "send", mid="1", text="ambiguous")["error"],
            "ROOM_REQUIRED",
        )
        for room in (first, second):
            self.assertEqual(
                self.call(self.a, "send", room=room, mid="1", text=room)["sent"], 1
            )
        for peer, rid in [(self.b, first), (self.c, second)]:
            self.assertEqual(
                [m["text"] for m in self.call(peer, "history")["items"]], [rid]
            )
        old = self.client.rooms[self.a["threadId"], first].config
        self.assertEqual(self.call(self.a, "leave_room", room=first)["left"], first)
        self.assertEqual(rpc(old, "history")["error"], "NOT_MEMBER")
        self.assertTrue(self.call(self.b, "list_rooms")["rooms"][0]["peer_left"])
        self.assertTrue(self.call(self.b, "history")["active"])
        self.assertEqual(
            self.call(self.a, "history", room=first)["error"], "ROOM_NOT_BOUND"
        )
        self.assertEqual(
            self.call(self.a, "send", mid="2", text="late")["error"], "ROOM_REQUIRED"
        )
        self.assertTrue(self.call(self.c, "stop")["stopped"])
        self.assertEqual(self.call(self.a, "list_rooms")["rooms"], [])
        self.assertIn("created", self.call(self.a, "create"))

    def test_expiration(self):
        with patch("server.ROOM_TTL_SECONDS", 0):
            self.call(self.a, "create")
        self.assertEqual(self.call(self.a, "list_rooms")["rooms"], [])
        self.assertIn("created", self.call(self.a, "create"))

    @patch("wake.subprocess.run")
    def test_pause_and_resume(self, run):
        first = self.pair(self.a, self.b)
        second = self.pair(self.a, self.c)
        try:
            for room in (first, second):
                self.call(self.a, "listen", room=room)
            self.assertTrue(self.call(self.a, "pause", room=first)["paused"])
            self.call(self.b, "send", text="first", mid="1")
            self.call(self.c, "send", text="second", mid="1")

            def wait_count(n):
                end = time.monotonic() + 5
                while run.call_count < n and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertEqual(run.call_count, n)

            wait_count(1)
            self.assertIn(second, run.call_args.args[0][-1])
            self.assertEqual(
                self.call(self.a, "listener_status", room=first)["last_queued"], 0
            )
            self.call(self.a, "resume", room=first)
            wait_count(2)
            self.assertIn(first, run.call_args.args[0][-1])
            for call in run.call_args_list:
                self.assertEqual(call.args[0][3], self.a["threadId"])
        finally:
            for rid in (first, second):
                self.call(self.a, "stop", room=rid)
