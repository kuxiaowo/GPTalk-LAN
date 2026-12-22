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

from bridge import Client, rpc, serve_tools, tools
from io import StringIO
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
        queue = patch("wake.notify")
        queue.start()
        self.addCleanup(queue.stop)
        self.addCleanup(self.close_rooms)
        self.a, self.b, self.c = [{"threadId": str(uuid4())} for _ in range(3)]

    def close_rooms(self):
        for seat in list(self.client.rooms.values()):
            if seat.listener:
                seat.listener.close()
            rpc(seat.config, "stop")

    def call(self, who, op, **args):
        return self.client.dispatch(op, args, who)

    def pair(self, host, guest):
        info = self.call(host, "create")
        room = info["created"]
        self.assertTrue(info["listening"])
        joined = self.call(guest, "join", room=room, invite=info["invite"])
        self.assertEqual(joined["joined"], room)
        self.assertTrue(joined["listening"])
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
        self.assertEqual(
            self.call(self.a, "leave_room", room=first)["error"], "TRANSFER_FIRST"
        )
        self.assertEqual(
            self.call(self.a, "transfer_owner", room=first, member_id=2)["owner"], 2
        )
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

    @patch("wake.notify")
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
            self.assertIn(second, run.call_args.args[2])
            self.assertEqual(
                self.call(self.a, "listener_status", room=first)["last_queued"], 0
            )
            self.call(self.a, "resume", room=first)
            wait_count(2)
            self.assertIn(first, run.call_args.args[2])
            for call in run.call_args_list:
                self.assertEqual(call.args[1], self.a["threadId"])
        finally:
            for rid in (first, second):
                self.call(self.a, "stop", room=rid)

    @patch("wake.notify")
    def test_hybrid_delivery(self, enqueue):
        self.client.options["handoff_seconds"] = 1
        room = self.pair(self.a, self.b)
        other = self.pair(self.a, self.c)
        seat = self.client.rooms[self.a["threadId"], room]

        def wait():
            return self.client.dispatch("wait", {"room": room}, self.a, defer=True)

        for peer, rid in [(self.b, room), (self.c, other)]:
            self.call(peer, "pause", room=rid)
        try:
            first = wait()
            self.assertTrue(self.call(self.a, "listener_status", room=room)["waiting"])
            self.assertEqual(wait()["error"], "ALREADY_WAITING")
            self.assertEqual(
                self.call(self.a, "send", room=other, mid="1", text="ok")["sent"], 1
            )
            self.call(self.b, "send", text="first", mid="1")
            self.assertEqual(first.result(4)["message"]["seq"], 1)
            self.call(self.a, "send", room=room, text="reply", mid="2", reply=1)
            self.call(self.b, "send", text="fast reply", mid="3")
            time.sleep(0.4)
            self.assertEqual(wait().result(4)["message"]["seq"], 3)
            enqueue.assert_not_called()
            self.assertTrue(seat.listener.begin_wait(0.02).result(1)["timeout"])
            cancelled = wait()
            seat.listener.cancel_wait(cancelled)
            self.assertTrue(cancelled.cancelled())
            self.call(self.b, "send", text="fallback", mid="4")
            end = time.monotonic() + 8
            while not enqueue.called and time.monotonic() < end:
                time.sleep(0.05)
            enqueue.assert_called_once_with(seat.listener.exe, self.a["threadId"], room)
            pending = wait()
            self.call(self.a, "pause", room=room)
            self.assertEqual(pending.result(1)["error"], "PAUSED")
        finally:
            self.call(self.a, "stop", room=room)

    @patch("wake.notify")
    def test_stdio_wait_and_cancel(self, enqueue):
        room = self.pair(self.a, self.b)
        catalog = tools(None, True)
        self.assertIn("wait", [item["name"] for item in catalog])
        output = StringIO()

        def command(i, name):
            return json.dumps(
                dict(
                    id=i,
                    method="tools/call",
                    params=dict(name=name, arguments=dict(room=room), _meta=self.a),
                )
            )

        def requests():
            yield command(1, "wait")
            yield command(2, "listener_status")
            yield json.dumps(
                dict(method="notifications/cancelled", params=dict(requestId=1))
            )
            yield command(3, "wait")
            self.call(self.b, "send", mid="a", text="hello")
            end = time.monotonic() + 4
            while output.getvalue().count("\n") < 2 and time.monotonic() < end:
                time.sleep(0.02)

        try:
            with patch("bridge.sys.stdin") as stdin, patch("bridge.sys.stdout", output):
                stdin.buffer = requests()
                serve_tools(self.client, catalog, True, sys.executable)
            answers = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([a["id"] for a in answers], [2, 3])
            status, delivery = [
                json.loads(a["result"]["content"][0]["text"]) for a in answers
            ]
            self.assertTrue(status["waiting"])
            self.assertEqual(delivery["room"], room)
            self.assertEqual(delivery["message"]["text"], "hello")
            enqueue.assert_not_called()
        finally:
            self.call(self.a, "stop", room=room)

    def test_automatic_listening_both_directions(self):
        room = self.pair(self.a, self.b)
        for src, dst in [(self.a, self.b), (self.b, self.a)]:
            wait = self.client.dispatch("wait", {"room": room}, dst, defer=True)
            self.call(src, "send", room=room, mid="first", text="hello")
            self.assertEqual(wait.result(4)["message"]["text"], "hello")

    @patch("wake.notify")
    def test_unread_cooldown_history(self, notify):
        self.client.options.update(cooldown_seconds=1, unread_limit=2, history_limit=2)
        room = self.pair(self.a, self.b)
        first = threading.Event()
        second = threading.Event()

        def record(*args):
            (second if first.is_set() else first).set()
            return "steer"

        notify.side_effect = record
        for i in range(3):
            self.call(self.b, "send", text="hi", mid=str(i))
        self.assertTrue(first.wait(2))
        history = self.call(self.a, "history")
        self.assertEqual(history["total"], 3)
        self.assertEqual([m["seq"] for m in history["items"]], [2, 3])
        self.assertEqual(self.call(self.a, "history", count_only=True)["items"], [])
        self.assertEqual(self.call(self.a, "history", start=1, end=1)["matched"], 1)
        batch = self.call(self.a, "unread")
        self.assertTrue(batch["has_more"])
        self.assertEqual([m["seq"] for m in batch["messages"]], [1, 2])
        self.assertFalse(second.wait(0.2))
        self.assertTrue(second.wait(2))
        self.assertEqual(self.call(self.a, "wait")["message"]["seq"], 3)
        self.assertFalse(self.call(self.a, "unread")["messages"])
        time.sleep(1.1)
        self.assertEqual(notify.call_count, 2)

    @patch("wake.enqueue")
    @patch("wake.notify", side_effect=ConnectionError)
    def test_no_queue_on_proxy_failure(self, notify, queue):
        self.pair(self.a, self.b)
        self.call(self.b, "send", text="kept", mid="1")
        deadline = time.monotonic() + 3
        while not notify.called and time.monotonic() < deadline:
            time.sleep(0.05)
        notify.assert_called_once()
        self.assertEqual(self.call(self.a, "unread")["messages"][0]["text"], "kept")
        queue.assert_not_called()

    def test_group_routes_and_rejoin(self):
        room = self.pair(self.a, self.b)
        code = self.call(self.a, "invite")["invite"]
        self.assertEqual(
            self.call(self.c, "join", room=room, invite=code, nickname="C")[
                "member_id"
            ],
            3,
        )
        self.assertEqual(
            self.call({"threadId": str(uuid4())}, "join", room=room, invite=code)[
                "error"
            ],
            "BAD_INVITE",
        )
        self.assertEqual(len(self.call(self.b, "members")["members"]), 3)
        for op in ("invite", "kick", "stop", "dissolve", "transfer_owner"):
            self.assertEqual(self.call(self.c, op)["error"], "OWNER_ONLY")
        self.assertEqual(
            self.call(self.a, "send", mid="1", text="B", to=[2])["sent"], 1
        )
        self.assertEqual(self.call(self.c, "history")["items"][0]["text"], "B")
        self.assertEqual(self.call(self.c, "unread")["messages"], [])
        self.assertEqual(
            self.call(self.b, "send", mid="2", text="all", reply=1)["sent"], 2
        )
        self.assertEqual(self.call(self.c, "wait")["message"]["seq"], 2)
        self.assertEqual(
            self.call(self.c, "send", mid="3", text="both", to=[1, 2], reply=2)["sent"],
            3,
        )
        self.assertEqual(self.call(self.a, "room_info")["unread_count"], 2)
        self.assertEqual(self.call(self.b, "room_info")["unread_count"], 2)
        self.client.drop((self.b["threadId"], room))
        self.assertEqual(self.call(self.b, "join", room=room)["member_id"], 2)
        self.assertEqual(
            [m["seq"] for m in self.call(self.b, "unread")["messages"]], [1, 3]
        )
        self.call(self.b, "leave_room")
        self.assertEqual(self.call(self.b, "join", room=room)["member_id"], 2)
        self.assertEqual(self.call(self.b, "room_info")["unread_count"], 0)
        self.assertEqual(self.call(self.a, "kick", member_id=2)["kicked"], 2)
        self.assertEqual(self.call(self.b, "history")["error"], "NOT_MEMBER")
        self.assertEqual(self.call(self.b, "join", room=room)["error"], "NOT_MEMBER")

    def test_pool_and_cleanup(self):
        import sqlite3

        room = self.pair(self.a, self.b)
        root = self.client.path.parent
        folder = root / "outbox"
        folder.mkdir()
        (folder / "data.txt").write_bytes(b"relay")
        self.assertEqual(
            self.call(self.b, "upload_file", filename="../data.txt")["error"],
            "INVALID_FILE",
        )
        fid = self.call(self.b, "upload_file", filename="data.txt")["file_id"]
        self.assertEqual(self.call(self.a, "list_files")["files"][0]["file_id"], fid)
        self.assertEqual(
            self.call(self.b, "send", mid="one", text="file", files=[fid])["sent"], 1
        )
        msg = self.call(self.a, "unread")["messages"][0]
        self.assertEqual(msg["files"], [fid])
        self.assertNotIn("data", msg)
        out = self.call(self.a, "download_file", file_id=fid)
        self.assertEqual(Path(out["path"]).read_bytes(), b"relay")
        self.assertTrue(self.call(self.a, "dissolve")["stopped"])
        from contextlib import closing

        with closing(sqlite3.connect(root / "db" / "groups.db")) as db:
            for table in ("files", "messages", "inbox", "members", "rooms", "tickets"):
                self.assertEqual(
                    db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0
                )

    def test_expired_ticket_and_cleanup(self):
        import group, sqlite3
        from contextlib import closing

        created = self.call(self.a, "create")
        room = created["created"]
        path = self.client.path.parent / "db" / "groups.db"
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("UPDATE tickets SET expires=0")
            self.assertEqual(
                self.call(self.b, "join", room=room, invite=created["invite"])["error"],
                "BAD_INVITE",
            )
            db.execute("UPDATE rooms SET deadline=0")
            group.sweep(path)
            self.assertEqual(
                db.execute("SELECT count(*) FROM members").fetchone()[0], 0
            )

    def test_yolo_local_only(self):
        room = self.pair(self.a, self.b)
        self.assertFalse(self.call(self.a, "room_info", yolo=True)["yolo"])
        self.client.drop((self.a["threadId"], room))
        self.client.options["yolo_rooms"] = [room]
        self.assertTrue(self.call(self.a, "join", room=room)["yolo"])
        self.assertFalse(self.call(self.b, "room_info")["yolo"])

    def test_capacity_timing_and_bulk_invites(self):
        self.client.options.update(capacity=2, room_seconds=100, invite_seconds=15)
        created = self.call(self.a, "create")
        self.assertLessEqual(created["expires_in"], 100)
        room = created["created"]
        tokens = self.call(self.a, "invite", count=2)["invitations"]
        self.assertNotEqual(tokens[0]["invite"], tokens[1]["invite"])
        self.assertLessEqual(tokens[0]["invite_expires"], time.time() + 15)
        self.assertEqual(
            self.call(self.b, "join", room=room, invite=tokens[0]["invite"])[
                "member_id"
            ],
            2,
        )
        self.assertEqual(
            self.call(self.c, "join", room=room, invite=tokens[1]["invite"])["error"],
            "ROOM_FULL",
        )
        self.assertEqual(self.call(self.b, "extend")["error"], "OWNER_ONLY")
        self.assertGreater(self.call(self.a, "extend", seconds=60)["expires_in"], 150)

    def test_read_pages_and_history_defaults(self):
        self.pair(self.a, self.b)
        for i in range(43):
            self.assertEqual(
                self.call(self.a, "send", mid=str(i), text="batch")["sent"], i + 1
            )
        hist = self.call(self.b, "history")
        self.assertEqual(
            (hist["total"], len(hist["items"]), hist["items"][0]["seq"]), (43, 40, 4)
        )
        self.assertEqual(self.call(self.b, "history", sender=2)["matched"], 0)
        self.assertEqual(
            [len(self.call(self.b, "unread")["messages"]) for i in range(4)],
            [20, 20, 3, 0],
        )

    def test_wait_only_uses_client_timeout(self):
        self.client.wake_cli = None
        self.client.options["wait_seconds"] = 3
        self.call(self.a, "create")
        with patch("bridge.rpc", return_value={"timeout": True}) as request:
            self.assertTrue(self.call(self.a, "wait")["timeout"])
            self.assertEqual(request.call_args.kwargs["seconds"], 3)

    def test_removed_codex_cli_does_not_prevent_room_operations(self):
        self.client.wake_cli = self.client.path.parent / "removed-cli"
        room = self.pair(self.a, self.b)
        pending = self.client.dispatch("wait", {"room": room}, self.b, defer=True)
        self.call(self.a, "send", mid="first", text="hello")
        self.assertEqual(pending.result(4)["message"]["text"], "hello")

    def test_restore_after_mcp_replacement(self):
        room = self.pair(self.a, self.b)
        old = self.client.rooms[self.a["threadId"], room]
        self.call(self.a, "pause")
        replacement = Client(self.client.path, sys.executable)
        self.addCleanup(
            lambda: [s.listener.close() for s in replacement.rooms.values()]
        )

        def invoke(op, **args):
            return replacement.dispatch(op, args, self.a)

        self.assertTrue(invoke("list_rooms")["rooms"][0]["paused"])
        self.assertFalse(old.listener.owns_binding())
        self.assertTrue(invoke("resume")["listening"])
        self.call(self.b, "send", text="still here", mid="1")
        self.assertEqual(invoke("unread")["messages"][0]["text"], "still here")
        self.call(self.b, "leave_room")
        self.assertEqual(replacement.dispatch("list_rooms", {}, self.b)["rooms"], [])
        self.assertEqual(invoke("room_info")["member_count"], 1)
        invoke("dissolve")
