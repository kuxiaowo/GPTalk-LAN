import json
import secrets
import subprocess
import sys
import hashlib
from pathlib import Path
from bridge import rpc

from settings import BASE, ssh_command


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")


def init():
    path = BASE / "keys.json"
    if not path.exists():
        save(
            path,
            {k: secrets.token_urlsafe(32) for k in ("A", "B", "human_A", "human_B")},
        )
    keys = json.loads(path.read_text())
    hashed = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in keys.items()}
    subprocess.run(
        ssh_command("umask 077; set -C; cat > gptalk-v1/keys.json"),
        input=json.dumps(hashed).encode(),
        check=True,
    )


def prepare(files=None):
    room = secrets.token_hex(6)
    home = BASE / room
    home.mkdir()
    invite = secrets.token_urlsafe(24)
    keys = json.loads((BASE / "keys.json").read_text())
    for role in ("A", "B"):
        folder = home / role
        folder.mkdir()
        if files:
            path = Path(files[role]).resolve(strict=True)
        else:
            path = folder / (role + ".csv")
            path.write_text(
                "row,sample_code\n1," + secrets.token_hex(5) + "\n", encoding="utf8"
            )
        save(
            folder / "seat.json",
            dict(role=role, key=keys[role], room=room, invite=invite, staged=str(path)),
        )
    return room


def human(room, role="A"):
    return dict(
        room=room, key=json.loads((BASE / "keys.json").read_text())["human_" + role]
    )


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "init":
        init()
    elif cmd == "prepare":
        print(prepare(dict(zip("AB", args)) if args else None))
    elif cmd in ("history", "stop"):
        print(json.dumps(rpc(human(*args), cmd), ensure_ascii=False, indent=2))
