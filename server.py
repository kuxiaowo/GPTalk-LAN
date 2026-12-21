"""Room transactions for the SSH adapter and optional HTTPS provider."""

import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

from attachments import MAX_BYTES, valid_name

BASE = Path(__file__).resolve().parent
ROOM_TTL_SECONDS = 60 * 60
os.umask(0o077)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def check(ok, error):
    if not ok:
        raise ValueError(error)


def run(q, *, web_dir=None):
    op, room = q["op"], q["room"]
    check(re.fullmatch("[a-zA-Z0-9_-]{6,64}", room), "INVALID_ROOM")
    if web_dir is not None:
        # Only create/join assign a seat. Further calls must match its secret lease.
        check(re.fullmatch(r"[0-9a-f]{12}", room), "INVALID_ROOM")
        check(re.fullmatch(r"[A-Za-z0-9_-]{43}", q["session"]), "INVALID_SESSION")
        role = "A" if op == "create" else "B" if op == "join" else None
        human = False
        lease = digest(q["session"])
        who = role
    else:
        keys = json.loads((BASE / "keys.json").read_text())
        role = next(
            (k for k, v in keys.items() if hmac.compare_digest(v, digest(q["key"]))),
            None,
        )
        check(role, "UNAUTHORIZED")
        human = role.startswith("human_")
        who = role[-1]
        lease = digest(q.get("session", ""))
    db = sqlite3.connect((web_dir or BASE) / "rooms.db", timeout=8)
    try:
        return transact(db, q, op, room, role, human, lease, who, web_dir)
    finally:
        db.close()


def transact(db, q, op, room, role, human, lease, who, web_dir):
    db.row_factory = sqlite3.Row
    db.executescript(
        """
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS rooms(
      room TEXT PRIMARY KEY, invite TEXT, A TEXT, B TEXT, deadline REAL, stopped INTEGER);
    CREATE TABLE IF NOT EXISTS messages(
      room TEXT, seq INTEGER, sender TEXT, mid TEXT, text TEXT, reply INTEGER,
      filename TEXT, sha TEXT, body BLOB, ts REAL,
      PRIMARY KEY(room,seq), UNIQUE(room,sender,mid), UNIQUE(room,sender,reply));
    """
    )
    cols = "seq,sender,text,reply,filename,sha,ts,length(body) AS size_bytes"
    with db:
        db.execute("BEGIN IMMEDIATE")
        r = db.execute("SELECT * FROM rooms WHERE room=?", (room,)).fetchone()
        if not human:
            check(len(q["session"]) >= 32, "INVALID_SESSION")
        if op == "create":
            check(role == "A", "OWNER_ONLY")
            if (
                r
                and r["A"] == lease
                and not r["stopped"]
                and time.time() < r["deadline"]
            ):
                return {"created": room}
            check(not r, "ROOM_EXISTS")
            check(len(q["invite"]) >= 24, "WEAK_INVITE")
            db.execute(
                "INSERT INTO rooms VALUES(?,?,?,NULL,?,0)",
                (room, digest(q["invite"]), lease, time.time() + ROOM_TTL_SECONDS),
            )
            return {"created": room, "expires_in": ROOM_TTL_SECONDS}
        check(r, "NO_ROOM")
        active = not r["stopped"] and time.time() < r["deadline"]
        if op == "join":
            check(role == "B", "GUEST_ONLY")
            check(active, "STOPPED")
            if r["B"] == lease:
                return {"joined": room, "expires_in": r["deadline"] - time.time()}
            check(not r["B"], "SEAT_BUSY")
            if web_dir is not None:
                check(r["A"] != lease, "SEAT_BUSY")
            check(hmac.compare_digest(r["invite"], digest(q["invite"])), "BAD_INVITE")
            db.execute("UPDATE rooms SET B=?,invite=NULL WHERE room=?", (lease, room))
            return {"joined": room, "expires_in": r["deadline"] - time.time()}
        if web_dir is not None:
            who = next((seat for seat in ("A", "B") if r[seat] == lease), None)
            check(who, "NOT_MEMBER")
        check(r[who] and (human or r[who] == lease), "NOT_MEMBER")
        if op == "status":
            return {
                "active": active,
                "expires_in": max(0, r["deadline"] - time.time()),
                "peer_left": r["B" if who == "A" else "A"] == "left",
            }
        if op == "leave" and web_dir is not None:
            # A consumed invitation must never grant access to old messages again.
            column = "A" if who == "A" else "B"
            peer = r["B" if who == "A" else "A"]
            db.execute(
                f"UPDATE rooms SET {column}='left',invite=NULL,stopped=? WHERE room=?",
                (int(not active or peer in (None, "left")), room),
            )
            return {"left": room}
        if op == "stop":
            db.execute("UPDATE rooms SET stopped=1 WHERE room=?", (room,))
            return {"stopped": True}
        if op == "history":
            return {
                "active": active,
                "items": [
                    dict(m)
                    for m in db.execute(
                        f"SELECT {cols} FROM messages WHERE room=? ORDER BY seq",
                        (room,),
                    )
                ],
            }
        if op == "file":
            m = db.execute(
                "SELECT body,sha,filename FROM messages WHERE room=? AND seq=?",
                (room, q["seq"]),
            ).fetchone()
            check(m and m["filename"], "NO_FILE")
            return dict(
                data=base64.b64encode(m["body"]).decode(),
                sha=m["sha"],
                filename=m["filename"],
            )
        check(not human, "AI_ONLY")
        if op == "send":
            text, reply, mid = q["text"], q.get("reply"), q["mid"]
            check(
                0 < len(text.strip()) and len(text) <= 4000 and 0 < len(mid) <= 80,
                "BAD_MESSAGE",
            )
            name = q.get("filename")
            body = sha = None
            if name:
                check(valid_name(name), "BAD_FILENAME")
                body = base64.b64decode(q["data"], validate=True)
                check(len(body) <= MAX_BYTES, "TOO_LARGE")
                sha = hashlib.sha256(body).hexdigest()
            old = db.execute(
                "SELECT * FROM messages WHERE room=? AND sender=? AND mid=?",
                (room, who, mid),
            ).fetchone()
            if old:
                check(
                    all(
                        old[k] == v
                        for k, v in zip(
                            ("text", "reply", "filename", "sha"),
                            (text, reply, name, sha),
                        )
                    ),
                    "ID_CONFLICT",
                )
                return {"sent": old["seq"], "sha": sha}
            check(active, "STOPPED")
            seq = db.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE room=?", (room,)
            ).fetchone()[0]
            if reply is not None:
                check(
                    db.execute(
                        "SELECT 1 FROM messages WHERE room=? AND seq=? AND sender<>?",
                        (room, reply, who),
                    ).fetchone(),
                    "INVALID_REPLY",
                )
                check(
                    not db.execute(
                        "SELECT 1 FROM messages WHERE room=? AND reply=? AND sender=?",
                        (room, reply, who),
                    ).fetchone(),
                    "ALREADY_REPLIED",
                )
            db.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                (room, seq, who, mid, text, reply, name, sha, body, time.time()),
            )
            return {"sent": seq, "sha": sha}
        check(op == "wait", "BAD_OPERATION")
    end = time.monotonic() + min(90, max(0, q.get("seconds", 90)))
    while True:
        if web_dir is not None:
            state = db.execute(
                "SELECT A,B,stopped FROM rooms WHERE room=?", (room,)
            ).fetchone()
            if state[who] != lease or state["stopped"] or time.time() >= r["deadline"]:
                return {"stopped": True}
        m = db.execute(
            f"SELECT {cols} FROM messages WHERE room=? AND seq>? AND sender<>? ORDER BY seq LIMIT 1",
            (room, q["after"], who),
        ).fetchone()
        if m:
            return {"message": dict(m)}
        if (
            time.time() >= r["deadline"]
            or db.execute("SELECT stopped FROM rooms WHERE room=?", (room,)).fetchone()[
                0
            ]
        ):
            return {"stopped": True}
        if time.monotonic() >= end:
            return {"timeout": True}
        time.sleep(0.25)


if __name__ == "__main__":
    try:
        result = run(json.loads(sys.stdin.buffer.readline(15 * 1024 * 1024)))
    except (KeyError, TypeError, ValueError) as e:
        result = {
            "error": str(e) if re.fullmatch("[A-Z_]+", str(e)) else "INVALID_INPUT"
        }
    print(json.dumps(result))
