"""HTTP v2. SQLite transactions serialize membership, sends and delivery receipts."""

import base64
import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from attachments import MAX_BYTES, valid_name
import server
from server import check, digest


def initialize(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS rooms(room TEXT PRIMARY KEY,owner INTEGER,deadline REAL,capacity INTEGER,seq INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS members(room TEXT REFERENCES rooms ON DELETE CASCADE,
          id INTEGER, binding TEXT, secret TEXT, name TEXT, state TEXT,
          PRIMARY KEY(room,id), UNIQUE(room,binding), UNIQUE(room,secret));
        CREATE TABLE IF NOT EXISTS tickets(room TEXT REFERENCES rooms ON DELETE CASCADE,
          token TEXT PRIMARY KEY,expires REAL);
        CREATE TABLE IF NOT EXISTS messages(room TEXT REFERENCES rooms ON DELETE CASCADE,
          seq INTEGER,sender INTEGER,mid TEXT,payload TEXT,ts REAL,
          PRIMARY KEY(room,seq), UNIQUE(room,sender,mid));
        CREATE TABLE IF NOT EXISTS inbox(room TEXT REFERENCES rooms ON DELETE CASCADE,
          member INTEGER,seq INTEGER, PRIMARY KEY(room,member,seq));
        CREATE TABLE IF NOT EXISTS files(room TEXT REFERENCES rooms ON DELETE CASCADE,
          file_id INTEGER PRIMARY KEY AUTOINCREMENT, uploader INTEGER, filename TEXT,
          sha TEXT,body BLOB);
        CREATE INDEX IF NOT EXISTS room_files ON files(room);
        """
        )
    sweep(path)


def sweep(path):
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM rooms WHERE deadline<=?", (time.time(),))
        db.execute("DELETE FROM tickets WHERE expires<=?", (time.time(),))


def number(n, cap=2**63 - 1, low=1):
    check(type(n) is int and low <= n <= cap, "INVALID_NUMBER")
    return n


def unpack(row):
    return dict(
        seq=row["seq"], sender=row["sender"], ts=row["ts"], **json.loads(row["payload"])
    )


def run(path, q):
    room = q["room"]
    check(re.fullmatch("[0-9a-f]{12}", room), "INVALID_ROOM")
    check(re.fullmatch("[A-Za-z0-9_-]{43}", q["session"]), "INVALID_SESSION")
    check(re.fullmatch("[0-9a-f]{64}", q["binding"]), "INVALID_BINDING")
    secret = digest(q["session"])
    end = (
        time.monotonic() + number(q.get("seconds", 60), 90, 0)
        if q["op"] == "wait"
        else 0
    )
    with closing(sqlite3.connect(path, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        while True:
            with db:
                db.execute(
                    "BEGIN"
                    if q["op"]
                    in (
                        "wait",
                        "unread",
                        "history",
                        "status",
                        "members",
                        "list_files",
                        "file",
                    )
                    else "BEGIN IMMEDIATE"
                )
                result = execute(db, q, room, secret)
            if not result.get("timeout") or time.monotonic() >= end:
                return result
            time.sleep(0.25)


def execute(db, q, room, secret):
    op = q["op"]
    now = time.time()

    def sql(stmt, *args):
        return db.execute(stmt, (room, *args))

    def one(stmt, *args):
        return sql(stmt, *args).fetchone()

    def ticket(token):
        ttl = number(q.get("invite_seconds", 600), 3600)
        check(re.fullmatch("[A-Za-z0-9_-]{32}", token), "BAD_INVITE")
        expires = min(deadline, now + ttl)
        sql("INSERT INTO tickets VALUES(?,?,?)", digest(token), expires)
        return dict(invite=token, invite_expires=expires)

    def add(uid):
        name = q.get("nickname") or f"Member {uid}"
        check(
            isinstance(name, str) and name.isprintable() and len(name) <= 48,
            "INVALID_NICKNAME",
        )
        sql(
            "INSERT INTO members VALUES(?,?,?,?,?,'active')",
            uid,
            q["binding"],
            secret,
            name,
        )

    if op == "create":
        deadline = now + min(
            server.ROOM_TTL_SECONDS, number(q.get("room_seconds", 3600), 3600)
        )
        capacity = number(q.get("capacity", 20), 20, 2)
        check(not one("SELECT 1 FROM rooms WHERE room=?"), "ROOM_EXISTS")
        sql(
            "INSERT INTO rooms(room,owner,deadline,capacity) VALUES(?,1,?,?)",
            deadline,
            capacity,
        )
        add(1)
        return dict(
            created=room,
            member_id=1,
            owner=1,
            expires_in=deadline - now,
            **ticket(q["invite"]),
        )
    r = one("SELECT * FROM rooms WHERE room=?")
    if not r or r["deadline"] <= now:
        return {"stopped": True} if op == "wait" else {"error": "NO_ROOM"}
    deadline = r["deadline"]
    m = one("SELECT * FROM members WHERE room=? AND binding=?", q["binding"])
    if m:
        check(
            secrets.compare_digest(m["secret"], secret) and m["state"] != "kicked",
            "NOT_MEMBER",
        )
    if op == "join":
        if not m or m["state"] != "active":
            check(
                one("SELECT count(*) FROM members WHERE room=? AND state='active'")[0]
                < r["capacity"],
                "ROOM_FULL",
            )
        if m:
            uid = m["id"]
            sql("UPDATE members SET state='active' WHERE room=? AND id=?", uid)
        else:
            code = q.get("invite", "")
            check(
                isinstance(code, str)
                and sql(
                    "DELETE FROM tickets WHERE room=? AND token=? AND expires>?",
                    digest(code),
                    now,
                ).rowcount
                == 1,
                "BAD_INVITE",
            )
            uid = one("SELECT max(id)+1 FROM members WHERE room=?")[0]
            add(uid)
        return dict(
            joined=room, member_id=uid, owner=r["owner"], expires_in=deadline - now
        )
    check(m and m["state"] == "active", "NOT_MEMBER")
    uid = m["id"]
    owner = uid == r["owner"]
    if op in ("invite", "extend", "kick", "transfer_owner", "stop", "dissolve"):
        check(owner, "OWNER_ONLY")
    if op == "extend":
        deadline += number(q.get("seconds", 3600), 3600)
        db.execute("UPDATE rooms SET deadline=? WHERE room=?", (deadline, room))
        return dict(expires_in=deadline - now)
    if op == "invite":
        count = number(q.get("count", 1), 19)
        codes = [ticket(secrets.token_urlsafe(24)) for _ in range(count)]
        return codes[0] if count == 1 else {"invitations": codes}
    if op in ("stop", "dissolve"):
        sql("DELETE FROM rooms WHERE room=?")
        return {"stopped": True}
    if op in ("leave", "kick", "transfer_owner"):
        who = uid if op == "leave" else number(q["member_id"])
        if op == "leave":
            check(not owner, "TRANSFER_FIRST")
        else:
            check(
                who != uid
                and one(
                    "SELECT 1 FROM members WHERE room=? AND id=? AND state='active'",
                    who,
                ),
                "INVALID_MEMBER",
            )
        if op == "transfer_owner":
            db.execute("UPDATE rooms SET owner=? WHERE room=?", (who, room))
            sql("DELETE FROM tickets WHERE room=?")
            return {"owner": who}
        db.execute(
            "UPDATE members SET state=? WHERE room=? AND id=?",
            ("left" if op == "leave" else "kicked", room, who),
        )
        sql("DELETE FROM inbox WHERE room=? AND member=?", who)
        return {"left": room} if op == "leave" else {"kicked": who}
    if op == "members":
        return dict(
            owner=r["owner"],
            members=[
                dict(x)
                for x in sql(
                    "SELECT id,name FROM members WHERE room=? AND state='active' ORDER BY id"
                )
            ],
        )
    if op in ("status", "room_info"):
        n = one("SELECT count(*) FROM members WHERE room=? AND state='active'")[0]
        return dict(
            active=True,
            member_id=uid,
            owner=r["owner"],
            member_count=n,
            capacity=r["capacity"],
            peer_left=n == 1,
            total=r["seq"],
            expires_in=deadline - now,
            unread_count=one(
                "SELECT count(*) FROM inbox WHERE room=? AND member=?", uid
            )[0],
        )
    if op == "ack":
        seq = number(q["seq"])
        check(seq <= r["seq"], "INVALID_SEQUENCE")
        sql("DELETE FROM inbox WHERE room=? AND member=? AND seq<=?", uid, seq)
        return {"ack": seq}
    if op in ("wait", "unread"):
        limit = 1 if op == "wait" else number(q.get("limit", 20), 100)
        rows = [
            unpack(x)
            for x in sql(
                "SELECT m.* FROM inbox i JOIN messages m USING(room,seq) WHERE i.room=? AND i.member=? ORDER BY i.seq LIMIT ?",
                uid,
                limit + 1,
            )
        ]
        if op == "wait":
            return {"message": rows[0]} if rows else {"timeout": True}
        return dict(messages=rows[:limit], has_more=len(rows) > limit)
    if op == "history":
        start = number(q.get("start", 1))
        end = number(q.get("end", 2**63 - 1), low=start)
        where = " FROM messages WHERE room=? AND seq BETWEEN ? AND ?"
        args = [start, end]
        if "sender" in q:
            where += " AND sender=?"
            args.append(number(q["sender"]))
        matched = one("SELECT count(*)" + where, *args)[0]
        limit = number(q.get("limit", 40), 500)
        rows = (
            []
            if q.get("count_only")
            else [
                unpack(x)
                for x in sql(
                    "SELECT *" + where + " ORDER BY seq DESC LIMIT ?", *args, limit
                )
            ]
        )
        return dict(active=True, items=rows[::-1], total=r["seq"], matched=matched)

    def upload():
        name = q["filename"]
        check(valid_name(name), "INVALID_FILE")
        data = base64.b64decode(q["data"], validate=True)
        check(len(data) <= MAX_BYTES, "TOO_LARGE")
        check(
            one("SELECT coalesce(sum(length(body)),0) FROM files WHERE room=?")[0]
            + len(data)
            <= 1024**3,
            "POOL_FULL",
        )
        return sql(
            "INSERT INTO files(room,uploader,filename,sha,body) VALUES(?,?,?,?,?)",
            uid,
            name,
            hashlib.sha256(data).hexdigest(),
            data,
        ).lastrowid

    if op == "upload_file":
        return {"file_id": upload()}
    if op == "list_files":
        return {
            "files": [
                dict(x)
                for x in sql(
                    "SELECT file_id,uploader,filename,sha,length(body) AS size_bytes FROM files WHERE room=? AND file_id>? ORDER BY file_id LIMIT 100",
                    number(q.get("after", 0), low=0),
                )
            ]
        }
    if op in ("file", "delete_file"):
        if op == "file" and "file_id" not in q:
            row = one(
                "SELECT payload FROM messages WHERE room=? AND seq=?", number(q["seq"])
            )
            ids = json.loads(row[0])["files"] if row else []
            check(ids, "NO_FILE")
            fid = ids[0]
        else:
            fid = number(q["file_id"])
        file = one("SELECT * FROM files WHERE room=? AND file_id=?", fid)
        check(file, "NO_FILE")
        if op == "delete_file":
            check(owner or file["uploader"] == uid, "NOT_UPLOADER")
            sql("DELETE FROM files WHERE room=? AND file_id=?", fid)
            return {"deleted": fid}
        return dict(
            file_id=file["file_id"],
            filename=file["filename"],
            sha=file["sha"],
            data=base64.b64encode(file["body"]).decode(),
        )
    check(op == "send", "BAD_OPERATION")
    mid, text = q["mid"], q["text"]
    check(
        isinstance(mid, str)
        and 0 < len(mid) <= 128
        and isinstance(text, str)
        and len(text.encode()) <= 4096,
        "INVALID_MESSAGE",
    )
    recipients = q.get("to")
    files = q.get("files", [])
    check(isinstance(files, list) and len(files) <= 16, "INVALID_FILES")
    files = [number(i) for i in files]
    if recipients is not None:
        check(
            isinstance(recipients, list) and 0 < len(recipients) <= 20,
            "INVALID_RECIPIENTS",
        )
        recipients = sorted(set(number(i) for i in recipients))
    reply = q.get("reply")
    if reply is not None:
        number(reply, r["seq"])
    payload = dict(text=text, to=recipients, reply=reply, files=files)
    prev = one(
        "SELECT seq,payload FROM messages WHERE room=? AND sender=? AND mid=?", uid, mid
    )
    if prev:
        old = json.loads(prev["payload"])
        if "filename" in q:
            check(
                old.get("filename") == q["filename"]
                and old.get("sha")
                == hashlib.sha256(
                    base64.b64decode(q["data"], validate=True)
                ).hexdigest(),
                "MID_CONFLICT",
            )
            payload.update(
                filename=q["filename"], sha=old["sha"], files=files + [old["files"][-1]]
            )
        check(old == payload, "MID_CONFLICT")
        return {"sent": prev["seq"]}
    peers = {
        x[0]
        for x in sql(
            "SELECT id FROM members WHERE room=? AND state='active' AND id<>?", uid
        )
    }
    check(recipients is None or set(recipients) <= peers, "INVALID_RECIPIENTS")
    for fid in files:
        check(one("SELECT 1 FROM files WHERE room=? AND file_id=?", fid), "NO_FILE")
    if "filename" in q:
        fid = upload()
        files.append(fid)
        payload.update(
            filename=q["filename"],
            sha=one("SELECT sha FROM files WHERE room=? AND file_id=?", fid)[0],
        )
    seq = r["seq"] + 1
    sql("UPDATE rooms SET seq=seq+1 WHERE room=?")
    sql(
        "INSERT INTO messages VALUES(?,?,?,?,?,?)",
        seq,
        uid,
        mid,
        json.dumps(payload),
        now,
    )
    db.executemany(
        "INSERT INTO inbox VALUES(?,?,?)",
        [(room, i, seq) for i in (recipients or peers)],
    )
    return {"sent": seq}
