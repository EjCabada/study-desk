"""Argument parsing and dispatch for vault-ask."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from typing import List, Optional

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
)
from study_desk.ask.files import (
    Chunk,
    detect_referenced_files,
    FileRecord,
    FocusedFile,
    load_focused_file,
    resolve_file_arg,
)
from study_desk.ask.index import VaultIndex
from study_desk.ask.prompts import is_summary_intent
from study_desk.ask.quiz import run_quiz_session
from study_desk.ask.repl import run_repl
from study_desk.ask.runtime import (
    create_session,
    DEFAULT_IDLE_TIMEOUT,
    load_env_config,
    resolve_runtime_settings,
    resolve_thinking_flag,
)
from study_desk.ask.turns import summarize_file_cached
from study_desk.ask.warm import run_warm_daemon, trigger_warm_background
from study_desk.ask.web import print_web_sources, web_lookup
from study_desk.config.env import cfg_setting
from study_desk.config.paths import (
    DEFAULT_CONCEPTS_DIR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    DEFAULT_EMBED_CACHE,
    DEFAULT_VAULT_DIR,
)
from study_desk.entrypoints import _tool_path
from study_desk.vault.summaries import read_cached_summary


def main(argv: Optional[List[str]] = None) -> int:
    signal.signal(signal.SIGHUP, lambda *_: os._exit(0))

    parser = argparse.ArgumentParser(
        prog="vault-ask",
        description="Zero-daemon Local Vault RAG Q&A and Active-Recall Quiz CLI",
    )
    parser.add_argument("question", nargs="*", help="Question (or quiz topic with --quiz)")
    parser.add_argument("--course", help="Scope retrieval/quiz to ~/vault/Classes/<CODE>/")
    parser.add_argument("--file", dest="focus_file", help="Focus an entire note or transcript (up to 12,000 words)")
    parser.add_argument("--web", action="store_true", help="Augment answer with Wikipedia/DuckDuckGo web lookup")
    parser.add_argument("--include-concepts", action="store_true", help="Also include ~/vault/Concepts/")
    parser.add_argument("--search-only", action="store_true", help="Offline BM25 retrieval only (no ollama)")
    parser.add_argument("--sources", action="store_true", help="Print retrieved source chunks & citations")
    parser.add_argument("--quiz", action="store_true", help="Run interactive 1-question-at-a-time active-recall quiz")
    parser.add_argument("-n", "--questions", type=int, default=5, help="Number of quiz questions (default: 5)")
    parser.add_argument("--backend", choices=["auto", "mlx", "ollama"], help="Inference backend (default: auto)")
    parser.add_argument("--model", help="Override model ID (default: mlx-community/Qwen3.5-4B-4bit or qwen2.5:7b)")
    parser.add_argument("--thinking", choices=["auto", "on", "off"], help="Reasoning <think> mode (default: auto)")
    parser.add_argument("--warm", action="store_true", help="Pre-warm local AI server in background & exit")
    parser.add_argument("--idle-timeout", type=int, default=DEFAULT_IDLE_TIMEOUT, help="Idle seconds before warm server exits (default: 180)")
    parser.add_argument("--warm-daemon", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--embed-model", help="Override Ollama embedding model (default: nomic-embed-text)")
    parser.add_argument("--embed-cache", default=DEFAULT_EMBED_CACHE, help="Override SQLite embedding cache path")
    parser.add_argument("--no-embeddings", action="store_true", help="Disable hybrid vector retrieval (use pure BM25)")
    parser.add_argument("--top-k", type=int, default=6, help="Max retrieved chunks (default: 6)")
    parser.add_argument("--max-chars", type=int, default=6500, help="Context character budget (default: 6500)")
    parser.add_argument("--once", action="store_true", help="Exit immediately after answering a single question")
    parser.add_argument("--summarize-file", help="Summarize file with SHA-256 caching to <Course>/AI/summaries/<stem>-summary.md")
    parser.add_argument("--summarize-missing", action="store_true", help="Generate cached summaries for all unsummarized transcripts")
    parser.add_argument("--force-summary", action="store_true", help="Regenerate cached summary even if source SHA-256 matches")
    parser.add_argument("--completed", action="store_true", help="Quiz mode: include completed assignments from todos.db + notes/transcripts")
    parser.add_argument("--vault-dir", help="Override ~/vault/Classes directory")
    parser.add_argument("--concepts-dir", default=DEFAULT_CONCEPTS_DIR, help="Override ~/vault/Concepts directory")
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH, help="Override todos.db path")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Override config.env path")
    args = parser.parse_args(argv)

    cfg = load_env_config(os.path.expanduser(args.config))
    rt = resolve_runtime_settings(
        cfg=cfg,
        args_backend=args.backend,
        args_model=args.model,
        args_thinking=args.thinking,
    )
    if args.warm_daemon:
        return run_warm_daemon(rt, idle_timeout=args.idle_timeout)
    if args.warm:
        return trigger_warm_background(
            rt, os.path.expanduser(args.config), args.idle_timeout,
            launch_target=_tool_path("vault-ask"),
        )

    vault_dir = os.path.expanduser(
        args.vault_dir or cfg_setting(cfg, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") or DEFAULT_VAULT_DIR
    )
    concepts_dir = os.path.expanduser(args.concepts_dir)
    db_path = os.path.expanduser(args.db_path or cfg.get("TODO_DB_PATH") or DEFAULT_DB_PATH)
    model = rt["model"]
    embed_model = args.embed_model or rt["embed_model"]
    embed_cache_path = os.path.expanduser(args.embed_cache)
    chat_thinking = resolve_thinking_flag(rt["thinking"], is_quiz=False)
    quiz_thinking = resolve_thinking_flag(rt["thinking"], is_quiz=True)

    index = VaultIndex(
        vault_dir=vault_dir,
        concepts_dir=concepts_dir,
        course=args.course,
        include_concepts=args.include_concepts,
    )
    try:
        index.build()
    except ValueError as exc:
        print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
        return 1

    focused: Optional[FocusedFile] = None
    explicit_focus = False
    scoped_chunks: Optional[List[Chunk]] = None
    if args.focus_file:
        explicit_focus = True
        resolved_fp = resolve_file_arg(args.focus_file, index)
        if not resolved_fp:
            print(f"{C_RED}Error:{C_RESET} File not found: {args.focus_file}", file=sys.stderr)
            return 1
        try:
            focused = load_focused_file(resolved_fp, index)
        except (OSError, ValueError) as exc:
            print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
            return 1

    query_text = " ".join(args.question).strip()

    # Filename-aware auto-scoping when --file is not explicitly provided
    if not explicit_focus and query_text:
        matched_files = detect_referenced_files(query_text, index)
        if len(matched_files) == 1:
            try:
                focused = load_focused_file(matched_files[0].file_path, index)
                print(f"{C_DIM}[Auto-scoped to: {focused.rel_path}]{C_RESET}", file=sys.stderr)
            except (OSError, ValueError):
                focused = None
        elif len(matched_files) > 1:
            matched_paths = {m.file_path for m in matched_files}
            scoped_chunks = [ch for ch in index.chunks if ch.file_path in matched_paths]
            labels = ", ".join(m.rel_path for m in matched_files[:3])
            print(f"{C_DIM}[Auto-scoped to matched files: {labels}]{C_RESET}", file=sys.stderr)

    # Offline search-only mode (never invokes Ollama)
    if args.search_only:
        if args.quiz:
            return run_quiz_session(
                index=index,
                session=None,
                model=model,
                num_questions=max(1, args.questions),
                topic=query_text,
                search_only=True,
                focused_file=focused,
                completed_only=args.completed,
                db_path=db_path,
            )
        if focused is not None and (not query_text or is_summary_intent(query_text)):
            print_focused_summary(focused)
            return 0
        if not query_text:
            print_index_summary(index)
            return 0
        chunk_pool = focused.chunks if focused is not None else scoped_chunks
        hits = index.retrieve(
            query_text,
            top_k=max(1, args.top_k),
            max_chars=max(500, args.max_chars),
            chunks_override=chunk_pool,
        )
        print_search_results(hits, query_text)
        if args.web:
            wres = web_lookup(query_text)
            print_web_sources(wres, show_snippets=True)
        return 0

    # Batch / cached file summary modes
    if args.summarize_file:
        target_fp = resolve_file_arg(args.summarize_file, index)
        if not target_fp:
            print(f"{C_RED}Error:{C_RESET} File not found: {args.summarize_file}", file=sys.stderr)
            return 1
        if not args.force_summary:
            cached = read_cached_summary(target_fp)
            if cached and cached[2]:
                sp, body, _ = cached
                print(f"{C_DIM}[Cached summary hit: {sp} — instant, 0 GPU]{C_RESET}", file=sys.stderr)
                print(body)
                return 0
        try:
            with create_session(rt) as session:
                sp, _body, _hit = summarize_file_cached(
                    target_fp, index, session, model, force=args.force_summary, print_tokens=True, enable_thinking=False
                )
                session.unload_model(model)
                print(f"\n{C_GREEN}Saved summary:{C_RESET} {sp}", file=sys.stderr)
                return 0
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
            return 1

    if args.summarize_missing:
        transcripts = [
            f for f in sorted(index.files, key=lambda x: (-x.mtime, x.rel_path))
            if f.file_path.lower().endswith(".txt") and not f.file_path.lower().endswith("-summary.md")
        ]
        if not transcripts:
            print(f"{C_YELLOW}No .txt transcripts found in scope.{C_RESET}")
            return 0
        stale: List[FileRecord] = []
        fresh_cnt = 0
        for tr in transcripts:
            cached = None if args.force_summary else read_cached_summary(tr.file_path)
            if cached and cached[2]:
                fresh_cnt += 1
            else:
                stale.append(tr)
        if not stale:
            print(f"{C_GREEN}All {fresh_cnt} transcript(s) already have fresh cached summaries.{C_RESET}")
            return 0
        print(f"{C_CYAN}Summarizing {len(stale)} transcript(s) ({fresh_cnt} already cached)...{C_RESET}")
        done_cnt = 0
        try:
            with create_session(rt) as session:
                if not session.ensure_model(model):
                    return 1
                for idx_t, tr in enumerate(stale, 1):
                    print(f"\n{C_BOLD}[{idx_t}/{len(stale)}] {tr.rel_path}{C_RESET}")
                    sp, _body, _hit = summarize_file_cached(
                        tr.file_path, index, session, model, force=args.force_summary, print_tokens=False, enable_thinking=False
                    )
                    done_cnt += 1
                    print(f"  {C_GREEN}Saved:{C_RESET} {sp}")
                session.unload_model(model)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
            return 1
        print(f"\n{C_GREEN}Complete:{C_RESET} generated {done_cnt} summary file(s), skipped {fresh_cnt} fresh cache(s).")
        return 0

    if not index.chunks and focused is None:
        scope_lbl = index.resolved_course or vault_dir
        print(f"{C_YELLOW}No indexable Markdown or .txt transcript files found in {scope_lbl}.{C_RESET}")
        return 1

    # Quiz mode
    if args.quiz:
        try:
            with create_session(rt) as session:
                rc = run_quiz_session(
                    index=index,
                    session=session,
                    model=model,
                    num_questions=max(1, args.questions),
                    topic=query_text,
                    search_only=False,
                    focused_file=focused,
                    completed_only=args.completed,
                    db_path=db_path,
                    enable_thinking=quiz_thinking,
                )
                session.unload_model(model)
                return rc
        except RuntimeError as exc:
            print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
            return 1

    try:
        with create_session(rt) as session:
            return run_repl(
                args, index, session, model, query_text, focused, explicit_focus, scoped_chunks,
                embed_model=embed_model, embed_cache_path=embed_cache_path,
                chat_thinking=chat_thinking, db_path=db_path,
            )
    except RuntimeError as exc:
        print(f"{C_RED}Error:{C_RESET} {exc}", file=sys.stderr)
        return 1
