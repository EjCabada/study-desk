"""Parse the Markdown metadata used by the vault and write YAML scalars."""

import re
from typing import Dict, Tuple


def _parse_frontmatter(text: str, *, lists: bool, skip_comments: bool) -> Tuple[Dict[str, str], str, int]:
    """Return (meta_dict, body_text, body_start_line_1based)."""
    if not text.startswith("---\n"):
        return {}, text, 1
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text, 1
    fm_block = text[4:end]
    body_raw = text[end + 5:]
    meta: Dict[str, str] = {}
    current_list_key = ""
    for line in fm_block.splitlines():
        stripped = line.strip()
        if not stripped or (skip_comments and stripped.startswith("#")):
            continue
        if lists and stripped.startswith("- ") and current_list_key:
            item = stripped[2:].strip().strip("\"'")
            if item:
                prev = meta.get(current_list_key, "")
                meta[current_list_key] = f"{prev}, {item}" if prev else item
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            elif lists and v.startswith("[") and v.endswith("]"):
                v = ", ".join(x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip())
            meta[k] = v
            current_list_key = k if not v else ""
    prefix_lines = text[: end + 5].count("\n")
    return meta, body_raw, prefix_lines + 1


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], str, int]:
    """Return metadata, the verbatim body, and its original one-based line."""
    return _parse_frontmatter(text, lists=True, skip_comments=True)


def parse_frontmatter_and_body(
    text: str, *, skip_comments: bool = True,
) -> Tuple[Dict[str, str], str]:
    meta, body, _line = _parse_frontmatter(text, lists=False, skip_comments=skip_comments)
    return meta, body.lstrip("\n")


def yaml_str(value: str) -> str:
    """Quote a scalar so YAML frontmatter cannot be corrupted by `:`/`#`/quotes."""
    raw = str(value or "").strip()
    if not raw:
        return '""'
    needs_quote = (
        any(ch in raw for ch in (":", "#", "{", "}", "[", "]", ",", "&", "*", "?", "|", ">", "%", "@", "`"))
        or raw[0] in "-'\""
        or raw != raw.strip()
        or "\n" in raw
    )
    if not needs_quote:
        return raw
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def yaml_scalar(value: str) -> str:
    if value == "":
        return '""'
    if re.search(r'[:#\n\r"\'\[\]{}&*!|>`%@]|^\s|\s$', value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value
