"""Atomic writes for UTF-8 vault files."""

import hashlib
import os
from itertools import count
from pathlib import Path
from uuid import uuid4


def atomic_write(path: str, content: str, *, replace: bool = True) -> None:
    target = Path(path)
    temp = target.with_name(f".study-desk-{uuid4().hex}.tmp")
    handle = temp.open("xb")
    try:
        with handle:
            handle.write(content.encode("utf-8"))
        if replace:
            os.replace(temp, target)
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def write_new_markdown(directory: str, stem: str, content: str) -> str:
    """Write a new note with the first available numbered filename."""
    for counter in count(1):
        name = f"{stem}.md" if counter == 1 else f"{stem} ({counter}).md"
        path = os.path.join(directory, name)
        try:
            atomic_write(path, content, replace=False)
            return path
        except FileExistsError:
            continue


def atomic_write_if_changed(path: str, content: str) -> bool:
    """Preserve the file and its mtime when the UTF-8 bytes would be identical."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        if target.read_bytes() == content.encode("utf-8"):
            return False
    except OSError:
        pass
    atomic_write(path, content)
    return True


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            blk = f.read(65536)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()
