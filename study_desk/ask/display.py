"""Terminal colors and CLI formatting for local sources."""

from __future__ import annotations

import datetime
import os
import re
import sys
from collections import Counter
from typing import Sequence, Tuple, TYPE_CHECKING

from study_desk.ask.files import Chunk, FocusedFile

if TYPE_CHECKING:
    from study_desk.ask.index import VaultIndex


if sys.stdout.isatty():
    C_RESET = "\033[0m"
    C_BOLD = "\033[1m"
    C_DIM = "\033[2m"
    C_CYAN = "\033[1;36m"
    C_GREEN = "\033[1;32m"
    C_YELLOW = "\033[1;33m"
    C_RED = "\033[1;31m"
    C_MAGENTA = "\033[1;35m"
else:
    C_RESET = C_BOLD = C_DIM = C_CYAN = C_GREEN = C_YELLOW = C_RED = C_MAGENTA = ""


def print_sources(hits: Sequence[Tuple[float, Chunk]], show_scores: bool = False) -> None:
    if not hits:
        print(f"{C_DIM}(No matching vault sources found.){C_RESET}")
        return
    print(f"\n{C_CYAN}Sources:{C_RESET}")
    for idx, (score, ch) in enumerate(hits, 1):
        sc_str = f" (score={score:.2f})" if show_scores else ""
        print(f"  {C_BOLD}[{idx}]{C_RESET} {ch.citation}{sc_str}")


def print_search_results(hits: Sequence[Tuple[float, Chunk]], query: str) -> None:
    print(f"{C_CYAN}{C_BOLD}Search:{C_RESET} {query}")
    if not hits:
        print(f"{C_YELLOW}No matching passages found.{C_RESET}")
        return
    for idx, (score, ch) in enumerate(hits, 1):
        print(f"\n{C_BOLD}[{idx}]{C_RESET} {C_GREEN}{ch.citation}{C_RESET}  {C_DIM}(score={score:.2f}){C_RESET}")
        excerpt = ch.text.strip()
        if len(excerpt) > 420:
            excerpt = excerpt[:417].rstrip() + "..."
        for ln in excerpt.splitlines():
            print(f"    {ln}")


def print_index_summary(index: VaultIndex) -> None:
    scope = index.resolved_course or "All Courses"
    if not index.resolved_course and os.path.isdir(index.concepts_dir):
        scope += " + Concepts"
    elif index.include_concepts and os.path.isdir(index.concepts_dir):
        scope += " + Concepts"

    cat_counts = Counter(f.category for f in index.files)
    print(f"{C_CYAN}{C_BOLD}Vault Scope:{C_RESET} {scope}")
    print(f"  Vault Dir : {index.vault_dir}")
    print(f"  Files     : {len(index.files)}  |  Chunks: {len(index.chunks)}")
    if cat_counts:
        breakdown = ", ".join(f"{k}={v}" for k, v in sorted(cat_counts.items()))
        print(f"  Breakdown : {breakdown}")

    if not index.files:
        print(f"{C_YELLOW}No Markdown or .txt transcript files indexed in this scope.{C_RESET}")
        return

    recent_files = sorted(index.files, key=lambda f: (-f.mtime, f.rel_path))
    print(f"\n{C_BOLD}Indexed Files (newest first):{C_RESET}")
    for f in recent_files[:25]:
        dt = datetime.datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d")
        print(f"  - [{f.category}] {f.rel_path} ({f.chunk_count} chunks, {dt})")
    if len(recent_files) > 25:
        print(f"  ... and {len(recent_files) - 25} more files")

    recent_notes = [f for f in recent_files if f.category in ("note", "transcript", "concept")][:3]
    if recent_notes:
        print(f"\n{C_BOLD}Recent Note/Transcript Previews:{C_RESET}")
        for f in recent_notes:
            print(f"  {C_GREEN}{f.rel_path}{C_RESET}: {f.preview}")


def print_focused_summary(ff: FocusedFile) -> None:
    trunc_note = " (truncated to 12,000 words)" if ff.truncated else ""
    print(f"{C_CYAN}{C_BOLD}Focused File:{C_RESET} {ff.rel_path}")
    print(f"  Title  : {ff.title}")
    print(f"  Words  : {ff.word_count:,}{trunc_note}  |  Lines: {ff.line_count}  |  Chunks: {len(ff.chunks)}")
    prev = re.sub(r"\s+", " ", ff.text)[:220]
    if prev:
        print(f"  Preview: {prev}...")
