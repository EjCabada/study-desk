"""Interactive Ask commands and single-shot answer handling."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from study_desk.ask.display import (
    C_BOLD,
    C_CYAN,
    C_DIM,
    C_GREEN,
    C_RED,
    C_RESET,
    C_YELLOW,
    print_focused_summary,
    print_index_summary,
    print_search_results,
    print_sources,
)
from study_desk.ask.files import Chunk, FocusedFile, load_focused_file, resolve_file_arg
from study_desk.ask.index import VaultIndex
from study_desk.ask.quiz import run_quiz_session
from study_desk.ask.turns import answer_turn


def print_repl_help() -> None:
    print(
        f"\n{C_BOLD}Commands:{C_RESET}\n"
        "  /file [id|name|off]  Focus a full note/transcript (up to 12k words), list files, or clear\n"
        "  /sum [id|name]       Summarize focused file (or newest note/transcript)\n"
        "  /web <query>         Fetch Wikipedia/DDG facts + combine with vault context\n"
        "  /sources             Show retrieved chunks from the last answer\n"
        "  /search <query>      Offline BM25 search without invoking Ollama\n"
        "  /course <CODE|all>   Switch course scope\n"
        "  /quiz [topic]        Start an active-recall quiz in current scope/file\n"
        "  /clear               Clear conversation history\n"
        "  /quit                Exit vault-ask\n"
    )


def run_repl(
    args: argparse.Namespace,
    index: VaultIndex,
    session: Any,
    model: str,
    query_text: str,
    focused: Optional[FocusedFile],
    explicit_focus: bool,
    scoped_chunks: Optional[List[Chunk]],
    *,
    embed_model: str,
    embed_cache_path: str,
    chat_thinking: bool,
    db_path: str,
) -> int:
    history: List[Dict[str, str]] = []
    last_hits: List[Tuple[float, Chunk]] = []
    is_tty = sys.stdin.isatty() and sys.stdout.isatty()

    def ask(q: str, use_web: bool = False, force_summary: bool = False) -> None:
        nonlocal last_hits
        last_hits = answer_turn(
            q, index, session, model, history, last_hits,
            focused=focused, explicit_focus=explicit_focus, scoped_chunks=scoped_chunks,
            use_web=use_web, force_summary=force_summary, force_refresh=args.force_summary,
            chat_thinking=chat_thinking, show_sources=args.sources, no_embeddings=args.no_embeddings,
            embed_model=embed_model, embed_cache_path=embed_cache_path, db_path=db_path,
            top_k=max(1, args.top_k), max_chars=max(500, args.max_chars),
        )

    if query_text:
        ask(query_text, use_web=args.web)
        if args.once or not is_tty:
            session.unload_model(model)
            return 0

    if not session.ensure_model(model):
        return 1

    if not is_tty:
        if focused is not None:
            print_focused_summary(focused)
        else:
            print_index_summary(index)
        return 0

    scope_lbl = index.resolved_course or "All Courses + Concepts"
    focus_banner = f" · focus={os.path.basename(focused.file_path)}" if focused else ""
    print(
        f"\n{C_CYAN}{C_BOLD}vault-ask{C_RESET} {C_DIM}({scope_lbl} · {len(index.files)} files"
        f"{focus_banner} · model={model} · /help for commands){C_RESET}"
    )
    if focused is not None:
        print(
            f"{C_GREEN}Full-file focus:{C_RESET} {focused.rel_path} "
            f"({focused.word_count:,} words; type /sum to summarize or /file off to exit)"
        )

    while True:
        prompt_tag = f"[{os.path.basename(focused.file_path)}] " if focused else ""
        try:
            line = input(f"\n{C_CYAN}Ask {prompt_tag}> {C_RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print("")
            break
        if not line:
            continue
        low = line.lower()
        if low in ("/quit", "/exit", "quit", "exit", "/q", "q"):
            break
        if low in ("/help", "/?", "?"):
            print_repl_help()
            continue
        if low == "/clear":
            history.clear()
            print(f"{C_GREEN}Conversation history cleared.{C_RESET}")
            continue
        if low == "/sources":
            if focused is not None:
                print_focused_summary(focused)
            else:
                print_sources(last_hits, show_scores=True)
            continue
        if low.startswith("/search "):
            sq = line[8:].strip()
            pool = focused.chunks if focused is not None else None
            shits = index.retrieve(
                sq,
                top_k=max(1, args.top_k),
                max_chars=max(500, args.max_chars),
                chunks_override=pool,
            )
            print_search_results(shits, sq)
            continue
        if low == "/file" or low.startswith("/file "):
            arg = line[5:].strip()
            if not arg:
                if focused is not None:
                    print_focused_summary(focused)
                ordered = sorted(index.files, key=lambda f: (-f.mtime, f.rel_path))
                print(f"\n{C_BOLD}Available Files (use '/file <number>' or '/file <name>'):{C_RESET}")
                for i, f in enumerate(ordered[:25], 1):
                    print(f"  [{i}] [{f.category}] {f.rel_path} ({f.chunk_count} chunks)")
                if not ordered:
                    print("  (no files indexed)")
                continue
            if arg.lower() in ("off", "clear", "none", "reset"):
                focused = None
                explicit_focus = False
                scoped_chunks = None
                history.clear()
                print(f"{C_GREEN}Exited full-file focus mode (back to BM25 retrieval).{C_RESET}")
                continue
            rfp = resolve_file_arg(arg, index)
            if not rfp:
                print(f"{C_RED}File not found:{C_RESET} {arg}")
                continue
            try:
                focused = load_focused_file(rfp, index)
                explicit_focus = True
                scoped_chunks = None
                history.clear()
                print_focused_summary(focused)
            except (OSError, ValueError) as exc:
                print(f"{C_RED}Error:{C_RESET} {exc}")
            continue
        if low == "/sum" or low.startswith("/sum "):
            arg = line[4:].strip()
            if arg:
                rfp = resolve_file_arg(arg, index)
                if not rfp:
                    print(f"{C_RED}File not found:{C_RESET} {arg}")
                    continue
                try:
                    focused = load_focused_file(rfp, index)
                    explicit_focus = True
                    scoped_chunks = None
                    history.clear()
                except (OSError, ValueError) as exc:
                    print(f"{C_RED}Error:{C_RESET} {exc}")
                    continue
            elif focused is None:
                ordered = sorted(index.files, key=lambda f: (-f.mtime, f.rel_path))
                preferred = [f for f in ordered if f.category in ("transcript", "note", "concept")]
                pick_f = (preferred or ordered)[0] if ordered else None
                if not pick_f:
                    print(f"{C_YELLOW}No file available to summarize.{C_RESET}")
                    continue
                focused = load_focused_file(pick_f.file_path, index)
                explicit_focus = True
                scoped_chunks = None
                history.clear()
                print(f"{C_DIM}Auto-selected newest file: {focused.rel_path}{C_RESET}")

            sum_q = (
                "Summarize the main points of this document with these sections:\n"
                "1. Key Themes & Big Picture\n"
                "2. Core Concepts, Figures & Terms\n"
                "3. Key Examples, Categories & Critiques\n"
                "4. 3 Likely Exam Questions"
            )
            ask(sum_q, use_web=False, force_summary=True)
            continue
        if low.startswith("/web"):
            wq = line[4:].strip()
            if not wq:
                print("Usage: /web <query>")
                continue
            ask(wq, use_web=True)
            continue
        if low.startswith("/course"):
            new_c = line[7:].strip()
            target_c = None if (not new_c or new_c.lower() == "all") else new_c
            new_idx = VaultIndex(
                vault_dir=index.vault_dir,
                concepts_dir=index.concepts_dir,
                course=target_c,
                include_concepts=args.include_concepts,
            )
            try:
                new_idx.build()
            except ValueError as exc:
                print(f"{C_RED}Error:{C_RESET} {exc}")
                continue
            index = new_idx
            focused = None
            explicit_focus = False
            scoped_chunks = None
            history.clear()
            last_hits = []
            new_lbl = index.resolved_course or "All Courses + Concepts"
            print(f"{C_GREEN}Switched scope:{C_RESET} {new_lbl} ({len(index.files)} files, {len(index.chunks)} chunks)")
            continue
        if low.startswith("/quiz"):
            topic = line[5:].strip()
            run_quiz_session(
                index=index,
                session=session,
                model=model,
                num_questions=max(1, args.questions),
                topic=topic,
                search_only=False,
                focused_file=focused,
            )
            continue

        ask(line, use_web=args.web)

    return 0
