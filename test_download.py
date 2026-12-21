import base64
import hashlib
import tempfile
import unittest
from pathlib import Path

from attachments import save_download
from bridge import tools


class DownloadTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.packet = dict(
            filename="sample.pdf",
            sha=hashlib.sha256(b"abc").hexdigest(),
            data=base64.b64encode(b"abc").decode(),
        )

    def test_corrupt_or_unsafe_download_writes_nothing(self):
        for patch in (
            dict(data="!"),
            dict(sha="0" * 64),
            dict(filename="../test.txt"),
            dict(filename="sample.exe"),
        ):
            result = save_download(self.root, "room123", 1, {**self.packet, **patch})
            self.assertIn("error", result)
        self.assertFalse(list(self.root.iterdir()))

    def test_only_download_is_exposed(self):
        for wake in (False, True):
            names = {t["name"] for t in tools(None, wake)}
            self.assertIn("download_file", names)
            self.assertNotIn("read_file", names)
