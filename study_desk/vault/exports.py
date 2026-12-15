"""Write chat transcripts as Markdown notes."""

import datetime
import os
import re
from typing import Any, Dict, List


from .files import write_new_markdown
from .frontmatter import yaml_str


def write_chat_markdown(
    sess: Dict[str, Any],
    msgs: List[Dict[str, Any]],
    vault_classes_dir: str,
    concepts_dir: str,
    title_override: str = "",
    source_doc_link: str = "",
    only_last_turn: bool = False,
) -> str:
    if only_last_turn and msgs:
        cut = 0
        for i in range(len(msgs) - 1, -1, -1):
            if msgs[i]["role"] == "user":
                cut = i
                break
        msgs = msgs[cut:]
    today_str = datetime.date.today().isoformat()
    raw_title = (title_override or sess["title"] or "AI Chat").strip()
    raw_title = re.sub(r"^\d{4}-\d{2}-\d{2}[-_ ]*", "", raw_title).strip() or "AI Chat"
    safe_title = re.sub(r'[\\/:*?"<>|]+', "-", raw_title)
    safe_title = re.sub(r"\s+", " ", safe_title).strip(" .")[:64] or "AI Chat"
    course = sess.get("course", "").strip()
    if course:
        out_dir = os.path.join(os.path.expanduser(vault_classes_dir), course, "AI")
    else:
        out_dir = os.path.join(os.path.expanduser(concepts_dir), "AI")
    os.makedirs(out_dir, exist_ok=True)
    lines = [
        "---",
        f"course: {course or 'Vault'}",
        f"date: {today_str}",
        f"title: {yaml_str(raw_title)}",
        "type: ai-chat-export",
        f"model: {sess.get('model') or ''}",
        "---",
        "",
        f"# {raw_title}",
        "",
    ]
    if source_doc_link:
        lines.extend(["## Linked Documents", "", f"- {source_doc_link}", ""])
    for m in msgs:
        role_lbl = "You" if m["role"] == "user" else f"Vault AI ({m.get('model') or 'ollama'})"
        lines.append(f"## {role_lbl}")
        lines.append("")
        lines.append(m["content"].strip())
        if m.get("sources"):
            lines.append("")
            lines.append("**Sources:**")
            for idx, s in enumerate(m["sources"], 1):
                lines.append(f"- `[{idx}]` {s.get('citation', '')}")
        if m.get("web"):
            lines.append("")
            lines.append("**Web Sources:**")
            for idx, w in enumerate(m["web"], 1):
                lines.append(f"- `[W{idx}]` {w.get('title', '')} — {w.get('url', '')}")
        lines.append("")

    content = "\n".join(lines).rstrip() + "\n"
    return write_new_markdown(out_dir, safe_title, content)
