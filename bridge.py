"""Local stdio MCP adapter and SSH transport. Python standard library."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
from settings import BASE, ssh_command
from transport import post
from wake import Listener, thread_id


def rpc(config, op, **params):
    request = {
        **params,
        "op": op,
        "room": config["room"],
        "session": config.get("session", ""),
    }
    if op in ("create", "join"):
        request["invite"] = config["invite"]
    if "url" in config:
        return post(config, request)
    request["key"] = config["key"]
    cmd = ssh_command("python3 gptalk-v1/server.py")
    data = subprocess.check_output(
        cmd, input=json.dumps(request).encode() + b"\n", timeout=110
    )
    return json.loads(data)


def schema(name, desc, fields=None, required=()):
    return dict(
        name=name,
        description=desc,
        inputSchema=dict(
            type="object",
            properties={k: {"type": v} for k, v in (fields or {}).items()},
            required=list(required),
            additionalProperties=False,
        ),
    )


def tools(role, wake=False):
    access = "create" if role == "A" else "join"
    receive = (
        [
            schema(
                "listen",
                "Start background notifications for this persistent thread. Returns immediately. Do not wait.",
            ),
            schema(
                "listener_status", "Check background listener and last queued sequence."
            ),
        ]
        if wake
        else [
            schema(
                "wait",
                "Wait up to 90 seconds for next incoming message. On timeout call again.",
            )
        ]
    )
    access_tools = (
        [
            schema("create", "Create a private room and return a one-use invitation"),
            schema(
                "join",
                "Join with a room and invitation supplied by the user",
                dict(room="string", invite="string"),
                ["room", "invite"],
            ),
        ]
        if role is None
        else [
            schema(
                access,
                access + " the configured private GPTalk room with local credentials",
            ),
        ]
    )
    return access_tools + [
        schema(
            "send",
            "Send one text, optionally attach your preselected file. Use unique mid per message.",
            dict(mid="string", text="string", reply="integer", attach="boolean"),
            ["mid", "text"],
        ),
        *receive,
        schema(
            "read_file",
            "Download the received file at message seq. Offset in characters.",
            dict(seq="integer", offset="integer"),
            ["seq"],
        ),
        schema("history", "Show the shared transcript"),
        schema("stop", "Stop both seats"),
    ]


class Bridge:
    def __init__(self, path, wake_cli=None):
        self.path = path
        self.config = json.loads(path.read_text(encoding="utf8"))
        self.config["session"] = secrets.token_urlsafe(32)
        self.cursor = 0
        self.bound = None
        self.listener = (
            Listener(wake_cli, lambda op, **kw: rpc(self.config, op, **kw))
            if wake_cli
            else None
        )

    def dispatch(self, name, args, meta):
        if "url" in self.config:
            target = thread_id(meta)
            if not target:
                return {"error": "MISSING_THREAD_ID"}
            if self.bound and target != self.bound:
                return {"error": "THREAD_MISMATCH"}
            if name in ("create", "join"):
                if self.bound:
                    return {"error": "ALREADY_BOUND"}
                if name == "create":
                    if "room" not in self.config or self.config.get("role") != "A":
                        self.config.update(
                            room=secrets.token_hex(6),
                            invite=secrets.token_urlsafe(24),
                            role="A",
                        )
                else:
                    self.config.update(
                        room=args["room"], invite=args["invite"], role="B"
                    )
                result = rpc(self.config, name)
                success = "created" if name == "create" else "joined"
                if result.get(success) == self.config["room"] and result.get(success):
                    self.bound = target
                    if self.listener:
                        self.listener.target = target
                    if name == "create":
                        result["invite"] = self.config["invite"]
                return result
            if not self.bound:
                return {"error": "JOIN_FIRST"}
        listener = self.listener
        if not listener:
            return self.call(name, args)
        target = thread_id(meta)
        if not target:
            return {"error": "MISSING_THREAD_ID"}
        if listener.target and listener.target != target:
            return {"error": "THREAD_MISMATCH"}
        if name == "listen":
            return listener.start()
        if name == "listener_status":
            return listener.status()
        if name == "wait":
            return {"error": "USE_LISTEN"}
        if not listener.target and name not in ("create", "join"):
            return {"error": "JOIN_FIRST"}
        result = self.call(name, args)
        if "created" in result or "joined" in result:
            listener.target = target
        if result.get("stopped"):
            listener.cancel.set()
        return result

    def call(self, name, args):
        cfg = self.config
        params = {}
        if name == "send":
            if not isinstance(args.get("text"), str) or not isinstance(
                args.get("mid"), str
            ):
                return {"error": "send requires text and mid strings"}
            params = {k: args[k] for k in ("text", "reply", "mid") if k in args}
            if args.get("attach"):
                if not cfg.get("staged"):
                    return {"error": "NO_STAGED_FILE"}
                p = Path(cfg["staged"])
                if p.is_symlink() or not p.is_file() or p.stat().st_size > 10485760:
                    return {"error": "INVALID_STAGED_FILE"}
                params.update(
                    filename=p.name, data=base64.b64encode(p.read_bytes()).decode()
                )
        elif name == "wait":
            params["after"] = self.cursor
        elif name == "read_file":
            seq = int(args["seq"])
            r = rpc(cfg, "file", seq=seq)
            if "error" in r:
                return r
            data = base64.b64decode(r["data"])
            if hashlib.sha256(data).hexdigest() != r["sha"]:
                return {"error": "HASH_MISMATCH"}
            if "url" in cfg:
                import re

                if not re.fullmatch(r"[0-9a-f]{12}", cfg["room"]) or not re.fullmatch(
                    r"[\w -]{1,90}\.(csv|txt|md)", r["filename"], re.I
                ):
                    return {"error": "INVALID_FILE"}
            dest = self.path.parent / "received"
            if "url" in cfg:
                dest = dest / cfg["room"]
            dest.mkdir(parents=True, exist_ok=True)
            (dest / (str(seq) + "-" + Path(r["filename"]).name)).write_bytes(data)
            text = data.decode("utf-8-sig")
            offset = max(0, int(args.get("offset", 0)))
            part = text[offset : offset + 4000]
            return dict(
                filename=r["filename"],
                content=part,
                next_offset=offset + len(part),
                eof=offset + len(part) >= len(text),
                verified=True,
            )
        elif name not in ("create", "join", "stop", "history"):
            return {"error": "UNKNOWN_TOOL"}
        result = rpc(cfg, name, **params)
        if "message" in result:
            self.cursor = result["message"]["seq"]
        return result


def serve(path, wake_cli=None, client=False):
    bridge = Bridge(path, wake_cli) if not client or path.is_file() else None
    catalog = (
        tools(None if client else bridge.config["role"], bool(wake_cli))
        if bridge
        else []
    )
    if client:
        catalog.append(
            schema(
                "client_status",
                "Check local GPTalk setup without connecting to a server.",
            )
        )
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        method = msg["method"]
        p = msg.get("params", {})
        answer = {"jsonrpc": "2.0", "id": msg["id"]}
        if method == "initialize":
            answer["result"] = dict(
                protocolVersion=p["protocolVersion"],
                capabilities={"tools": {}},
                serverInfo={"name": "gptalk", "version": "1.0"},
            )
        elif method == "tools/list":
            answer["result"] = {"tools": catalog}
        elif method == "tools/call":
            try:
                if client and p["name"] == "client_status":
                    result = {
                        "configured": bridge is not None,
                        "mode": "wake" if wake_cli else "wait",
                    }
                elif not bridge:
                    result = {"error": "NOT_CONFIGURED"}
                else:
                    result = bridge.dispatch(
                        p["name"], p.get("arguments", {}), p.get("_meta")
                    )
            except Exception as e:
                result = {"error": type(e).__name__}
            answer["result"] = {
                "content": [
                    {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                ],
                "isError": "error" in result,
            }
        elif method == "ping":
            answer["result"] = {}
        else:
            answer["error"] = {"code": -32601, "message": "Unsupported method"}
        print(json.dumps(answer), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("seat", type=Path, nargs="?")
    group.add_argument("--client", action="store_true")
    parser.add_argument("--wake-cli", type=Path)
    opts = parser.parse_args()
    serve(
        BASE / "client.json" if opts.client else opts.seat, opts.wake_cli, opts.client
    )
