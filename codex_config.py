"""Codex App Server stdio client used to update MCP registration settings."""

import json
from pathlib import Path
import subprocess
import threading


class AppServer:
    def __init__(self, command, timeout=15):
        self.command = command
        self.timeout = timeout
        self.serial = 0

    def __enter__(self):
        self.proc = subprocess.Popen(
            self.command,
            stdin=-1,
            stdout=-1,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf8",
        )
        self.timer = threading.Timer(self.timeout, self.proc.kill)
        self.timer.daemon = True
        self.timer.start()
        return self.initialize()

    def initialize(self):
        try:
            self.call(
                "initialize",
                clientInfo={"name": "gptalk", "version": "1.5"},
                capabilities={"experimentalApi": True},
            )
            self.send({"method": "initialized", "params": {}})
            return self
        except Exception:
            self.__exit__()
            raise

    def __exit__(self, *args):
        self.timer.cancel()
        self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()

    def send(self, data):
        print(json.dumps(data), file=self.proc.stdin, flush=True)

    def call(self, method, **params):
        self.serial += 1
        self.send(dict(id=self.serial, method=method, params=params))
        for line in self.proc.stdout:
            event = json.loads(line)
            if "method" in event or event.get("id") != self.serial:
                continue
            if "error" in event:
                raise OSError("APP_SERVER_RPC_FAILED")
            return event["result"]
        raise ConnectionError("APP_SERVER_UNAVAILABLE")
