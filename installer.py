"""GPTalk provisioning. No credentials are passed in command-line arguments."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile

from attachments import MAX_BYTES, valid_name
from codex_config import AppServer
from settings import BASE

ROOT = BASE.parent
RECORD = BASE / "gptalk.install.json"
PROFILE = BASE / "client.json"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def private_dir():
    os.umask(0o077)
    require(
        not BASE.is_symlink() and not getattr(BASE, "is_junction", lambda: False)(),
        "Unsafe .local directory",
    )
    if not BASE.exists():
        BASE.mkdir(mode=0o700)
        if os.name == "nt":
            who = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
            sid = re.search(rb"S-1-[0-9-]+", who)[0].decode()
            subprocess.run(
                [
                    "icacls",
                    str(BASE),
                    "/inheritance:r",
                    "/grant:r",
                    f"*{sid}:(OI)(CI)F",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    if os.name != "nt":
        require(BASE.stat().st_mode & 0o077 == 0, "Restrict .local permissions to 0700")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def codex(path):
    value = path or os.getenv("GPTALK_CODEX") or shutil.which("codex")
    require(
        value and Path(value).is_file(), "Supply --codex with the path to the Codex CLI"
    )
    return str(Path(value).absolute())


def cli(exe, *args):
    p = subprocess.run(
        [exe, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=30
    )
    require(
        p.returncode == 0,
        "Codex command failed: "
        + " ".join(args[:2])
        + "; check CLI version and config",
    )
    return p.stdout


def matches(row, cmd):
    transport = row.get("transport", {})
    return (
        transport.get("type") == "stdio"
        and transport.get("command") == cmd[0]
        and transport.get("args") == cmd[1:]
    )


def entrypoint(action):
    try:
        action()
    except (
        OSError,
        subprocess.SubprocessError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
    ) as e:
        sys.exit(
            "GPTalk: "
            + (str(e) if isinstance(e, (RuntimeError, OSError)) else type(e).__name__)
        )


def registration(exe):
    rows = json.loads(cli(exe, "mcp", "list", "--json"))
    return next((r for r in rows if r["name"] == "gptalk"), None)


def command(wake_cli=None):
    cmd = [sys.executable, "-B", str(ROOT / "bridge.py"), "--client"]
    return cmd + ["--wake-cli", wake_cli] if wake_cli else cmd


def is_client_command(cmd):
    base = command()
    return cmd == base or (
        isinstance(cmd, list)
        and len(cmd) == len(base) + 2
        and cmd[:-2] == base
        and cmd[-2] == "--wake-cli"
    )


def supports_queue(exe):
    try:
        help_text = cli(exe, "queue", "--help")
    except (RuntimeError, subprocess.TimeoutExpired):
        return False
    return b"--thread" in help_text and b"--message" in help_text


def configure_wait(exe, args=None):
    changes = {"mcp_servers.gptalk.supports_parallel_tool_calls": True}
    if args is not None:
        changes["mcp_servers.gptalk.args"] = args
    with AppServer([exe, "app-server", "--listen", "stdio://"]) as host:
        host.call(
            "config/batchWrite",
            edits=[
                dict(keyPath=key, value=value, mergeStrategy="replace")
                for key, value in changes.items()
            ],
        )


def probe(cmd):
    packets = [
        dict(id=1, method="initialize", params={"protocolVersion": "2025-06-18"}),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/list"),
        dict(
            id=3, method="tools/call", params={"name": "client_status", "arguments": {}}
        ),
    ]
    raw = "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in packets)
    output = subprocess.check_output(cmd, input=raw.encode(), timeout=15)
    init, listing, status = [json.loads(x)["result"] for x in output.splitlines()]
    names = {x["name"] for x in listing["tools"]}
    require(
        init["serverInfo"]["name"] == "gptalk"
        and "client_status" in names
        and not status.get("isError"),
        "MCP handshake failed",
    )
    info = json.loads(status["content"][0]["text"])
    if info["configured"]:
        require(
            {"join", "create", "history", "send", "download_file", "wait"} <= names
            and "unread" not in names,
            "Missing room tools",
        )
    print(
        "MCP OK:",
        info["mode"],
        (
            "address configured"
            if info["configured"]
            else "no address configured (offline)"
        ),
    )


def install(exe, wait_only=False):
    private_dir()
    row = registration(exe)
    if row:
        previous = read(RECORD) if RECORD.exists() else None
        require(
            previous and matches(row, previous) and row["enabled"],
            "Existing gptalk entry differs or is unmanaged; not overwriting",
        )
        require(
            is_client_command(previous),
            "Existing gptalk entry uses a different environment; not overwriting",
        )
    cmd = command(exe if not wait_only and supports_queue(exe) else None)
    probe(cmd)
    if not row:
        cli(exe, "mcp", "add", "gptalk", "--", *cmd)
        RECORD.write_text(json.dumps(cmd), encoding="utf8")
    configure_wait(exe, args=cmd[1:] if row and previous != cmd else None)
    row = registration(exe)
    require(
        row and matches(row, cmd) and row["enabled"], "Registration verification failed"
    )
    RECORD.write_text(json.dumps(cmd), encoding="utf8")
    print("Registered gptalk. Restart Codex to reload it.")


def uninstall(exe):
    row = registration(exe)
    if not row:
        print("Already unregistered")
        return
    require(
        RECORD.exists() and matches(row, read(RECORD)),
        "Unmanaged or changed registration; not removing",
    )
    cli(exe, "mcp", "remove", "gptalk")
    require(not registration(exe), "Removal failed")
    RECORD.unlink()
    print("Removed gptalk. Local files, configuration and Conda environment retained.")


def configure(args):
    from transport import endpoint, read_create_password

    private_dir()
    url = endpoint(args.address)
    if url.startswith("http://"):
        require(not args.ca, "HTTP does not use a CA")
        print(
            "WARNING: HTTP sends invitations, messages and files in cleartext. Trusted LAN only."
        )
    profile = {"url": url}
    if args.attachment:
        path = args.attachment.resolve(strict=True)
        require(
            path.is_file()
            and valid_name(path.name)
            and path.stat().st_size <= MAX_BYTES,
            "Invalid attachment",
        )
        profile["staged"] = str(path)
    if args.ca:
        profile["ca"] = str(args.ca.resolve(strict=True))
    password_file = getattr(args, "create_password_file", None)
    if password_file:
        require(url.startswith("https://"), "A create password requires HTTPS")
        path = password_file.resolve(strict=True)
        read_create_password(path)
        profile["create_password_file"] = str(path)
    output = NamedTemporaryFile(
        dir=PROFILE.parent,
        prefix="client-",
        suffix=".tmp",
        delete=False,
        encoding="utf8",
        mode="w",
    )
    temp = Path(output.name)
    try:
        with output:
            json.dump(profile, output)
        temp.replace(PROFILE)
    finally:
        temp.unlink(missing_ok=True)
    print("Local address saved. Reload MCP before using the room.")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("install", "uninstall"):
        sub = commands.add_parser(mode)
        sub.add_argument("--codex")
        if mode == "install":
            sub.add_argument("--wait", action="store_true")
    sub = commands.add_parser("configure")
    sub.add_argument("address")
    sub.add_argument("--attachment", type=Path)
    sub.add_argument("--ca", type=Path)
    sub.add_argument("--create-password-file", type=Path)
    args = parser.parse_args()
    if args.mode == "configure":
        return configure(args)
    exe = codex(args.codex)
    if args.mode == "uninstall":
        return uninstall(exe)
    install(exe, wait_only=args.wait)


if __name__ == "__main__":
    entrypoint(main)
