from pathlib import Path
import re

BASE = Path(__file__).resolve().parent / ".local"


def ssh_command(command):
    host = (BASE / "host").read_text(encoding="utf-8-sig").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", host):
        raise ValueError("Expected a known SSH host alias in .local/host")
    return [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=7",
        "-o",
        "StrictHostKeyChecking=yes",
        host,
        command,
    ]
