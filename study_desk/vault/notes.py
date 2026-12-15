"""Markdown sections, note filenames, and Obsidian links."""

import os
import re
from typing import List, Tuple

from .files import atomic_write


NOTES_MARKER_RE = re.compile(r"(?m)^## My Notes\s*$")
LINKED_NOTES_MARKER_RE = re.compile(r"(?m)^## Linked Notes\s*$")


_INVALID_STEM = re.compile(r'[:*?"<>|\\]+')


def clean_note_stem(title: str, limit: int = 80) -> str:
    """Clean a note title for use as a filename stem."""
    stem = _INVALID_STEM.sub("-", str(title or "")).strip(" .")
    if stem.lower().endswith(".md"):
        stem = stem[:-3].strip(" .")
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:limit] or "Untitled"


def split_subfolder_title(raw: str) -> Tuple[List[str], str]:
    """Split `Unit 2/Thoughts` into (["Unit 2"], "Thoughts") safely."""
    parts = [p.strip() for p in str(raw or "").replace("\\", "/").split("/")
             if p.strip() and p.strip() not in (".", "..")]
    if not parts:
        return [], ""
    return [clean_note_stem(p) for p in parts[:-1]], parts[-1].strip()


def _insert_under_section(text, heading, block, *, next_heading=r"(?m)^#{1,6}\s", spacing="\n\n"):
    heading_re = re.compile(rf"(?m)^{re.escape(heading)}[ \t]*$")
    m = heading_re.search(text)
    if m:
        after = m.end()
        next_h = re.search(next_heading, text[after:])
        sec_end = after + next_h.start() if next_h else len(text)
        before = text[:sec_end].rstrip()
        tail = text[sec_end:].lstrip("\n")
        updated = f"{before}{spacing}{block}\n"
        if tail:
            updated += f"\n{tail}"
    else:
        base = text.rstrip()
        updated = (base + "\n\n" if base else "") + f"{heading}\n\n{block}\n"

    return updated


def append_under_section(
    path: str,
    heading: str,
    block: str,
    unique_key: str = "",
) -> bool:
    """Insert `block` at the end of `heading`'s section (creating it if absent).

    Unlike a naive append, this keeps the block inside the section body instead
    of tacking it onto the end of the file. Idempotent when `unique_key` is given.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False

    entry = block.strip()
    if not entry:
        return False
    if unique_key and unique_key in text:
        return False

    updated = _insert_under_section(text, heading, entry)
    try:
        atomic_write(path, updated)
        return True
    except OSError:
        return False


def append_wikilink_under_section(path: str, heading: str, link_target: str) -> bool:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    if f"[[{link_target}]]" in text or f"[[{link_target}|" in text:
        return False
    updated = _insert_under_section(
        text, heading, f"- [[{link_target}]]", next_heading=r"(?m)^## ", spacing="\n",
    )
    atomic_write(path, updated)
    return True


def retarget_wikilinks(text, old_stem, new_stem):
    return re.sub(
        r"\[\[([^\]|]*/)?" + re.escape(old_stem) + r"(\]\]|\|)",
        lambda match: f"[[{match.group(1) or ''}{new_stem}{match.group(2)}",
        text,
    )


def wiki_link_for(filepath: str, relative_to: str, vault_root: str) -> str:
    """Build an Obsidian wikilink relative to the course or vault root."""
    try:
        rel = os.path.relpath(os.path.abspath(filepath), os.path.abspath(relative_to))
        if rel.startswith(".."):
            rel = os.path.relpath(os.path.abspath(filepath), os.path.abspath(vault_root))
    except ValueError:
        rel = os.path.basename(filepath)
    rel_no_ext = os.path.splitext(rel)[0].replace("\\", "/")
    return f"[[{rel_no_ext}]]"


def preserve_notes_section(existing_path: str) -> str:
    """Preserve user-added `## My Notes` and `## Linked Notes` sections across re-syncs."""
    if os.path.isfile(existing_path):
        try:
            with open(existing_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            m_notes = NOTES_MARKER_RE.search(text)
            m_linked = LINKED_NOTES_MARKER_RE.search(text)
            if m_notes:
                preserved = text[m_notes.start():].rstrip() + "\n"
                if m_linked and m_linked.start() < m_notes.start():
                    tail = text[m_linked.start():m_notes.start()]
                    next_h = re.search(r"(?m)^## ", tail[len("## Linked Notes"):])
                    linked_blk = tail[: len("## Linked Notes") + next_h.start()] if next_h else tail
                    preserved = preserved.rstrip() + "\n\n" + linked_blk.strip() + "\n"
                # Keep the empty section identical to a newly generated one.
                return "## My Notes\n\n" if preserved == "## My Notes\n" else preserved
            if m_linked:
                tail = text[m_linked.start():]
                next_h = re.search(r"(?m)^## ", tail[len("## Linked Notes"):])
                linked_blk = tail[: len("## Linked Notes") + next_h.start()] if next_h else tail
                return "## My Notes\n\n" + linked_blk.strip() + "\n"
        except OSError:
            pass
    return "## My Notes\n\n"


def strip_assignment_links_from_markdown(text: str) -> str:
    """Strip dangling `[[Assignments/...]]` links from archived notes."""
    cleaned = re.sub(
        r"(?m)^[ \t]*[-*][ \t]*\[\[Assignments/[^\]]+\]\][ \t]*(?:\r?\n)?",
        "",
        text,
    )
    cleaned = re.sub(r"\[\[Assignments/[^\]|]+\|([^\]]+)\]\]", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]*\[\[Assignments/[^\]]+\]\]", "", cleaned)
    cleaned = re.sub(r"(?m)^## Linked Assignments[ \t]*\n+(?=(?:## |\Z))", "", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).rstrip()
    return (cleaned + "\n") if cleaned else ""
