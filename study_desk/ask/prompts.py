"""Prompt and context formatting for grounded answers."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from study_desk.ask.files import Chunk, FocusedFile


GROUNDED_RULES = (
    "STRICT GROUNDING RULES:\n"
    "- Rely EXCLUSIVELY on the provided document/excerpts (plus Web Context only when supplied).\n"
    "- NEVER extrapolate or substitute outside media franchises, books, TV shows, or historical facts "
    "when encountering a likely speech-to-text (ASR) proper-noun typo (for example, never inject Game of Thrones "
    "or unrelated lore if 'Daenerys' appears inside a discussion of The Dresden Files).\n"
    "- NEVER mix course grading, exam weight, or syllabus policies into lecture or note summaries unless "
    "the user explicitly asks about the syllabus or grading.\n"
    "- If the provided text does not contain enough information, state clearly what is missing instead of guessing."
)


SUMMARY_INTENT_RE = re.compile(
    r"\b(summarize|summarise|summary|main\s+points|overview|key\s+takeaways|takeaways|"
    r"outline|tl;?dr|recap|break\s+down|key\s+points)\b",
    re.IGNORECASE,
)


def is_summary_intent(query: str) -> bool:
    return bool(SUMMARY_INTENT_RE.search(query or ""))


def format_context_block(hits: Sequence[Tuple[float, Chunk]]) -> str:
    blocks: List[str] = []
    for idx, (_score, ch) in enumerate(hits, 1):
        loc = f"L{ch.start_line}-L{ch.end_line}" if ch.end_line >= ch.start_line else f"L{ch.start_line}"
        hdr = f"[File: {ch.rel_path} | Course: {ch.course} | Lines: {loc}]"
        blocks.append(f"[{idx}] {hdr}\n{ch.text}")
    return "\n\n---\n\n".join(blocks)


def format_web_block(web_results: Sequence[Dict[str, str]]) -> str:
    blocks: List[str] = []
    for idx, item in enumerate(web_results, 1):
        url_line = f"\nURL: {item['url']}" if item.get("url") else ""
        blocks.append(f"[W{idx}] ({item.get('source', 'Web')}) {item.get('title', '')}{url_line}\n{item.get('snippet', '')}")
    return "\n\n---\n\n".join(blocks)


def format_course_progress_block(course_name: str, prog: Dict[str, Any]) -> str:
    comp = prog.get("completed_tasks") or []
    up = prog.get("upcoming_tasks") or []
    if not comp and not up:
        return ""
    lines = [f"[Course Progress from todos.db — {course_name}]"]
    lines.append(f"Completed ({len(comp)}):")
    for t in comp[:15]:
        lines.append(f"  - [x] {t['title']}" + (f" (due {t['due']})" if t["due"] else ""))
    lines.append(f"Open / Upcoming ({len(up)}):")
    for t in up[:15]:
        lines.append(f"  - [ ] {t['title']}" + (f" (due {t['due']})" if t["due"] else ""))
    return "\n".join(lines)


def build_rag_messages(
    question: str,
    hits: Sequence[Tuple[float, Chunk]],
    history: Sequence[Dict[str, str]],
    course_scope: Optional[str],
    focused_file: Optional[FocusedFile] = None,
    web_results: Optional[Sequence[Dict[str, str]]] = None,
    progress_block: str = "",
) -> List[Dict[str, str]]:
    scope_lbl = f"course {course_scope}" if course_scope else "the user's Obsidian vault"
    has_web = bool(web_results)
    if focused_file is not None:
        cite_rule = (
            "Answer thoroughly using the provided full document"
            + (" and the supplemental web lookup results (cite external web facts as [W1], [W2])." if has_web else ".")
        )
    else:
        cite_rule = (
            "Answer using ONLY the provided vault excerpts"
            + (" and the supplemental web lookup results. Cite vault excerpts as [1], [2] and web results as [W1], [W2]." if has_web else ". Cite exact excerpt numbers like [1] or [2] inline when making factual claims.")
        )

    sys_prompt = (
        f"You are a concise, accurate study assistant for {scope_lbl}.\n"
        f"{cite_rule}\n"
        f"{GROUNDED_RULES}"
    )
    msgs: List[Dict[str, str]] = [{"role": "system", "content": sys_prompt}]
    for h in history[-8:]:
        msgs.append(h)

    parts: List[str] = []
    if focused_file is not None:
        parts.append(
            f"[File: {focused_file.rel_path} | Course: {course_scope or 'Vault'} | Words: {focused_file.word_count:,}]\n"
            f"{focused_file.text}"
        )
    else:
        ctx = format_context_block(hits) if hits else "(No relevant excerpts found in the vault.)"
        parts.append(f"Vault Excerpts:\n{ctx}")

    if progress_block:
        parts.append(progress_block)

    if web_results:
        parts.append(f"Web Context:\n{format_web_block(web_results)}")

    parts.append(f"Question: {question}")
    msgs.append({"role": "user", "content": "\n\n".join(parts)})
    return msgs


def build_map_messages(file_hdr: str, idx: int, total: int, sec: str, *,
                       compact: bool = False) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "You are extracting factual study notes from ONE chronological section.\n"
                f"{GROUNDED_RULES}\n"
                "Extract 4 to 7 concise, dense bullets covering ALL distinct ideas, names, critiques, and examples."
            ) if compact else (
                "You are extracting factual study notes from ONE chronological section of a lecture/note.\n"
                f"{GROUNDED_RULES}\n"
                "Extract 4 to 7 concise, information-dense bullet points covering ALL distinct ideas, named figures, "
                "categories/lists, critiques, and concrete examples in this section. Preserve exact names and terms "
                "written in the text even if any look misspelled."
            ),
        },
        {
            "role": "user",
            "content": f"{file_hdr} (Section {idx}/{total})\n\n{sec}",
        },
    ]



def build_reduce_messages(
    file_hdr: str,
    focused: FocusedFile,
    combined_notes: str,
    question: str,
    web_results: Optional[Sequence[Dict[str, str]]],
    *,
    compact: bool = False,
) -> List[Dict[str, str]]:
    reduce_parts = [f"{file_hdr} (Words: {focused.word_count:,})\n\nChronological Section Extracts:\n{combined_notes}"]
    if web_results:
        reduce_parts.append(f"Web Context:\n{format_web_block(web_results)}")
    reduce_parts.append(f"User Request: {question}")

    return [
        {
            "role": "system",
            "content": (
                f"Synthesize a well-structured answer from chronological section extracts of {focused.rel_path}.\n"
                f"{GROUNDED_RULES}\n"
                "Represent EVERY section equally from start to finish."
            ) if compact else (
                f"You are synthesizing a comprehensive, well-structured answer from chronological section extracts of {focused.rel_path}.\n"
                f"{GROUNDED_RULES}\n"
                "Represent EVERY section equally from start to finish without skipping middle or ending topics. "
                "Organize clearly with headings/bullets, preserve the document's actual examples and categories, and do NOT invent "
                "outside franchises or course grading policies unless explicitly present."
            ),
        },
        {
            "role": "user",
            "content": "\n\n".join(reduce_parts),
        },
    ]
