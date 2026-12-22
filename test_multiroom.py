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
        self.client = Client(profile)
        self.addCleanup(self.close_rooms)
        self.a, self.b, self.c = [{"threadId": str(uuid4())} for _ in range(3)]

    def close_rooms(self):
        try:
            for seat in list(self.client.rooms.values()):
                rpc(seat.config, "stop")
        finally:
            self.client.close()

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

    def test_pause_resume_and_parallel_rooms(self):
        first = self.pair(self.a, self.b)
        second = self.pair(self.a, self.c)
        waiting = self.client.dispatch("wait", {"room": first}, self.a, defer=True)
        self.assertTrue(self.call(self.a, "listener_status", room=first)["waiting"])
        self.assertEqual(
            self.call(self.a, "wait", room=first)["error"], "ALREADY_WAITING"
        )
        self.call(self.c, "send", room=second, text="second", mid="1")
        self.assertEqual(
            self.call(self.a, "wait", room=second)["messages"][0]["text"], "second"
        )
        self.assertFalse(waiting.done())
        self.assertTrue(self.call(self.a, "pause", room=first)["paused"])
        self.assertEqual(waiting.result(1)["error"], "PAUSED")
        self.call(self.b, "send", text="first", mid="1")
        self.assertEqual(self.call(self.a, "room_info", room=first)["unread_count"], 1)
        self.call(self.a, "resume", room=first)
        self.assertEqual(
            self.call(self.a, "wait", room=first)["messages"][0]["text"], "first"
        )

    def test_stdio_wait_and_cancel(self):
        room = self.pair(self.a, self.b)
        catalog = tools(None, True)
        self.assertIn("wait", [item["name"] for item in catalog])
        self.assertNotIn("unread", [item["name"] for item in catalog])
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
                serve_tools(self.client, catalog, True)
            answers = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([a["id"] for a in answers], [2, 3])
            status, delivery = [
                json.loads(a["result"]["content"][0]["text"]) for a in answers
            ]
            self.assertTrue(status["waiting"])
            self.assertEqual(delivery["room"], room)
            self.assertEqual(delivery["messages"][0]["text"], "hello")
        finally:
            self.call(self.a, "stop", room=room)

    def test_single_check_does_not_block_stdio_and_keeps_cancelled_messages(self):
        room = self.pair(self.a, self.b)
        self.call(self.b, "send", text="keep", mid="1")
        request_started = threading.Event()
        release_request = threading.Event()
        seat = self.client.rooms[self.a["threadId"], room]
        request = seat.listener.request
        output = StringIO()

        def slow_unread(op, **kwargs):
            if op == "unread":
                request_started.set()
                release_request.wait(4)
            return request(op, **kwargs)

        def requests():
            yield json.dumps(dict(
                id=1,
                method="tools/call",
                params=dict(name="wait", _meta=self.a, arguments=dict(room=room, seconds=0)),
            ))
            self.assertTrue(request_started.wait(2))
            yield '{"id": 2, "method": "ping"}'
            self.assertEqual(json.loads(output.getvalue())["id"], 2)
            yield '{"method": "notifications/cancelled", "params": {"requestId": 1}}'
            release_request.set()

        with (
            patch.object(seat.listener, "request", side_effect=slow_unread),
            patch("bridge.sys.stdin") as stdin,
            patch("bridge.sys.stdout", output),
        ):
            try:
                stdin.buffer = requests()
                serve_tools(self.client, tools(None, True), True)
            finally:
                release_request.set()
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        self.assertEqual(self.call(self.a, "room_info")["unread_count"], 1)
        self.assertEqual(self.call(self.a, "wait")["messages"][0]["text"], "keep")

    def test_stdio_ack_follows_flush_and_retries_a_lost_reply(self):
        room = self.pair(self.a, self.b)
        self.call(self.b, "send", text="deliver", mid="1")
        seat = self.client.rooms[self.a["threadId"], room]
        request = seat.listener.request
        ack_complete = threading.Event()
        flushes = []
        ack_attempts = []

        class Output(StringIO):
            def flush(self):
                flushes.append(request("status")["unread_count"])
                return super().flush()

        def watch_ack(op, **kwargs):
            result = request(op, **kwargs)
            if op == "ack":
                ack_attempts.append((list(flushes), kwargs["seq"]))
                if len(ack_attempts) == 1:
                    raise TimeoutError("reply lost after commit")
                ack_complete.set()
            return result

        def requests():
            yield json.dumps(dict(
                id=1,
                method="tools/call",
                params=dict(name="wait", _meta=self.a, arguments=dict(room=room)),
            ))
            self.assertTrue(ack_complete.wait(5))

        output = Output()
        with (
            patch.object(seat.listener, "request", side_effect=watch_ack),
            patch("bridge.sys.stdin") as stdin,
            patch("bridge.sys.stdout", output),
        ):
            stdin.buffer = requests()
            serve_tools(self.client, tools(None, True), True)
        self.assertEqual(ack_attempts, [([1], 1), ([1], 1)])
        self.assertEqual(self.call(self.a, "room_info")["unread_count"], 0)
        result = json.loads(output.getvalue())["result"]["content"][0]["text"]
        self.assertEqual(json.loads(result)["messages"][0]["text"], "deliver")

    def test_automatic_listening_both_directions(self):
        room = self.pair(self.a, self.b)
        for src, dst in [(self.a, self.b), (self.b, self.a)]:
            wait = self.client.dispatch("wait", {"room": room}, dst, defer=True)
            self.call(src, "send", room=room, mid="first", text="hello")
            self.assertEqual(wait.result(4)["messages"][0]["text"], "hello")

    def test_idle_retains_unread_without_queuing(self):
        self.pair(self.a, self.b)
        with patch("wake.enqueue") as enqueue:
            self.call(self.b, "send", text="kept", mid="1")
            self.assertFalse(self.call(self.a, "listener_status")["waiting"])
            self.assertEqual(self.call(self.a, "room_info")["unread_count"], 1)
            self.assertEqual(self.call(self.a, "wait", seconds=0)["messages"][0]["text"], "kept")
            enqueue.assert_not_called()

    def test_queue_only_without_wait_and_preserves_unread(self):
        self.client.queue_cli = Path(sys.executable)
        self.client.options.update(handoff_seconds=0, poll_seconds=1)
        room = self.pair(self.a, self.b)
        queued = threading.Event()
        with patch("wake.subprocess.run", side_effect=lambda *a, **kw: queued.set()) as run:
            waiting = self.client.dispatch("wait", {"room": room}, self.a, defer=True)
            self.call(self.b, "send", text="active wait", mid="1")
            received = waiting.result(4)
            self.assertEqual(received["messages"][0]["seq"], 1)
            waiting.listener.delivered(received)
            run.assert_not_called()

            self.call(self.b, "send", text="private peer content", mid="2")
            self.assertTrue(queued.wait(4))
            self.call(self.b, "send", text="another message", mid="3")
            self.assertEqual(self.call(self.a, "room_info")["unread_count"], 2)
            self.assertEqual(
                [m["seq"] for m in self.call(self.a, "wait")["messages"]], [2, 3]
            )
            run.assert_called_once()
            argv = run.call_args.args[0]
            self.assertEqual(argv[1:5], ["queue", "--thread", self.a["threadId"], "--message"])
            self.assertEqual(argv[-1], f"GPTalk: wait(room={room})")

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
        self.assertEqual(self.call(self.c, "wait", seconds=0)["messages"], [])
        self.assertEqual(
            self.call(self.b, "send", mid="2", text="all", reply=1)["sent"], 2
        )
        self.assertEqual(self.call(self.c, "wait")["messages"][0]["seq"], 2)
        self.assertEqual(
            self.call(self.c, "send", mid="3", text="both", to=[1, 2], reply=2)["sent"],
            3,
        )
        self.assertEqual(self.call(self.a, "room_info")["unread_count"], 2)
        self.assertEqual(self.call(self.b, "room_info")["unread_count"], 2)
        self.client.drop((self.b["threadId"], room))
        self.assertEqual(self.call(self.b, "join", room=room)["member_id"], 2)
        self.assertEqual(
            [m["seq"] for m in self.call(self.b, "wait", seconds=0)["messages"]], [1, 3]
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
        (folder / "data.txt").write_bytes(b"second")
        second = self.call(self.b, "upload_file", filename="data.txt")["file_id"]
        self.assertEqual(
            self.call(self.b, "send", mid="one", text="file", files=[second])["sent"], fid
        )
        msg = self.call(self.a, "wait", seconds=0)["messages"][0]
        self.assertEqual(msg["files"], [second])
        self.assertNotIn("data", msg)
        out = self.call(self.a, "download_file", file_id=fid)
        self.assertEqual(Path(out["path"]).read_bytes(), b"relay")
        by_seq = self.call(self.a, "download_file", seq=msg["seq"])
        self.assertEqual(by_seq["file_id"], second)
        self.assertEqual(Path(by_seq["path"]).read_bytes(), b"second")
        self.assertEqual(
            self.call(self.a, "download_file", file_id=second)["path"], by_seq["path"]
        )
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
        self.assertFalse(self.call(self.a, "set_yolo", enabled=False)["yolo"])
        self.assertFalse(self.call(self.a, "room_info")["yolo"])

    def test_set_yolo_applies_to_the_bound_room_across_workers(self):
        first = self.pair(self.a, self.b)
        second = self.pair(self.a, self.c)
        other_thread = {"threadId": str(uuid4())}
        self.assertEqual(
            self.call(other_thread, "set_yolo", room=first, enabled=True)["error"],
            "ROOM_NOT_BOUND",
        )
        self.assertEqual(
            self.call(self.a, "set_yolo", room=first, enabled="true")["error"],
            "INVALID_ENABLED",
        )
        waiting = self.client.dispatch("wait", {"room": first}, self.a, defer=True)

        replacement = Client(self.client.path)
        self.addCleanup(replacement.close)
        self.assertTrue(
            replacement.dispatch("set_yolo", {"room": first, "enabled": True}, self.a)["yolo"]
        )
        self.call(self.b, "send", room=first, mid="1", text="test")
        batch = waiting.result(3)
        self.assertTrue(batch["yolo"])
        waiting.listener.delivered(batch)
        self.assertFalse(self.call(self.b, "room_info", room=first)["yolo"])
        self.assertFalse(self.call(self.a, "room_info", room=second)["yolo"])

        reloaded = Client(self.client.path)
        self.addCleanup(reloaded.close)
        self.assertTrue(reloaded.dispatch("room_info", {"room": first}, self.a)["yolo"])
        self.assertFalse(
            reloaded.dispatch("set_yolo", {"room": first, "enabled": False}, self.a)["yolo"]
        )
        self.assertFalse(self.call(self.a, "room_info", room=first)["yolo"])
        self.assertFalse(self.call(self.a, "wait", seconds=0, room=first)["yolo"])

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
        for i in range(120):
            self.assertEqual(
                self.call(self.a, "send", mid=str(i), text="batch")["sent"], i + 1
            )
        hist = self.call(self.b, "history")
        self.assertEqual(
            (hist["total"], len(hist["items"]), hist["items"][0]["seq"]), (120, 40, 81)
        )
        self.assertEqual(self.call(self.b, "history", sender=2)["matched"], 0)
        batches = [self.call(self.b, "wait", seconds=s) for s in (5, 0, 0, 0)]
        self.assertEqual([len(batch["messages"]) for batch in batches], [50, 50, 20, 0])
        self.assertEqual([batch["has_more"] for batch in batches], [True, True, False, False])
        self.assertEqual(
            [m["seq"] for batch in batches for m in batch["messages"]],
            list(range(1, 121)),
        )

    def test_wait_uses_client_timeout(self):
        self.client.options["wait_seconds"] = 1
        self.call(self.a, "create")
        pending = self.client.dispatch("wait", {}, self.a, defer=True)
        self.assertTrue(pending.result(2)["timeout"])
        self.assertFalse(self.call(self.a, "listener_status")["waiting"])
        self.assertEqual(self.call(self.a, "wait", seconds=301)["error"], "INVALID_SECONDS")
        pending = self.client.dispatch("wait", {"seconds": 300}, self.a, defer=True)
        self.assertTrue(self.call(self.a, "listener_status")["waiting"])
        pending.listener.cancel_wait(pending)
        self.assertTrue(pending.cancelled())
        immediate = self.call(self.a, "wait", seconds=0)
        self.assertEqual(immediate["messages"], [])
        self.assertNotIn("timeout", immediate)

    def test_restore_after_mcp_replacement(self):
        room = self.pair(self.a, self.b)
        other_room = self.pair(self.a, self.c)
        key = self.a["threadId"], room
        old = self.client.rooms[key]
        marker = old.marker.read_bytes()
        waiting = self.client.dispatch("wait", {"room": room}, self.a, defer=True)
        replacement = Client(self.client.path)
        self.addCleanup(replacement.close)

        def invoke(op, **args):
            return replacement.dispatch(op, {"room": room, **args}, self.a)

        self.assertEqual(len(invoke("list_rooms")["rooms"]), 2)
        self.assertEqual(old.marker.read_bytes(), marker)
        self.assertTrue(old.listener.owns_binding())
        self.assertEqual(invoke("wait", seconds=0)["error"], "LISTENER_IN_USE")
        self.assertFalse(waiting.done())
        self.call(self.a, "pause", room=room)
        self.assertEqual(waiting.result(1)["error"], "PAUSED")
        self.client.drop(key)
        self.assertFalse(old.listener.owns_binding())
        self.assertEqual(invoke("wait")["error"], "PAUSED")
        self.assertTrue(invoke("resume")["listening"])
        self.assertTrue(self.call(self.a, "listener_status", room=other_room)["listening"])
        self.call(self.b, "send", room=room, text="still here", mid="1")
        self.assertEqual(invoke("wait")["messages"][0]["text"], "still here")
        self.call(self.b, "leave_room")
        self.assertEqual(replacement.dispatch("list_rooms", {}, self.b)["rooms"], [])
        self.assertEqual(invoke("room_info")["member_count"], 1)
        invoke("dissolve")
