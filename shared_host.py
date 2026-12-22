"""Launch a local Codex TUI with an authenticated shared App Server."""

import argparse
from contextlib import contextmanager
import hashlib
import os
import secrets
import socket
import subprocess
import time

from direct import SharedHost
from installer import RECORD, read, codex


@contextmanager
def shared(exe):
    try:
        from websockets.sync.client import connect
    except ImportError as exc:
        raise RuntimeError(
            "Install websockets>=15,<17 in the GPTalk environment"
        ) from exc
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    token = secrets.token_urlsafe(32)
    url = "ws://127.0.0.1:" + port
    env = dict(os.environ, GPTALK_HOST_PORT=port, GPTALK_HOST_TOKEN=token)
    args = [
        exe,
        "app-server",
        "--listen",
        url,
        "--ws-auth",
        "capability-token",
        "--ws-token-sha256",
        hashlib.sha256(token.encode()).hexdigest(),
        "-c",
        'mcp_servers.gptalk.env_vars=["GPTALK_HOST_PORT","GPTALK_HOST_TOKEN"]',
    ]
    proc = subprocess.Popen(
        args,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError("App Server failed to start")
            try:
                with SharedHost((port, token)):
                    break
            except ConnectionRefusedError:
                time.sleep(0.1)
        else:
            raise TimeoutError("App Server did not become ready")
        yield url, env
    finally:
        proc.kill()
        proc.wait()


def installed_cli(override):
    if not override and RECORD.is_file():
        registered = read(RECORD)
        if "--wake-cli" in registered:
            override = registered[registered.index("--wake-cli") + 1]
    return codex(override)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex")
    opts = parser.parse_args()
    opts.codex = installed_cli(opts.codex)
    with shared(opts.codex) as (url, env):
        raise SystemExit(
            subprocess.call(
                [
                    opts.codex,
                    "--remote",
                    url,
                    "--remote-auth-token-env",
                    "GPTALK_HOST_TOKEN",
                ],
                env=env,
            )
        )
