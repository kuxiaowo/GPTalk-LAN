"""Offline installer and local TLS tests. Neither needs Codex credentials."""

import json
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from bridge import Bridge, rpc
import installer
from provider import Provider
from transport import endpoint, post


class InstallerTests(unittest.TestCase):
    def test_offline_mcp(self):
        with tempfile.TemporaryDirectory() as d:
            for f in ["bridge.py", "settings.py", "transport.py", "wake.py"]:
                shutil.copyfile(installer.ROOT / f, Path(d) / f)
            installer.probe(
                [sys.executable, "-B", str(Path(d) / "bridge.py"), "--client"]
            )

    def test_refuse_other_installs(self):
        row = {"name": "gptalk", "transport": {"command": "other", "args": []}}
        with tempfile.TemporaryDirectory() as d, patch.object(
            installer, "BASE", Path(d)
        ), patch.object(installer, "RECORD", Path(d) / "missing"), patch.object(
            installer, "registration", return_value=row
        ), patch.object(
            installer, "cli"
        ) as cli:
            with self.assertRaises(RuntimeError):
                installer.install("example", False)
            with self.assertRaises(RuntimeError):
                installer.uninstall("example")
            cli.assert_not_called()

    def test_http_local_proxy(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            with self.assertRaises(ValueError):
                Provider(("0.0.0.0", 0), None, None, data)
            host = Provider(("127.0.0.1", 0), None, None, data)
            threading.Thread(target=host.serve_forever, daemon=True).start()
            try:
                cfg = {"url": f"http://127.0.0.1:{host.server_port}/gptalk"}
                self.assertEqual(post(cfg, {"op": "ping"}), {"gptalk": 1})
                with self.assertRaises(ValueError):
                    post(dict(cfg, ca="not-applicable"), {"op": "ping"})
            finally:
                host.shutdown()
                host.server_close()

    def test_origin(self):
        self.assertEqual(
            endpoint("https://chat.example:8443/"), "https://chat.example:8443"
        )
        for bad in [
            "http://chat.example",
            "http://203.0.113.1",
            "http://127.0.0.1/other",
            "http://127.0.0.1@203.0.113.1",
            "https://x@example.com",
            "https://chat.example/f",
            "https://chat.example?q=1",
        ]:
            with self.assertRaises(ValueError):
                endpoint(bad)


@unittest.skipUnless(
    shutil.which("openssl"), "openssl needed for a temporary TLS certificate"
)
class RoomTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        config = root / "openssl.cnf"
        config.write_text("[req]\ndistinguished_name=dn\n[dn]\n")
        cert, key = root / "tls.pem", root / "tls.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-config",
                str(config),
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            stderr=subprocess.PIPE,
        )
        host = Provider(("127.0.0.1", 0), cert, key, root / "data")
        threading.Thread(target=host.serve_forever, daemon=True).start()
        self.addCleanup(host.server_close)
        self.addCleanup(host.shutdown)
        self.cfg = {
            "url": "https://127.0.0.1:" + str(host.server_port),
            "ca": str(cert),
        }
        self.a, self.b, self.other = [{"threadId": str(uuid4())} for _ in range(3)]
        self.clients = []
        for name in ("a", "b", "other"):
            folder = root / name
            folder.mkdir()
            profile = folder / "client.json"
            sample = folder / (name + ".csv")
            sample.write_bytes(("id\n" + name).encode())
            profile.write_text(json.dumps(dict(self.cfg, staged=str(sample))))
            self.clients.append(Bridge(profile))

    def test_address_invitation_and_files(self):
        a, b, x = self.clients
        self.assertEqual(post(self.cfg, {"op": "ping"}), {"gptalk": 1})
        with self.assertRaises(ssl.SSLCertVerificationError):
            post({"url": self.cfg["url"]}, {"op": "ping"})
        created = a.dispatch("create", {}, self.a)
        invite = {"room": created["created"], "invite": created["invite"]}
        self.assertEqual(
            b.dispatch("join", dict(invite, invite="wrong"), self.b)["error"],
            "BAD_INVITE",
        )
        self.assertEqual(b.dispatch("join", invite, self.b)["joined"], invite["room"])
        self.assertEqual(x.dispatch("join", invite, self.other)["error"], "SEAT_BUSY")
        self.assertEqual(rpc(x.config, "history")["error"], "NOT_MEMBER")
        self.assertEqual(
            a.dispatch("history", {}, self.other)["error"], "THREAD_MISMATCH"
        )
        for n, (src, dst, first, second, name) in enumerate(
            [(a, b, self.a, self.b, "a"), (b, a, self.b, self.a, "b")], 1
        ):
            self.assertEqual(
                src.dispatch("send", dict(text="ok", mid=str(n), attach=True), first)[
                    "sent"
                ],
                n,
            )
            self.assertEqual(dst.dispatch("wait", {}, second)["message"]["seq"], n)
            self.assertEqual(
                dst.dispatch("read_file", {"seq": n}, second)["content"], "id\n" + name
            )
        a.dispatch("stop", {}, self.a)
        self.assertEqual(
            b.dispatch("send", dict(mid="3", text="ok"), self.b)["error"], "STOPPED"
        )


if __name__ == "__main__":
    unittest.main()
