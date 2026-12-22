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


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.target = str(uuid4())
        self.rpc = Mock()
        self.listener = Listener(sys.executable, self.rpc)
        self.listener.target = self.target
        self.message = {"message": {"seq": 3, "text": "PRIVATE_PEER_CONTENT"}}

    def test_settings(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "delivery.json"
            self.assertEqual(preferences(path)["history_limit"], 40)
            self.assertEqual(preferences(path)["wait_seconds"], 300)
            path.write_text('{"cooldown_seconds":12,"wait_seconds":12}')
            self.assertEqual(preferences(path)["wait_seconds"], 12)
            path.write_text('{"wait_seconds":false}')
            with self.assertRaises(ValueError):
                preferences(path)

    def test_v2_long_poll_retries_network_timeouts(self):
        from concurrent.futures import Future

        self.listener = Listener(None, self.rpc)
        self.listener.pending = Future()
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
