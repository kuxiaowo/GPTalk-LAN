"""Shared relay policy. File contents are opaque bytes, never model input."""

import base64
import hashlib
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = {
    "csv",
    "txt",
    "md",
    "pdf",
    "docx",
    "xlsx",
    "pptx",
    "png",
    "jpg",
    "jpeg",
    "webp",
}


def valid_name(name):
    return (
        isinstance(name, str)
        and len(name.encode("utf8")) <= 220
        and bool(re.fullmatch(r"[\w -][\w .()-]{0,94}\.[a-zA-Z]+", name))
        and name.rsplit(".", 1)[-1].lower() in EXTENSIONS
    )


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def save_download(base, room, seq, packet, *, group=False):
    name = packet["filename"]
    if not valid_name(name) or not re.fullmatch("[a-zA-Z0-9_-]{6,64}", room):
        return {"error": "INVALID_FILE"}
    if type(seq) is not int or seq < 1:
        return {"error": "INVALID_SEQUENCE"}
    file_id = packet.get("file_id") if group else None
    if file_id is not None and (type(file_id) is not int or file_id < 1):
        return {"error": "INVALID_FILE_ID"}
    try:
        data = base64.b64decode(packet["data"], validate=True)
    except (TypeError, ValueError):
        return {"error": "INVALID_FILE"}
    if len(data) > MAX_BYTES:
        return {"error": "TOO_LARGE"}
    sha = hashlib.sha256(data).hexdigest()
    if sha != packet["sha"]:
        return {"error": "HASH_MISMATCH"}
    dest = base.resolve()
    for part in ("received", room):
        dest = dest / part
        if linked(dest):
            return {"error": "UNSAFE_DESTINATION"}
        dest.mkdir(mode=0o700, exist_ok=True)
    if group:
        prefix = f"file-{file_id}" if file_id is not None else f"message-{seq}"
    else:
        prefix = str(seq)
    path = dest / f"{prefix}-{name}"
    # Publish only a complete verified file. Do not replace existing local edits.
    with NamedTemporaryFile(dir=dest, delete=False) as temp:
        pending = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            if hashlib.sha256(pending.read_bytes()).hexdigest() != sha:
                return {"error": "HASH_MISMATCH"}
            try:
                os.link(pending, path)
            except FileExistsError:
                if (
                    linked(path)
                    or not path.is_file()
                    or path.stat().st_size != len(data)
                    or path.read_bytes() != data
                ):
                    return {"error": "DESTINATION_CONFLICT"}
        finally:
            temp.close()
            pending.unlink(missing_ok=True)
    result = dict(
        seq=seq,
        filename=name,
        path=str(path),
        size_bytes=len(data),
        sha256=sha,
        verified=True,
    )
    if file_id is not None:
        result["file_id"] = file_id
    return result
