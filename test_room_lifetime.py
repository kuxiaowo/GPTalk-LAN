"""Room lifetime tests with an isolated database and simulated wall clock."""

import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server import run


class RoomLifetimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.room = secrets.token_hex(6)
        self.session = secrets.token_urlsafe(32)
        self.invite = secrets.token_urlsafe(24)

    def request(self, op, **args):
        return run(
            dict(room=self.room, session=self.session, op=op, **args), web_dir=self.data
        )

    def test_one_hour_from_creation_without_count_limit(self):
        with patch("server.time.time", return_value=1000) as clock:
            self.request("create", invite=self.invite)
            clock.return_value += 301
            for n in range(1, 102):
                result = self.request("send", mid=str(n), text="test")
                self.assertEqual(result["sent"], n)
            clock.return_value = 4599.99
            self.assertEqual(self.request("send", mid="last", text="test")["sent"], 102)
            self.assertTrue(self.request("history")["active"])
            clock.return_value = 4600
            with self.assertRaisesRegex(ValueError, "STOPPED"):
                self.request("send", mid="late", text="test")
            self.assertEqual(self.request("wait", after=102), {"stopped": True})
            history = self.request("history")
            self.assertFalse(history["active"])
            self.assertEqual(len(history["items"]), 102)

    def test_manual_stop_and_deduplication(self):
        self.request("create", invite=self.invite)
        for _ in range(2):
            self.assertEqual(self.request("send", mid="same", text="test")["sent"], 1)
        self.request("stop")
        with self.assertRaisesRegex(ValueError, "STOPPED"):
            self.request("send", mid="next", text="test")
