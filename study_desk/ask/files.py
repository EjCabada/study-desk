"""Vault file parsing, line offsets, and focused-file lookup."""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING

from study_desk.vault import layout
from study_desk.vault.frontmatter import parse_frontmatter

if TYPE_CHECKING:
    from study_desk.ask.index import VaultIndex


MAX_FOCUS_WORDS = 12000
CHUNK_TARGET_WORDS = 350
CHUNK_OVERLAP_WORDS = 60
STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "doing", "done", "for", "from", "had",
    "has", "have", "having", "he", "her", "here", "hers", "him", "his", "how",
    "if", "in", "into", "is", "it", "its", "just", "me", "more", "most", "my",
    "no", "nor", "not", "now", "of", "on", "only", "or", "other", "our", "out",
    "over", "own", "same", "she", "should", "so", "some", "such", "than", "that",
    "the", "their", "theirs", "them", "then", "there", "these", "they", "this",
    "those", "through", "to", "too", "under", "up", "very", "was", "we", "were",
    "what", "when", "where", "which", "while", "who", "whom", "why", "will",
    "with", "would", "you", "your", "yours",
})


TOKEN_RE = re.compile(r"[a-z0-9]+")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
SEPARATOR_RE = re.compile(r"^={5,}\s*$")
TRANSCRIPT_HEADER_RE = re.compile(r"^#\s*(Transcript|Source|Course|Date)\s*:\s*(.*)$", re.IGNORECASE)


def tokenize(text: str, drop_stopwords: bool = True) -> List[str]:
    raw = TOKEN_RE.findall((text or "").lower())
    filtered = [t for t in raw if len(t) >= 2 and (not drop_stopwords or t not in STOPWORDS)]
    if filtered:
        return filtered
    return [t for t in raw if len(t) >= 2]


def normalize_match_text(s: str) -> str:
    cleaned = re.sub(r"[-_/.]+", " ", (s or "").lower())
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _split_long_block(
    lines: List[str],
    base_line: int,
    target_words: int = CHUNK_TARGET_WORDS,
    overlap_words: int = CHUNK_OVERLAP_WORDS,
) -> List[Tuple[str, int, int]]:
    """Split lines along paragraph/sentence boundaries (~350 words, ~60-word overlap) preserving line numbers."""
    indexed = [(base_line + i, ln) for i, ln in enumerate(lines)]
    while indexed and not indexed[0][1].strip():
        indexed.pop(0)
    while indexed and not indexed[-1][1].strip():
        indexed.pop()
    if not indexed:
        return []

    joined = "\n".join(ln for _, ln in indexed).strip()
    if len(joined.split()) <= target_words:
        return [(joined, indexed[0][0], indexed[-1][0])]

    # Group into paragraphs first
    paragraphs: List[List[Tuple[int, str]]] = []
    cur_para: List[Tuple[int, str]] = []
    for item in indexed:
        if not item[1].strip():
            if cur_para:
                paragraphs.append(cur_para)
                cur_para = []
        else:
            cur_para.append(item)
    if cur_para:
        paragraphs.append(cur_para)

    # Expand paragraphs/long lines into sentence-level units with line numbers
    units: List[Tuple[int, str, int]] = []  # (lineno, text, word_count)
    for para in paragraphs:
        p_text = "\n".join(ln for _, ln in para)
        if len(p_text.split()) <= target_words // 2:
            for lno, ln in para:
                wc = len(ln.split())
                if wc > 0:
                    units.append((lno, ln, wc))
            continue
        for lno, ln in para:
            wc = len(ln.split())
            if wc <= 40:
                if wc > 0:
                    units.append((lno, ln, wc))
            else:
                sentences = re.split(r"(?<=[.!?])\s+", ln.strip())
                for sent in sentences:
                    s_clean = sent.strip()
                    swc = len(s_clean.split())
                    if swc > 0:
                        units.append((lno, s_clean, swc))

    if not units:
        return [(joined, indexed[0][0], indexed[-1][0])]

    segments: List[Tuple[str, int, int]] = []
    n = len(units)
    start_idx = 0
    while start_idx < n:
        cur_words = 0
        end_idx = start_idx
        while end_idx < n:
            uw = units[end_idx][2]
            if end_idx > start_idx and cur_words + uw > target_words:
                break
            cur_words += uw
            end_idx += 1

        seg_slice = units[start_idx:end_idx]
        # Re-combine consecutive units on the same line or different lines cleanly
        lines_buf: List[str] = []
        prev_lno: Optional[int] = None
        for lno, txt, _wc in seg_slice:
            if prev_lno is not None and lno == prev_lno and lines_buf:
                lines_buf[-1] = f"{lines_buf[-1]} {txt}"
            else:
                lines_buf.append(txt)
            prev_lno = lno
        seg_text = "\n".join(lines_buf).strip()
        if seg_text:
            segments.append((seg_text, seg_slice[0][0], seg_slice[-1][0]))

        if end_idx >= n:
            break

        back_words = 0
        next_start = end_idx
        while next_start > start_idx + 1 and back_words < overlap_words:
            next_start -= 1
            back_words += units[next_start][2]
        start_idx = max(start_idx + 1, next_start)

    return segments


@dataclass
class Chunk:
    chunk_id: int
    course: str
    category: str  # note, transcript, syllabus, assignment, doc, index, concept
    file_path: str
    rel_path: str
    title: str
    heading: str
    start_line: int
    end_line: int
    mtime: float
    text: str
    meta_text: str
    tokens: List[str] = field(default_factory=list)
    tf: Counter = field(default_factory=Counter)
    meta_tokens: set = field(default_factory=set)

    @property
    def citation(self) -> str:
        loc = f"L{self.start_line}-L{self.end_line}" if self.end_line >= self.start_line else f"L{self.start_line}"
        return f"{self.rel_path} § {self.heading} ({loc})"


@dataclass
class FileRecord:
    course: str
    category: str
    file_path: str
    rel_path: str
    title: str
    mtime: float
    chunk_count: int
    preview: str


@dataclass
class FocusedFile:
    file_path: str
    rel_path: str
    title: str
    category: str
    text: str
    word_count: int
    line_count: int
    truncated: bool
    chunks: List[Chunk]


def _transcript_header(lines: List[str]) -> Tuple[Dict[str, str], int]:
    meta: Dict[str, str] = {}
    body_start_idx = 0

    for i, ln in enumerate(lines[:12]):
        s = ln.strip()
        if SEPARATOR_RE.match(s):
            body_start_idx = i + 1
            break
        m = TRANSCRIPT_HEADER_RE.match(s)
        if m:
            meta[m.group(1).lower()] = m.group(2).strip()
            body_start_idx = i + 1
        elif s:
            break
    return meta, body_start_idx


def parse_txt_transcript(
    raw: str,
    course: str,
    category: str,
    fpath: str,
    rel_path: str,
    mtime: float,
    chunk_id_offset: int,
) -> Tuple[List[Chunk], str, str]:
    lines = raw.splitlines()
    meta, body_start_idx = _transcript_header(lines)
    title = meta.get("transcript") or os.path.splitext(os.path.basename(fpath))[0]
    body_lines = lines[body_start_idx:]
    segments = _split_long_block(
        body_lines,
        body_start_idx + 1,
        target_words=CHUNK_TARGET_WORDS,
        overlap_words=CHUNK_OVERLAP_WORDS,
    )
    if not segments:
        return [], title, ""

    meta_str = " ".join(
        p for p in (
            course,
            title,
            meta.get("course", ""),
            meta.get("date", ""),
            os.path.basename(fpath),
            "transcript lecture",
        ) if p
    )
    m_tokens = set(tokenize(meta_str))

    out: List[Chunk] = []
    for idx, (seg_text, sl, el) in enumerate(segments, 1):
        heading = f"Transcript Part {idx}"
        toks = tokenize(seg_text)
        if not toks:
            continue
        out.append(
            Chunk(
                chunk_id=chunk_id_offset + len(out),
                course=course,
                category=category,
                file_path=fpath,
                rel_path=rel_path,
                title=title,
                heading=heading,
                start_line=sl,
                end_line=el,
                mtime=mtime,
                text=seg_text,
                meta_text=meta_str,
                tokens=toks,
                tf=Counter(toks),
                meta_tokens=m_tokens,
            )
        )
    preview = re.sub(r"\s+", " ", segments[0][0])[:160]
    return out, title, preview


def parse_markdown(
    raw: str,
    course: str,
    category: str,
    fpath: str,
    rel_path: str,
    mtime: float,
    chunk_id_offset: int,
) -> Tuple[List[Chunk], str, str]:
    meta, body, body_start_line = parse_frontmatter(raw)
    title = meta.get("title", "").strip()
    lines = body.splitlines()
    if not title:
        for ln in lines:
            s = ln.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
    if not title:
        title = os.path.splitext(os.path.basename(fpath))[0].replace("-", " ")

    # Split into heading sections
    sections: List[Tuple[str, int, List[str]]] = []
    stack: List[Tuple[int, str]] = []
    cur_heading = title
    cur_start = body_start_line
    cur_lines: List[str] = []
    in_code = False

    for offset, ln in enumerate(lines):
        lineno = body_start_line + offset
        stripped = ln.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            cur_lines.append(ln)
            continue
        if not in_code:
            m_h = HEADING_RE.match(ln)
            if m_h:
                if any(x.strip() for x in cur_lines):
                    sections.append((cur_heading, cur_start, cur_lines))
                lvl = len(m_h.group(1))
                h_txt = m_h.group(2).strip()
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                stack.append((lvl, h_txt))
                cur_heading = " > ".join(h for _, h in stack)
                cur_start = lineno
                cur_lines = [ln]
                continue
        cur_lines.append(ln)

    if any(x.strip() for x in cur_lines):
        sections.append((cur_heading, cur_start, cur_lines))

    meta_base = " ".join(
        p for p in (
            course,
            title,
            meta.get("course", ""),
            meta.get("tags", ""),
            meta.get("aliases", ""),
            meta.get("type", ""),
            meta.get("kind", ""),
            meta.get("date", ""),
            os.path.basename(fpath),
        ) if p
    )

    out: List[Chunk] = []
    first_preview = ""
    for sec_heading, sec_start, sec_lines in sections:
        segments = _split_long_block(
            sec_lines,
            sec_start,
            target_words=CHUNK_TARGET_WORDS,
            overlap_words=CHUNK_OVERLAP_WORDS,
        )
        for seg_idx, (seg_text, sl, el) in enumerate(segments, 1):
            if not first_preview:
                first_preview = re.sub(r"\s+", " ", seg_text)[:160]
            disp_heading = (
                f"{sec_heading} (part {seg_idx})" if len(segments) > 1 else sec_heading
            )
            toks = tokenize(seg_text)
            if not toks:
                continue
            full_meta = f"{meta_base} {sec_heading}"
            out.append(
                Chunk(
                    chunk_id=chunk_id_offset + len(out),
                    course=course,
                    category=category,
                    file_path=fpath,
                    rel_path=rel_path,
                    title=title,
                    heading=disp_heading,
                    start_line=sl,
                    end_line=el,
                    mtime=mtime,
                    text=seg_text,
                    meta_text=full_meta,
                    tokens=toks,
                    tf=Counter(toks),
                    meta_tokens=set(tokenize(full_meta)),
                )
            )

    return out, title, first_preview


def detect_referenced_files(query: str, index: VaultIndex) -> List[FileRecord]:
    """Match normalized query tokens/n-grams against indexed file stems & titles for auto-scoping."""
    q_norm = normalize_match_text(query)
    if not q_norm or not index.files:
        return []
    q_compact = q_norm.replace(" ", "")
    q_tokens = set(q_norm.split())
    wants_lecture_or_note = bool(q_tokens & {"lecture", "lec", "transcript", "note", "notes", "recording"})
    wants_index = "index" in q_tokens

    scored: List[Tuple[float, FileRecord]] = []
    for rec in index.files:
        if rec.category == "index" and not wants_index:
            continue
        stem = os.path.splitext(os.path.basename(rec.file_path))[0]
        stem_norm = normalize_match_text(stem)
        title_norm = normalize_match_text(rec.title)
        if not stem_norm and not title_norm:
            continue

        score = 0.0
        for cand_norm in {x for x in (stem_norm, title_norm) if x}:
            cand_compact = cand_norm.replace(" ", "")
            cand_tokens = [t for t in cand_norm.split() if len(t) >= 2 or t.isdigit()]
            if not cand_tokens:
                continue

            if len(cand_norm) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(cand_norm)}(?![a-z0-9])", q_norm):
                score = max(score, 12.0 + len(cand_tokens))
            elif len(cand_compact) >= 5 and cand_compact in q_compact:
                score = max(score, 11.0 + len(cand_tokens))
            elif all(t in q_tokens for t in cand_tokens):
                has_digit_tok = any(any(c.isdigit() for c in t) for t in cand_tokens)
                if len(cand_tokens) >= 2 or has_digit_tok or (len(cand_tokens[0]) >= 6 and cand_tokens[0] in q_tokens):
                    score = max(score, 10.0 + len(cand_tokens))

        if score >= 10.0:
            if wants_lecture_or_note and rec.category in ("transcript", "note"):
                score += 1.5
            if rec.category == "syllabus" and "syllabus" in q_tokens:
                score += 1.5
            scored.append((score, rec))

    scored.sort(key=lambda x: (-x[0], -x[1].mtime, x[1].rel_path))
    if not scored:
        return []

    top_score = scored[0][0]
    if len(scored) == 1 or (top_score - scored[1][0]) >= 2.0:
        return [scored[0][1]]
    return [rec for sc, rec in scored if (top_score - sc) < 2.0]


def resolve_file_arg(spec: str, index: VaultIndex) -> Optional[str]:
    """Resolve --file / /file argument by 1-based list index, path, or basename/substring."""
    raw = (spec or "").strip()
    if not raw:
        return None
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1]

    ordered_files = sorted(index.files, key=lambda f: (-f.mtime, f.rel_path))
    if raw.isdigit():
        idx_num = int(raw)
        if 1 <= idx_num <= len(ordered_files):
            return ordered_files[idx_num - 1].file_path

    expanded = os.path.expanduser(raw)
    candidates = [expanded]
    if not os.path.isabs(expanded):
        if index.resolved_course:
            c_dir = os.path.join(index.vault_dir, index.resolved_course)
            candidates.extend([
                os.path.join(c_dir, expanded),
                os.path.join(c_dir, "Notes", expanded),
                os.path.join(c_dir, "Transcripts", expanded),
                os.path.join(c_dir, "Files", expanded),
                os.path.join(c_dir, "Assignments", expanded),
            ])
        candidates.append(os.path.join(index.vault_dir, expanded))
        candidates.append(os.path.join(os.path.dirname(index.vault_dir), expanded))

    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)

    low = raw.lower()
    exact_base = [f.file_path for f in ordered_files if os.path.basename(f.file_path).lower() == low]
    if exact_base:
        return exact_base[0]
    exact_stem = [
        f.file_path for f in ordered_files
        if os.path.splitext(os.path.basename(f.file_path))[0].lower() == low
    ]
    if exact_stem:
        return exact_stem[0]
    partial = [
        f.file_path for f in ordered_files
        if low in os.path.basename(f.file_path).lower() or low in f.rel_path.lower()
    ]
    if partial:
        return partial[0]
    return None


def load_focused_file(
    fpath: str,
    index: VaultIndex,
    max_words: int = MAX_FOCUS_WORDS,
) -> FocusedFile:
    abs_path = os.path.abspath(os.path.expanduser(fpath))
    if not os.path.isfile(abs_path):
        raise ValueError(f"File not found: {fpath}")

    with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()

    vault_root = layout.vault_root_for(index.vault_dir)
    try:
        rel_path = os.path.relpath(abs_path, vault_root)
    except ValueError:
        rel_path = os.path.basename(abs_path)
    if rel_path.startswith(".."):
        rel_path = os.path.basename(abs_path)

    mtime = os.path.getmtime(abs_path)
    course_lbl = index.resolved_course or "Focused"
    is_txt = abs_path.lower().endswith(".txt")
    category = "transcript" if is_txt else "note"

    if is_txt:
        chunks, title, _prev = index._parse_txt_transcript(
            raw, course_lbl, category, abs_path, rel_path, mtime, chunk_id_offset=0
        )
        lines = raw.splitlines()
        _meta, body_start_idx = _transcript_header(lines)
        body_text = "\n".join(lines[body_start_idx:]).strip()
    else:
        chunks, title, _prev = index._parse_markdown(
            raw, course_lbl, category, abs_path, rel_path, mtime, chunk_id_offset=0
        )
        _meta, body_text, _bsl = parse_frontmatter(raw)
        body_text = body_text.strip()

    if not body_text:
        body_text = raw.strip()

    line_count = len(body_text.splitlines())
    words = body_text.split()
    word_count = len(words)
    truncated = False
    if word_count > max_words:
        truncated = True
        kept = " ".join(words[:max_words])
        body_text = (
            f"{kept}\n\n[Note: Document truncated at {max_words:,} of {word_count:,} words "
            "to fit local context budget.]"
        )

    return FocusedFile(
        file_path=abs_path,
        rel_path=rel_path,
        title=title or os.path.basename(abs_path),
        category=category,
        text=body_text,
        word_count=min(word_count, max_words),
        line_count=line_count,
        truncated=truncated,
        chunks=chunks,
    )
