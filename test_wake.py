"""Local regression tests. No account, SSH connection, or CLI invocation needed."""

import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from bridge import Bridge
from wake import Listener, preferences
from direct import insert, notify, SharedHost
import os
import json


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.target = str(uuid4())
        self.rpc = Mock()
        self.listener = Listener(sys.executable, self.rpc)
        self.listener.target = self.target
        self.message = {"message": {"seq": 3, "text": "PRIVATE_PEER_CONTENT"}}

    def test_settings_and_direct_routes(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "delivery.json"
            self.assertEqual(preferences(path)["history_limit"], 40)
            path.write_text('{"cooldown_seconds":12}')
            self.assertEqual(preferences(path)["cooldown_seconds"], 12)
            path.write_text('{"cooldown_seconds":false}')
            with self.assertRaises(ValueError):
                preferences(path)
        host = Mock()
        thread = dict(
            id=self.target,
            status=dict(type="active"),
            turns=[dict(id="t", status="inProgress")],
        )
        host.call.return_value = {"thread": thread}
        self.assertEqual(insert(host, self.target, "123456abcdef"), "steer")
        self.assertEqual(host.call.call_args.kwargs["expectedTurnId"], "t")
        thread["status"]["type"] = "idle"
        self.assertEqual(insert(host, self.target, "123456abcdef"), "start")
        self.assertEqual(host.call.call_args.args[0], "turn/start")

    @patch.dict(os.environ, GPTALK_HOST_PORT="12345", GPTALK_HOST_TOKEN="test")
    @patch("websockets.sync.client.connect")
    def test_shared_transport(self, connect):
        ws = connect.return_value
        thread = dict(
            id=self.target,
            status=dict(type="active"),
            turns=[dict(id="turn", status="inProgress")],
        )
        ws.recv.side_effect = [
            json.dumps(event)
            for event in [
                dict(id=1, result={}),
                dict(method="notification"),
                dict(id=2, result=dict(thread=thread)),
                dict(id=3, result={}),
            ]
        ]
        self.assertEqual(notify("unused", self.target, "123456abcdef"), "steer")
        self.assertEqual(connect.call_args.args, ("ws://127.0.0.1:12345",))
        self.assertIsNone(connect.call_args.kwargs["proxy"])
        self.assertEqual(
            connect.call_args.kwargs["additional_headers"]["Authorization"],
            "Bearer test",
        )
        self.assertEqual(json.loads(ws.send.call_args.args[0])["method"], "turn/steer")
        ws.close.assert_called_once()
        with self.assertRaises(ValueError):
            with SharedHost(("12345/path", "test")):
                self.fail("invalid port")

    @patch.dict(os.environ, GPTALK_HOST_PORT="12345", GPTALK_HOST_TOKEN="")
    def test_incomplete_host(self):
        with self.assertRaises(ConnectionError):
            notify("unused", self.target, "123456abcdef")

    def test_v2_long_poll_retries_network_timeouts(self):
        self.listener.group = True
        self.rpc.side_effect = [TimeoutError() for _ in range(4)] + [{"stopped": True}]
        with patch.object(self.listener.cancel, "wait"):
            self.listener.listen()
        self.assertEqual(self.rpc.call_count, 5)
        self.assertTrue(self.listener.cancel.is_set())
        from transport import post

        with patch("transport.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value.status = 200
            connection.return_value.getresponse.return_value.read.return_value = b"{}"
            post({"url": "http://127.0.0.1"}, {"op": "v2_wait", "seconds": 90})
            self.assertGreater(connection.call_args.kwargs["timeout"], 90)

    def test_binding_requires_verified_join(self):
        with TemporaryDirectory() as d, patch("bridge.rpc") as rpc:
            path = Path(d) / "seat.json"
            path.write_text('{"role":"B"}')
            b = Bridge(path, sys.executable)
            meta = {"threadId": self.target}
            self.assertEqual(
                b.dispatch("join", meta, None)["error"], "MISSING_THREAD_ID"
            )
            rpc.assert_not_called()
            rpc.return_value = {"error": "BAD_INVITE"}
            b.dispatch("join", {}, meta)
            self.assertEqual(b.dispatch("listen", {}, meta)["error"], "JOIN_FIRST")
            rpc.return_value = {"joined": "room"}
            b.dispatch("join", {}, meta)
            other = {"threadId": str(uuid4())}
            for name in ("listen", "send", "history", "download_file", "stop"):
                self.assertEqual(
                    b.dispatch(name, meta, other)["error"], "THREAD_MISMATCH"
                )
            self.assertEqual(rpc.call_count, 2)

    def test_single_worker(self):
        gate = threading.Event()
        self.rpc.side_effect = lambda *a, **kw: (gate.wait(3), {"stopped": True})[1]
        try:
            self.listener.start()
            first = self.listener.worker
            self.listener.start()
            self.assertIs(first, self.listener.worker)
        finally:
            gate.set()
            self.listener.worker.join(4)
        self.assertFalse(self.listener.status()["listening"])

    @patch("wake.subprocess.run")
    def test_renew_cursor_and_fixed_notice(self, run):
        self.rpc.side_effect = [
            {"timeout": True},
            self.message,
            {"active": True},
            {"stopped": True},
        ]
        self.listener.listen()
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[1:5], ["queue", "--thread", self.target, "--message"])
        self.assertNotIn("PRIVATE_PEER_CONTENT", argv[-1])
        self.assertIn("#3", argv[-1])
        self.rpc.assert_called_with("wait", after=3, seconds=60)

    @patch("wake.enqueue")
    def test_no_backlog_after_stop(self, enqueue):
        self.rpc.side_effect = [self.message, {"active": False}]
        self.listener.listen()
        enqueue.assert_not_called()

    @patch("wake.enqueue")
    def test_ambiguous_timeout_does_not_retry(self, enqueue):
        self.rpc.side_effect = [self.message, {"active": True}]
        enqueue.side_effect = subprocess.TimeoutExpired("queue", 15)
        self.listener.listen()
        enqueue.assert_called_once()
        self.assertEqual(self.listener.cursor, 0)
        self.assertEqual(self.listener.error, "TimeoutExpired")


if __name__ == "__main__":
    unittest.main()
