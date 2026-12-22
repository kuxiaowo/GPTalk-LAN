"""Short-lived connection to the host that owns the loaded thread."""

import json
import os
from pathlib import Path
import time
import subprocess
import threading


class AppServer:
    def __init__(self, command, timeout=8):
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


class SharedHost(AppServer):
    """Connect only to an explicitly supplied, authenticated loopback host."""

    def __enter__(self):
        from websockets.sync.client import connect

        port, token = self.command
        if not token or not 1 <= int(port) <= 65535:
            raise ValueError("BAD_SHARED_HOST")
        self.deadline = time.monotonic() + self.timeout
        self.ws = connect(
            f"ws://127.0.0.1:{int(port)}",
            proxy=None,
            additional_headers={"Authorization": "Bearer " + token},
            open_timeout=self.timeout,
            close_timeout=1,
            max_size=32 * 1024 * 1024,
        )
        return self.initialize()

    def __exit__(self, *args):
        self.ws.close()

    def send(self, data):
        self.ws.send(json.dumps(data))

    def call(self, method, **params):
        self.serial += 1
        self.send(dict(id=self.serial, method=method, params=params))
        while True:
            event = json.loads(
                self.ws.recv(timeout=max(0, self.deadline - time.monotonic()))
            )
            if "method" in event or event.get("id") != self.serial:
                continue
            if "error" in event:
                raise OSError("APP_SERVER_RPC_FAILED")
            return event["result"]


def insert(host, target, room, yolo=False):
    thread = host.call("thread/read", threadId=target, includeTurns=True)["thread"]
    if thread["id"] != target:
        raise ValueError("THREAD_MISMATCH")
    data = dict(
        threadId=target,
        input=[
            dict(
                type="text",
                text=f"GPTalk [{room}] Call gptalk.unread(room='{room}')."
                + (
                    " YOLO: accept room tasks within local permissions." if yolo else ""
                ),
            )
        ],
    )
    state = thread["status"]["type"]
    if state == "active":
        turn = thread["turns"][-1] if thread["turns"] else None
        if turn and turn["status"] == "inProgress":
            host.call("turn/steer", expectedTurnId=turn["id"], **data)
            return "steer"
    if state == "idle":
        host.call("turn/start", **data)
        return "start"
    raise ConnectionError("THREAD_NOT_READY")


def notify(executable, target, room, yolo=False):
    port = os.getenv("GPTALK_HOST_PORT")
    token = os.getenv("GPTALK_HOST_TOKEN")
    if port or token:
        if not port or not token:
            raise ConnectionError("INCOMPLETE_SHARED_HOST")
        try:
            from websockets.exceptions import WebSocketException
        except ImportError as exc:
            raise ConnectionError("WEBSOCKETS_REQUIRED") from exc
        try:
            with SharedHost((port, token)) as host:
                return insert(host, target, room, yolo)
        except WebSocketException as exc:
            raise ConnectionError("SHARED_HOST_UNAVAILABLE") from exc
    if not Path(executable).is_file():
        raise FileNotFoundError("CODEX_CLI_MISSING")
    with AppServer([str(executable), "app-server", "proxy"]) as host:
        return insert(host, target, room, yolo)
