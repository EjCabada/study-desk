"""Interactive quiz and offline quiz previews."""

from __future__ import annotations

import sys
from typing import Any, List, Optional, Sequence, Tuple

from study_desk.ask.display import C_BOLD, C_CYAN, C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW
from study_desk.ask.files import FocusedFile
from study_desk.ask.index import VaultIndex
from study_desk.ask.retrieval import select_even_chunks
from study_desk.config.paths import DEFAULT_DB_PATH
from study_desk.storage.todos import load_all_completed_slugs, load_course_progress


def run_quiz_session(
    index: VaultIndex,
    session: Optional[Any],
    model: str,
    num_questions: int,
    topic: str = "",
    search_only: bool = False,
    focused_file: Optional[FocusedFile] = None,
    completed_only: bool = False,
    db_path: str = DEFAULT_DB_PATH,
    enable_thinking: bool = True,
) -> int:
    completed_slugs: Optional[List[str]] = None
    if completed_only:
        if index.resolved_course:
            prog = load_course_progress(index.resolved_course, db_path=db_path)
            completed_slugs = prog.get("completed_slugs") or []
        else:
            completed_slugs = load_all_completed_slugs(db_path=db_path)

    if focused_file is not None:
        if topic.strip():
            hits = index.retrieve(
                topic.strip(),
                top_k=max(num_questions * 2, 8),
                max_chars=24000,
                chunks_override=focused_file.chunks,
            )
            chunks = [ch for _, ch in hits][:num_questions]
        else:
            chunks = select_even_chunks(focused_file.chunks, num_questions)
    else:
        chunks = index.select_quiz_chunks(
            num_questions=num_questions,
            topic=topic,
            completed_slugs=completed_slugs,
        )

    if not chunks:
        print(f"{C_YELLOW}No notes, transcripts, or course docs found to generate quiz questions.{C_RESET}")
        return 0 if search_only else 1

    if search_only:
        hdr = f"Quiz Source Selection ({len(chunks)} chunks" + (f", file: {focused_file.rel_path}" if focused_file else "") + ")"
        print(f"{C_CYAN}{C_BOLD}{hdr}:{C_RESET}")
        for idx, ch in enumerate(chunks, 1):
            print(f"\n{C_BOLD}[Q{idx}]{C_RESET} {C_GREEN}{ch.citation}{C_RESET}")
            excerpt = ch.text.strip()
            if len(excerpt) > 360:
                excerpt = excerpt[:357].rstrip() + "..."
            for ln in excerpt.splitlines():
                print(f"    {ln}")
        return 0

    assert session is not None
    if not session.ensure_model(model):
        return 1

    scope = focused_file.rel_path if focused_file else (index.resolved_course or "Vault")
    print(f"\n{C_CYAN}{C_BOLD}━━━ Active-Recall Quiz: {scope} ({len(chunks)} questions, model: {model}) ━━━{C_RESET}")
    print(f"{C_DIM}Type your answer, or 'hint', 'skip', or 'quit'.{C_RESET}")

    asked = 0
    correct = 0
    partial = 0
    review_items: List[Tuple[str, str]] = []

    for q_num, ch in enumerate(chunks, 1):
        q_prompt = [
            {
                "role": "system",
                "content": (
                    "You are a strict, encouraging college tutor running an active-recall quiz. "
                    "Write ONE specific, clear question testable from the excerpt below. "
                    "Do NOT include the answer, hints, or multiple-choice options unless the excerpt is trivial. "
                    "Output only the question text."
                ),
            },
            {
                "role": "user",
                "content": f"Source ({ch.citation}):\n{ch.text}",
            },
        ]
        print(f"\n{C_BOLD}Question {q_num}/{len(chunks)}{C_RESET} {C_DIM}({ch.rel_path}){C_RESET}")
        try:
            question_text = session.chat_stream(
                q_prompt,
                model=model,
                temperature=0.3,
                print_tokens=True,
                enable_thinking=enable_thinking,
            )
        except Exception as exc:
            print(f"{C_RED}Error generating question:{C_RESET} {exc}", file=sys.stderr)
            break

        if not question_text:
            continue

        while True:
            try:
                user_ans = input(f"\n{C_CYAN}Your answer (or 'hint' / 'skip' / 'quit'): {C_RESET}").strip()
            except (EOFError, KeyboardInterrupt):
                user_ans = "quit"

            low = user_ans.lower()
            if low in ("quit", "/quit", "q", "/q", "exit", "/exit"):
                print(f"\n{C_YELLOW}Quiz ended early.{C_RESET}")
                _print_quiz_summary(asked, correct, partial, review_items)
                return 0
            if low in ("hint", "/hint"):
                hint_msgs = [
                    {
                        "role": "system",
                        "content": "Give a single short 1-sentence hint based strictly on the excerpt without revealing the full answer.",
                    },
                    {
                        "role": "user",
                        "content": f"Excerpt:\n{ch.text}\n\nQuestion: {question_text}",
                    },
                ]
                print(f"{C_YELLOW}Hint:{C_RESET} ", end="", flush=True)
                session.chat_stream(hint_msgs, model=model, temperature=0.2, print_tokens=True, enable_thinking=False)
                continue
            if low in ("skip", "/skip", ""):
                asked += 1
                ans_msgs = [
                    {
                        "role": "system",
                        "content": "Give a concise 2-3 sentence ideal answer grounded strictly in the excerpt.",
                    },
                    {
                        "role": "user",
                        "content": f"Excerpt:\n{ch.text}\n\nQuestion: {question_text}",
                    },
                ]
                print(f"{C_YELLOW}Model Answer:{C_RESET} ", end="", flush=True)
                session.chat_stream(ans_msgs, model=model, temperature=0.2, print_tokens=True, enable_thinking=enable_thinking)
                print(f"{C_DIM}Source: {ch.citation}{C_RESET}")
                review_items.append((question_text, ch.citation))
                break

            asked += 1
            grade_msgs = [
                {
                    "role": "system",
                    "content": (
                        "Grade the student's answer strictly against the provided excerpt.\n"
                        "Start your response with exactly one line:\n"
                        "Verdict: Correct\n"
                        "or\n"
                        "Verdict: Partially Correct\n"
                        "or\n"
                        "Verdict: Needs Review\n\n"
                        "Then give 1-2 sentences of specific feedback and a concise ideal answer."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Excerpt ({ch.citation}):\n{ch.text}\n\n"
                        f"Question: {question_text}\n\n"
                        f"Student Answer: {user_ans}"
                    ),
                },
            ]
            print("")
            feedback = session.chat_stream(
                grade_msgs,
                model=model,
                temperature=0.1,
                print_tokens=True,
                enable_thinking=enable_thinking,
            )
            print(f"{C_DIM}Source: {ch.citation}{C_RESET}")

            first_line = (feedback.splitlines()[0] if feedback else "").lower()
            if "partially correct" in first_line:
                partial += 1
                review_items.append((question_text, ch.citation))
            elif "correct" in first_line and "needs review" not in first_line:
                correct += 1
            else:
                review_items.append((question_text, ch.citation))
            break

    _print_quiz_summary(asked, correct, partial, review_items)
    return 0


def _print_quiz_summary(
    asked: int,
    correct: int,
    partial: int,
    review_items: Sequence[Tuple[str, str]],
) -> None:
    print(f"\n{C_GREEN}{C_BOLD}━━━ Quiz Summary ━━━{C_RESET}")
    if asked == 0:
        print("  No questions answered.")
        return
    score_pts = correct + 0.5 * partial
    print(f"  Answered : {asked}  |  Correct: {correct}  |  Partial: {partial}  |  Score: {score_pts:.1f}/{asked}")
    if review_items:
        print(f"\n{C_YELLOW}Sections to Review:{C_RESET}")
        for q_txt, cit in review_items:
            short_q = q_txt.replace("\n", " ")
            if len(short_q) > 78:
                short_q = short_q[:75] + "..."
            print(f"  - {cit}")
            print(f"    {C_DIM}{short_q}{C_RESET}")
