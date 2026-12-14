#!/usr/bin/env bash
# tests/run-tests.sh — standalone headless test suite for study-desk.
#
# Run:  ./tests/run-tests.sh
# Exits 0 only if every check passes. These tests do not depend on dotfiles,
# macOS GUI apps, or an LLM backend: curses is stubbed, MLX is mocked, and all
# filesystem state is created under temporary directories.

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
SKIP=0
FAILED_NAMES=()

ok()   { PASS=$((PASS + 1)); printf '  ok    %s\n' "$1"; }
bad()  { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); printf '  FAIL  %s\n' "$1"; }
skip() { SKIP=$((SKIP + 1)); printf '  skip  %s (%s)\n' "$1" "${2:-}"; }

# Sandbox XDG state so tests never touch the user's real ~/.local/state.
export XDG_STATE_HOME="$(mktemp -d)/state"
export VAULT_ASK_NO_WARM=1
export STUDY_DESK_HEADLESS=1

# ---------------------------------------------------------------------------
echo "== Syntax =="
for f in bin/lecturedl; do
  if [[ ! -f "$ROOT/$f" ]]; then
    skip "bash -n $f" "file not found"
    continue
  fi
  if bash -n "$ROOT/$f" 2>/dev/null; then ok "bash -n $f"; else bad "bash -n $f"; fi
done

if command -v python3 >/dev/null 2>&1; then
  for f in bin/canvas-sync bin/course bin/vault-ask bin/vault-ai share/study-tui/study_ui.py; do
    if [[ ! -f "$ROOT/$f" ]]; then
      skip "py_compile $f" "file not found"
      continue
    fi
    if python3 -B -c 'import py_compile, sys, tempfile, os; fd, p = tempfile.mkstemp(suffix=".pyc"); os.close(fd);
try: py_compile.compile(sys.argv[1], cfile=p, doraise=True)
finally: os.unlink(p)' "$ROOT/$f" 2>/dev/null; then
      ok "py_compile $f"
    else
      bad "py_compile $f"
    fi
  done
else
  skip "py_compile checks" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== uniform naming, env fallbacks & legacy migration =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY' >/dev/null 2>&1
import importlib.machinery, importlib.util, json, os, sys, tempfile

root = sys.argv[1]
ui_path = os.path.join(root, "share", "study-tui", "study_ui.py")
loader = importlib.machinery.SourceFileLoader("study_ui", ui_path)
spec = importlib.util.spec_from_loader("study_ui", loader)
ui = importlib.util.module_from_spec(spec)
sys.modules["study_ui"] = ui
loader.exec_module(ui)

# Default prefs live in the study-desk state dir (not course-hub).
assert os.path.basename(os.path.dirname(ui.DEFAULT_UI_PREFS_PATH)) == "study-desk", ui.DEFAULT_UI_PREFS_PATH

# env_setting / cfg_setting prefer STUDY_DESK_*, fall back to COURSE_*.
assert ui.env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == ""
os.environ["COURSE_VAULT_DIR"] = "legacy"
assert ui.env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == "legacy"
os.environ["STUDY_DESK_VAULT_DIR"] = "new"
assert ui.env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == "new"
del os.environ["STUDY_DESK_VAULT_DIR"]; del os.environ["COURSE_VAULT_DIR"]
assert ui.cfg_setting({"COURSE_VAULT_DIR": "b"}, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == "b"
assert ui.cfg_setting({"STUDY_DESK_VAULT_DIR": "a", "COURSE_VAULT_DIR": "b"}, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == "a"

# env_flag / headless / no-probe honor both generations. (The suite exports
# STUDY_DESK_HEADLESS=1 globally, so clear it here to test both flags directly.)
os.environ.pop("STUDY_DESK_HEADLESS", None)
os.environ["COURSE_HUB_HEADLESS"] = "1"
assert ui.headless_enabled() is True and ui.no_probe_enabled() is False
del os.environ["COURSE_HUB_HEADLESS"]
assert ui.headless_enabled() is False
os.environ["STUDY_DESK_NO_PROBE"] = "1"
assert ui.no_probe_enabled() is True and ui.headless_enabled() is False
del os.environ["STUDY_DESK_NO_PROBE"]

# Settings mirror the new keys into config.env.
assert ui.CONFIG_ENV_KEYS["vault_dir"] == "STUDY_DESK_VAULT_DIR"
assert ui.CONFIG_ENV_KEYS["open_mode"] == "STUDY_DESK_OPEN_MODE"

with tempfile.TemporaryDirectory() as tmp:
    ui.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui.LEGACY_STATE_UI_PREFS_PATH = os.path.join(tmp, "state-course-hub-ui.json")
    ui.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "config-course-hub-ui.json")

    # Legacy ~/.config/course-hub/ui.json migrates on first load.
    with open(ui.LEGACY_UI_PREFS_PATH, "w") as f:
        json.dump({"theme": "gruvbox-dark", "thinking": "on"}, f)
    p = ui.load_ui_prefs(path=None)
    assert p["theme"] == "gruvbox-dark" and p["thinking"] == "on", p
    assert os.path.isfile(ui.DEFAULT_UI_PREFS_PATH), "legacy config dir should be migrated"

    # Legacy ~/.local/state/course-hub/ui.json takes precedence over the config dir.
    os.remove(ui.DEFAULT_UI_PREFS_PATH)
    with open(ui.LEGACY_STATE_UI_PREFS_PATH, "w") as f:
        json.dump({"theme": "nord"}, f)
    p2 = ui.load_ui_prefs(path=None)
    assert p2["theme"] == "nord", p2
PY
  then
    ok "study-desk naming, env fallbacks & legacy migration"
  else
    bad "study-desk naming, env fallbacks & legacy migration"
  fi
else
  skip "study-desk naming" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== vault-ask retrieval & caching =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT/bin/vault-ask" <<'PY' >/dev/null 2>&1
import importlib.machinery, importlib.util, os, sys, tempfile

va_path = sys.argv[1]
loader = importlib.machinery.SourceFileLoader("va_test", va_path)
spec = importlib.util.spec_from_loader("va_test", loader)
va = importlib.util.module_from_spec(spec)
loader.exec_module(va)

with tempfile.TemporaryDirectory() as tmp:
    classes = os.path.join(tmp, "vault", "Classes")
    concepts = os.path.join(tmp, "vault", "Concepts")
    rel = os.path.join(classes, "REL321")
    os.makedirs(os.path.join(rel, "Notes"))
    os.makedirs(os.path.join(rel, "Assignments"))
    os.makedirs(concepts)

    syl_p = os.path.join(rel, "Syllabus.md")
    with open(syl_p, "w") as f:
        f.write("# REL321 Syllabus\n\nGrading policy: exams are 50%.\n")

    asg_p = os.path.join(rel, "Assignments", "m7-assignment.md")
    with open(asg_p, "w") as f:
        f.write("# Module 7 Assignment\n\nWrite a 500-word analysis of future readings.\n")

    lec_p = os.path.join(rel, "Notes", "lecture 7c.txt")
    paras = []
    for k in range(1, 7):
        sents = " ".join(f"Topic{k} sentence {j} discusses popular culture." for j in range(1, 55))
        paras.append(sents)
    with open(lec_p, "w") as f:
        f.write("# Transcript: lecture 7c\n# Course: REL321\n" + "=" * 40 + "\n\n" + "\n\n".join(paras) + "\n")

    idx = va.VaultIndex(vault_dir=classes, concepts_dir=concepts, course="REL321")
    idx.build()

    assert va.is_summary_intent("Summarize the main points of lecture 7c") is True
    assert va.is_summary_intent("What does the syllabus say about grading?") is False
    m_lec = va.detect_referenced_files("Summarize the main points of lecture 7c", idx)
    assert len(m_lec) == 1 and m_lec[0].file_path == os.path.abspath(lec_p), m_lec
    m_syl = va.detect_referenced_files("Check the syllabus grading policy", idx)
    assert len(m_syl) == 1 and m_syl[0].file_path == os.path.abspath(syl_p), m_syl

    lec_chunks = [c for c in idx.chunks if c.file_path == os.path.abspath(lec_p)]
    assert len(lec_chunks) >= 4
    assert all(len(c.text.split()) <= 420 for c in lec_chunks)
    ctx_str = va.format_context_block([(1.0, lec_chunks[0])])
    assert f"[File: {lec_chunks[0].rel_path} | Course: REL321 | Lines: L{lec_chunks[0].start_line}-L{lec_chunks[0].end_line}]" in ctx_str

    ff = va.load_focused_file(lec_p, idx)
    mr_secs = va.split_text_for_map_reduce(ff.text)
    assert len(mr_secs) >= 3
    assert "Topic1" in mr_secs[0] and "Topic6" in mr_secs[-1]

    c0, c1, c2 = lec_chunks[0], lec_chunks[1], lec_chunks[2]
    fused = va.rrf_fuse([c0, c1], [c1, c2], k=60)
    assert fused[0][1].chunk_id == c1.chunk_id

    db_p = os.path.join(tmp, "emb.db")
    cache = va.EmbeddingCache(db_p)
    h1 = cache.file_sha256(syl_p)
    cache.store_file_embeddings(syl_p, "nomic-embed-text", h1, ["a"], [[0.1, 0.2, 0.3]])
    got = cache.get_file_embeddings(syl_p, "nomic-embed-text", h1, 1)
    assert got is not None and len(got) == 1 and abs(got[0][0] - 0.1) < 1e-5
    with open(syl_p, "a") as f:
        f.write("\nExtra line invalidating hash.\n")
    h2 = cache.file_sha256(syl_p)
    assert h2 != h1
    assert cache.get_file_embeddings(syl_p, "nomic-embed-text", h2, 1) is None
    cache.close()

    assert va.compute_optimal_num_ctx([{"content": "short query"}], min_ctx=2048) == 2048
    assert va.compute_optimal_num_ctx([{"content": "word " * 4000}], min_ctx=2048) == 8192

    expected_sum = os.path.abspath(os.path.join(rel, "AI", "summaries", "lecture 7c-summary.md"))
    assert va.summary_path_for(lec_p) == expected_sum
    assert va.summary_path_for(syl_p) == os.path.abspath(os.path.join(rel, "AI", "summaries", "Syllabus-summary.md"))
    assert va.summary_path_for(asg_p) == os.path.abspath(os.path.join(rel, "AI", "summaries", "m7-assignment-summary.md"))
    written_p = va.write_cached_summary(lec_p, "## Overview\n- Bullet 1\n", course="REL321", model="qwen2.5:7b")
    assert written_p == expected_sum and os.path.isfile(written_p)
    cached = va.read_cached_summary(lec_p)
    assert cached is not None and cached[0] == expected_sum and cached[2] is True
    with open(lec_p, "a") as f:
        f.write("\nTranscript addendum invalidating summary cache.\n")
    cached_stale = va.read_cached_summary(lec_p)
    assert cached_stale is not None and cached_stale[2] is False

    import sqlite3
    todo_db = os.path.join(tmp, "todos.db")
    conn = sqlite3.connect(todo_db)
    conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, tag TEXT, completed INTEGER, due_epoch INTEGER, has_time INTEGER, parent_id INTEGER)")
    conn.execute("CREATE TABLE canvas_links (id INTEGER PRIMARY KEY, task_id INTEGER, slug TEXT)")
    conn.execute("INSERT INTO tasks VALUES (1, 'M5 Reflection', 'REL321', 1, 1700000000, 0, NULL)")
    conn.execute("INSERT INTO canvas_links VALUES (1, 1, 'm5-reflection')")
    conn.execute("INSERT INTO tasks VALUES (2, 'Final Paper', 'REL321', 0, 1800000000, 0, NULL)")
    conn.commit()
    conn.close()
    prog = va.load_course_progress("REL321", db_path=todo_db)
    assert len(prog["completed_tasks"]) == 1 and prog["completed_tasks"][0]["title"] == "M5 Reflection"
    assert len(prog["upcoming_tasks"]) == 1 and prog["upcoming_tasks"][0]["title"] == "Final Paper"
    assert prog["completed_slugs"] == ["m5-reflection"]
    assert va.load_all_completed_slugs(db_path=todo_db) == ["m5-reflection"]
    q_comp = idx.select_quiz_chunks(num_questions=5, completed_slugs=[])
    assert all(ch.category != "assignment" for ch in q_comp)
PY
  then
    ok "vault-ask auto-scoping, chunking, map-reduce, RRF, num_ctx, summary cache & progress"
  else
    bad "vault-ask auto-scoping, chunking, map-reduce, RRF, num_ctx, summary cache & progress"
  fi
else
  skip "vault-ask unit checks" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== vault-ai ChatStore & Markdown renderer =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT/bin/vault-ai" <<'PY' >/dev/null 2>&1
import importlib.machinery, importlib.util, os, sys, tempfile

vai_path = sys.argv[1]
loader = importlib.machinery.SourceFileLoader("vai_test", vai_path)
spec = importlib.util.spec_from_loader("vai_test", loader)
vai = importlib.util.module_from_spec(spec)
loader.exec_module(vai)

with tempfile.TemporaryDirectory() as tmp:
    db_p = os.path.join(tmp, "chats.db")
    classes = os.path.join(tmp, "vault", "Classes")
    concepts = os.path.join(tmp, "vault", "Concepts")
    store = vai.ChatStore(db_p)

    sid1 = store.create_session(title="Lecture 7c Review", course="REL321", focus_file="", model="qwen2.5:7b")
    sid2 = store.create_session(title="Unrelated Thread", course="CSE310", focus_file="", model="qwen2.5:7b")
    store.add_message(sid1, "user", "What is this lecture about?")
    store.add_message(sid1, "assistant", "**Main point:** pop culture `critique`.", sources=[{"file": "Notes/lecture 7c.txt", "score": 1.0}], model="qwen2.5:7b")
    store.rename_session(sid1, "REL321 7c Deep Dive")
    pinned = store.toggle_pin(sid1)
    assert pinned is True

    listed = store.list_sessions("Deep Dive")
    assert len(listed) == 1 and listed[0]["id"] == sid1 and listed[0]["pinned"] == 1
    msgs = store.get_messages(sid1)
    assert len(msgs) == 2 and msgs[1]["sources"][0]["file"] == "Notes/lecture 7c.txt"

    exp_path = store.export_session_markdown(sid1, classes, concepts)
    assert os.path.isfile(exp_path) and f"{os.sep}REL321{os.sep}AI{os.sep}" in exp_path
    assert os.path.basename(exp_path) == "REL321 7c Deep Dive.md", f"got {exp_path!r}"
    with open(exp_path, "r") as f:
        exp_txt = f.read()
    assert "REL321 7c Deep Dive" in exp_txt and "pop culture" in exp_txt

    store.delete_session(sid2)
    assert store.get_session(sid2) is None
    assert store.add_message(sid2, "assistant", "Deleted session guard") == -1

    rendered = vai.render_markdown_lines("# Heading\n- bullet `code`\n```py\nx = 1\n```", 40)
    plain = "\n".join(ln for ln, _spans in rendered)
    assert "Heading" in plain and "code" in plain and "x = 1" in plain
PY
  then
    ok "vault-ai ChatStore CRUD, pin, Markdown export & renderer"
  else
    bad "vault-ai ChatStore CRUD, pin, Markdown export & renderer"
  fi
else
  skip "vault-ai unit checks" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== course & vault-ai headless curses modal, Which-Key & focus regression =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT/bin/course" "$ROOT/bin/vault-ai" <<'PY' >/dev/null 2>&1
import curses, importlib.machinery, importlib.util, os, sys, tempfile

course_path, vai_path = sys.argv[1], sys.argv[2]

def load_mod(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

course_mod = load_mod("course_tui_test", course_path)
vai_mod = load_mod("vai_tui_test", vai_path)
ui_mod = sys.modules["study_ui"]

curses.curs_set = lambda *_: 0
curses.has_colors = lambda: False
curses.color_pair = lambda *_: 0
curses.doupdate = lambda: None

class FakeStdscr:
    def __init__(self, h=28, w=110):
        self.h = h
        self.w = w
        self.keys = []
        self.last_timeout = -1
        self.is_nodelay = False

    def getmaxyx(self):
        return (self.h, self.w)

    def keypad(self, _flag):
        pass

    def timeout(self, ms):
        self.last_timeout = ms
        self.is_nodelay = (ms == 0)

    def nodelay(self, flag):
        self.is_nodelay = bool(flag)
        self.last_timeout = 0 if flag else -1

    def erase(self):
        pass

    def refresh(self):
        pass

    def move(self, _y, _x):
        pass

    def clrtoeol(self):
        pass

    def addnstr(self, y, x, text, limit, attr=0):
        if y < 0 or y >= self.h or x < 0 or x >= self.w or limit <= 0:
            raise curses.error("out of bounds")

    def get_wch(self):
        if not self.keys:
            raise curses.error("no input")
        k = self.keys.pop(0)
        if k is None:
            raise curses.error("empty")
        return k

with tempfile.TemporaryDirectory() as tmp:
    v_classes = os.path.join(tmp, "vault", "Classes")
    v_concepts = os.path.join(tmp, "vault", "Concepts")
    rel_notes = os.path.join(v_classes, "REL321", "Notes")
    os.makedirs(rel_notes, exist_ok=True)
    os.makedirs(v_concepts, exist_ok=True)
    doc_p = os.path.join(v_classes, "REL321", "Syllabus.md")
    lec_p = os.path.join(rel_notes, "lecture 7c.txt")
    with open(doc_p, "w") as f:
        f.write("# REL321 Syllabus\nCourse overview.\n")
    with open(lec_p, "w") as f:
        f.write("# Transcript: Lecture 7c\n====================\nPop culture analysis.\n")

    todo_db = os.path.join(tmp, "todos.db")
    chats_db = os.path.join(tmp, "chats.db")
    emb_db = os.path.join(tmp, "emb.db")
    ui_mod.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui_mod.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy-ui.json")

    scr = FakeStdscr(28, 110)
    ctui = course_mod.CourseTUI(scr, v_classes, todo_db)

    scr.keys = ["\x1b", "[", "I", curses.KEY_DOWN, "\n"]
    picked = ctui._pick_from_list(
        "Vault AI Scope",
        [
            ("[c] Whole Course (REL321)", "course"),
            ("[f] This File (Syllabus)", "file"),
            ("[v] Entire Vault", "vault"),
        ],
        hotkeys={"c": "course", "f": "file", "v": "vault"},
    )
    assert picked == "file", f"expected 'file', got {picked}"

    scr.keys = ["t"]
    picked2 = ctui._pick_from_list(
        "Vault AI (Syllabus)",
        [("Inline", "inline"), ("Tiled", "tiled")],
        hotkeys={"i": "inline", "t": "tiled"},
    )
    assert picked2 == "tiled"

    for dims in ((28, 112), (24, 78), (22, 54)):
        scr.h, scr.w = dims
        scr.keys = [curses.KEY_DOWN, curses.KEY_RIGHT, curses.KEY_UP, curses.KEY_LEFT, "\x1b"]
        ctui._open_which_key()
    scr.h, scr.w = 28, 110

    long_txt = "Explain how the lecture connects pop culture fandoms and religious ritual in detail"
    scr.h, scr.w = (24, 52)
    scr.keys = list(long_txt) + ["\x1b", "[", "O", " ", "tempword", "\x17", "\n"]
    typed = ctui.prompt_input(" Ask > ")
    assert typed == long_txt, f"got {typed!r}"

    scr2 = FakeStdscr(28, 110)
    vtui = vai_mod.VaultAITUI(
        stdscr=scr2,
        vault_dir=v_classes,
        concepts_dir=v_concepts,
        db_path=todo_db,
        chats_db=chats_db,
        embed_cache=emb_db,
        model="qwen2.5:7b",
        embed_model="nomic-embed-text",
        keep_alive="2m",
        initial_course="REL321",
    )
    first_sid = vtui.active_session_id

    vtui2 = vai_mod.VaultAITUI(
        stdscr=scr2,
        vault_dir=v_classes,
        concepts_dir=v_concepts,
        db_path=todo_db,
        chats_db=chats_db,
        embed_cache=emb_db,
        model="qwen2.5:7b",
        embed_model="nomic-embed-text",
        keep_alive="2m",
        initial_course="REL321",
    )
    assert vtui2.active_session_id == first_sid

    scr2.keys = [curses.KEY_DOWN, "\n"]
    vp = vtui._pick_from_list("Switch Scope", [("All Vault", "__ALL__"), ("REL321", "REL321")])
    assert vp == "REL321"

    for dims in ((28, 110), (24, 78), (22, 60)):
        scr2.h, scr2.w = dims
        scr2.keys = ["j", "l", "k", "h", "\x1b"]
        vtui._open_which_key()
    scr2.h, scr2.w = 28, 110

    vtui.streaming = True
    scr2.timeout(50)
    scr2.keys = ["\x1b", "[", "I"]
    k = vtui._read_key()
    assert k in ("__FOCUS__", "__FOCUS_IN__") and scr2.last_timeout == 50
PY
  then
    ok "course & vault-ai headless curses modals, Which-Key (1/2/3-col), long prompt & streaming focus"
  else
    bad "course & vault-ai headless curses modals, Which-Key (1/2/3-col), long prompt & streaming focus"
  fi

  if python3 -B - "$ROOT" <<'PY' >/dev/null 2>&1
import http.server
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import threading

root = sys.argv[1]
va_path = os.path.join(root, "bin/vault-ask")
loader = importlib.machinery.SourceFileLoader("vault_ask_mlx_test", va_path)
spec = importlib.util.spec_from_loader("vault_ask_mlx_test", loader)
va = importlib.util.module_from_spec(spec)
sys.modules["vault_ask_mlx_test"] = va
loader.exec_module(va)

raw_think = "<think>\nInternal scratchpad reasoning.\n</think>\nFinal grounded answer."
assert va.strip_think_blocks(raw_think) == "Final grounded answer."
tf = va._ThinkStreamFilter(allow_thinking=False)
streamed = []
for ch in ["<th", "ink>", "secret ", "reasoning", "</th", "ink>\n", "Hello ", "world!"]:
    out = tf.feed(ch)
    if out:
        streamed.append(out)
tail = tf.flush()
if tail:
    streamed.append(tail)
assert "".join(streamed) == "Hello world!", f"got {streamed!r}"

with tempfile.TemporaryDirectory() as tmp:
    os.environ["HF_HOME"] = tmp
    model_id = "mlx-community/Qwen3.5-4B-4bit"
    assert not va.is_hf_model_cached(model_id)
    os.environ["VAULT_ASK_MLX_SERVER_BIN"] = sys.executable
    st_dl = va.backend_status(cfg={"VAULT_ASK_BACKEND": "mlx", "VAULT_ASK_MLX_PORT": "19435"}, model=model_id, backend="mlx")
    assert st_dl["label"] == "[mlx: downloading model...]", f"got {st_dl}"

    snap = os.path.join(tmp, "hub", "models--mlx-community--Qwen3.5-4B-4bit", "snapshots", "rev1")
    os.makedirs(snap, exist_ok=True)
    with open(os.path.join(snap, "config.json"), "w") as f:
        f.write("{}")
    assert va.is_hf_model_cached(model_id)

captured_bodies = []

class MockMLXHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        if self.path == "/v1/models":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": "mlx-community/Qwen3.5-4B-4bit"}]}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()
    def do_POST(self):
        ln = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(ln).decode("utf-8"))
        captured_bodies.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = [
            {"choices": [{"delta": {"content": "<think>plan</think>\n"}}]},
            {"choices": [{"delta": {"content": "Grounded "}}]},
            {"choices": [{"delta": {"content": "output."}}]},
        ]
        for ev in events:
            self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockMLXHandler)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
try:
    with va.MLXSession(model="mlx-community/Qwen3.5-4B-4bit", port=port) as sess:
        tokens = []
        ans = sess.chat_stream(
            [{"role": "user", "content": "Summarize lecture"}],
            model="mlx-community/Qwen3.5-4B-4bit",
            print_tokens=False,
            enable_thinking=False,
            on_token=tokens.append,
        )
        assert ans == "Grounded output.", f"got {ans!r}"
        assert "".join(tokens) == "Grounded output.", f"tokens={tokens!r}"
        assert captured_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
        assert not sess.supports_embeddings("nonexistent-embed-xyz")
finally:
    srv.shutdown()
    srv.server_close()
PY
  then
    ok "vault-ask MLXSession SSE mock, <think> stream filtering & HF cache detection"
  else
    bad "vault-ask MLXSession SSE mock, <think> stream filtering & HF cache detection"
  fi

  if python3 -B - "$ROOT" <<'PY' >/dev/null 2>&1
import curses
import datetime
import importlib.machinery
import importlib.util
import os
import sys
import tempfile

root = sys.argv[1]
ui_path = os.path.join(root, "share/study-tui/study_ui.py")
course_path = os.path.join(root, "bin/course")
vai_path = os.path.join(root, "bin/vault-ai")

def load_mod(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod

ui_mod = load_mod("study_ui", ui_path)
course_mod = load_mod("course_tui_ui_test", course_path)
vai_mod = load_mod("vai_tui_ui_test", vai_path)

cleaned, urls = ui_mod.clean_canvas_urls("See https://canvas.asu.edu/courses/123/assignments/456 for rubric.")
assert "[Open in Canvas]" in cleaned and urls == ["https://canvas.asu.edu/courses/123/assignments/456"]
with tempfile.TemporaryDirectory() as obs_tmp:
    obs_vault = os.path.join(obs_tmp, "ejc_vault")
    os.makedirs(os.path.join(obs_vault, "Classes", "REL321", "Notes"), exist_ok=True)
    obs_doc = os.path.join(obs_vault, "Classes", "REL321", "Notes", "ritual.md")
    with open(obs_doc, "w") as f:
        f.write("# Ritual\n")
    uri = ui_mod.build_obsidian_uri(obs_doc, obs_vault)
    assert uri.startswith("obsidian://open?vault=ejc_vault&file=Classes/REL321/Notes/ritual"), f"got {uri!r}"

hr = ui_mod.HitRegistry()
hr.add(2, 0, 1, 20, "sidebar", 0)
assert hr.hit(2, 5) == ("sidebar", 0) and hr.hit(3, 5) is None

assert ui_mod.DEFAULT_THEME == "terminal", f"expected terminal default, got {ui_mod.DEFAULT_THEME!r}"
assert len(ui_mod.THEME_NAMES) == 14
pairs_seen = {}
curses.has_colors = lambda: True
curses.start_color = lambda: None
curses.use_default_colors = lambda: None
curses.init_pair = lambda idx, fg, bg: pairs_seen.__setitem__(idx, (fg, bg))
curses.color_pair = lambda idx: idx << 8
curses.mousemask = lambda _m: (0, 0)
curses.mouseinterval = lambda _ms: 0
curses.curs_set = lambda *_: 0
curses.doupdate = lambda: None

for c_count in (256, 8):
    curses.COLORS = c_count
    for tname in ui_mod.THEME_NAMES:
        pairs_seen.clear()
        chosen = ui_mod.init_theme(tname)
        assert chosen == tname
        assert ui_mod.THEME_PAIR_COUNT == len(ui_mod.PAIR_IDS), "PAIR_IDS/THEME_PAIR_COUNT drift"
        assert ui_mod.THEME_PAIR_COUNT >= 38, f"expected >=38 semantic pairs, got {ui_mod.THEME_PAIR_COUNT}"
        assert len(pairs_seen) == ui_mod.THEME_PAIR_COUNT, (
            f"{tname} ({c_count}) expected {ui_mod.THEME_PAIR_COUNT} pairs, got {len(pairs_seen)}")

class ScreenCaptureStdscr:
    def __init__(self, h=30, w=116):
        self.h = h
        self.w = w
        self.keys = []
        self.mouse_queue = []
        self.last_timeout = -1
        self.lines = {}
        self.reads = 0

    def getmaxyx(self):
        return (self.h, self.w)
    def keypad(self, _f):
        pass
    def timeout(self, ms):
        self.last_timeout = ms
    def nodelay(self, f):
        self.last_timeout = 0 if f else -1
    def erase(self):
        self.lines.clear()
    def refresh(self):
        pass
    def move(self, _y, _x):
        pass
    def addnstr(self, y, x, text, limit, attr=0):
        if y < 0 or y >= self.h or x < 0 or x >= self.w or limit <= 0:
            raise curses.error("out of bounds")
        row = self.lines.setdefault(y, [" "] * self.w)
        for i, ch in enumerate(text[:limit]):
            if x + i < self.w:
                row[x + i] = ch
    def get_wch(self):
        if self.last_timeout == 0:
            raise curses.error("nodelay empty")
        self.reads += 1
        if self.reads > 200:
            raise RuntimeError("Infinite get_wch loop in test")
        if not self.keys:
            return "q"
        return self.keys.pop(0)
    def text_at(self, y):
        return "".join(self.lines.get(y, []))

with tempfile.TemporaryDirectory() as tmp:
    os.environ["HF_HOME"] = tmp
    os.environ["VAULT_ASK_MLX_SERVER_BIN"] = sys.executable
    ui_mod.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui_mod.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy-ui.json")

    v_classes = os.path.join(tmp, "vault", "Classes")
    v_concepts = os.path.join(tmp, "vault", "Concepts")
    os.makedirs(os.path.join(v_classes, "CSE310", "Assignments"), exist_ok=True)
    os.makedirs(os.path.join(v_classes, "REL321", "Assignments"), exist_ok=True)
    os.makedirs(os.path.join(v_classes, "REL321", "Notes", "Unit 2"), exist_ok=True)
    os.makedirs(os.path.join(v_classes, "REL321", "AI"), exist_ok=True)
    os.makedirs(v_concepts, exist_ok=True)

    soon_date = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    with open(os.path.join(v_classes, "CSE310", "Assignments", "hw1.md"), "w") as f:
        f.write(f"---\ncourse: CSE310\ndue: {soon_date}\nurl: https://canvas.asu.edu/courses/1/assignments/2\n---\n# HW1\nTrees and graphs.\n")
    ritual_path = os.path.join(v_classes, "REL321", "Notes", "ritual.md")
    with open(ritual_path, "w") as f:
        f.write("# Ritual Notes\nMyth and symbol.\n")
    with open(os.path.join(v_classes, "REL321", "Notes", "Unit 2", "My Sub Note.md"), "w") as f:
        f.write("# My Sub Note\nNested subfolder note.\n")

    todo_db = os.path.join(tmp, "todos.db")
    chats_db = os.path.join(tmp, "chats.db")
    emb_db = os.path.join(tmp, "emb.db")

    scr = ScreenCaptureStdscr(30, 116)
    curses.getmouse = lambda: scr.mouse_queue.pop(0)

    ctui = course_mod.CourseTUI(scr, v_classes, todo_db)
    created_note = ctui.store.create_dated_note("REL321", "Unit 2/Thoughts on M5")
    assert created_note is not None
    assert created_note.endswith(os.path.join("Notes", "Unit 2", "Thoughts on M5.md")), f"got {created_note!r}"
    assert not os.path.basename(created_note).startswith("20"), "note filename should not start with YYYY-MM-DD"
    with open(created_note, "r") as f:
        cn_txt = f.read()
    assert f"date: {datetime.date.today().isoformat()}" in cn_txt
    ctui.store.reload()
    rel_c = next(c for c in ctui.store.courses if c["name"] == "REL321")
    assert any(n.get("subfolder") == "Unit 2" for n in rel_c["notes"]), "recursive subfolder note missing"
    mid_rows = course_mod.build_middle_rows(rel_c, ctui.expanded, "")
    assert any(r.get("kind") == "spacer" for r in mid_rows), "expected visual spacer rows in middle pane"

    assert ctui.show_preview is False, "expected show_preview=False on default launch"
    ctui.draw()
    left_kinds = [r["kind"] for r in ctui._left_rows()]
    assert left_kinds == ["due_soon", "course", "course", "action_new_course"], f"got {left_kinds}"

    scr.mouse_queue = [(0, 4, 2, 0, ui_mod.BUTTON1_CLICKED)]
    scr.keys = [
        "p",
        "3",
        "T", curses.KEY_DOWN, curses.KEY_DOWN, "\n",
        curses.KEY_MOUSE,
        "/", "r", "i", "t", "u", "\n",
        "f", "\t", "M", "y", "t", "h", "\x1b",
        "q",
    ]
    ctui.run()
    assert ctui.show_preview is True
    assert ctui.theme_name == "tokyo-night", f"expected tokyo-night, got {ctui.theme_name!r}"
    assert ctui._active_course()["name"] == "REL321"
    prefs_saved = ui_mod.load_ui_prefs()
    assert prefs_saved["theme"] == "tokyo-night" and prefs_saved["show_preview"] is True

    scr2 = ScreenCaptureStdscr(30, 116)
    curses.getmouse = lambda: scr2.mouse_queue.pop(0)
    vtui = vai_mod.VaultAITUI(
        stdscr=scr2,
        vault_dir=v_classes,
        concepts_dir=v_concepts,
        db_path=todo_db,
        chats_db=chats_db,
        embed_cache=emb_db,
        model="mlx-community/Qwen3.5-4B-4bit",
        embed_model="nomic-embed-text",
        keep_alive="2m",
        initial_course="REL321",
        initial_file=ritual_path,
        backend="mlx",
    )
    vtui.draw()
    hdr0 = scr2.text_at(0)
    assert "[mlx: downloading model...]" in hdr0, f"header missing download notice: {hdr0!r}"

    vtui.store.add_message(vtui.active_session_id, "user", "Explain ritual theory")
    vtui.store.add_message(vtui.active_session_id, "assistant", "Ritual structures sacred time.", model="mlx-community/Qwen3.5-4B-4bit")
    doc_wiki = vtui._wiki_link_for(ritual_path)
    assert doc_wiki == "[[Notes/ritual]]", f"got {doc_wiki!r}"
    ai_exp = vtui.store.export_session_markdown(
        vtui.active_session_id,
        v_classes,
        v_concepts,
        title_override="Ritual Theory Deep Dive",
        source_doc_link=doc_wiki,
    )
    assert f"{os.sep}REL321{os.sep}AI{os.sep}Ritual Theory Deep Dive.md" in ai_exp
    ai_wiki = vtui._wiki_link_for(ai_exp)
    assert ai_wiki == "[[AI/Ritual Theory Deep Dive]]", f"got {ai_wiki!r}"
    vtui._append_under_section(ritual_path, "## Linked AI Chats", f"- {ai_wiki}")
    vtui._append_under_section(ritual_path, f"## AI Notes ({datetime.date.today().isoformat()})", "### Quick Summary\n\nRitual structures sacred time.")
    with open(ritual_path, "r") as f:
        rit_after = f.read()
    assert "## Linked AI Chats" in rit_after and "[[AI/Ritual Theory Deep Dive]]" in rit_after
    assert "## AI Notes (" in rit_after and "Ritual structures sacred time." in rit_after

    scr2.mouse_queue = [(0, 50, 10, 0, ui_mod.BUTTON4_PRESSED)]
    scr2.keys = ["t", "1", "3", "2", curses.KEY_MOUSE, "O", "q"]
    before_think = vtui.thinking_mode
    vtui.run()
    assert vtui.thinking_mode != before_think
    assert vtui.pane == 1
    assert "obsidian://open?" in vtui.status_msg, f"expected Obsidian URI status, got {vtui.status_msg!r}"
PY
  then
    ok "study_ui 14 themes (256/8-color), Telescope, Subfolders, AI/ link+append & Obsidian URI"
  else
    bad "study_ui 14 themes (256/8-color), Telescope, Subfolders, AI/ link+append & Obsidian URI"
  fi
else
  skip "course & vault-ai curses UI checks" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== TUI invariants: surfaces, overlays, Esc, append, titles, opener =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY' >/dev/null 2>&1
import curses
import importlib.machinery
import importlib.util
import os
import sys
import tempfile

root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "tests"))
import tui_probe

tui_probe.stub_curses(256)


def load_mod(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


ui_mod = load_mod("study_ui", os.path.join(root, "share/study-tui/study_ui.py"))
course_mod = load_mod("course_inv_test", os.path.join(root, "bin/course"))
vai_mod = load_mod("vault_ai_inv_test", os.path.join(root, "bin/vault-ai"))

for theme in ui_mod.THEME_NAMES:
    spec = ui_mod.THEME_SPECS[theme]
    for surface in ui_mod.SURFACES:
        for role in ui_mod.ROLES:
            fg, bg = ui_mod.pair_spec(theme, True)[(surface, role)]
            assert bg == spec["bg"][surface], (theme, surface, role, fg, bg)
            assert fg == spec["fg"][role], (theme, surface, role, fg, bg)
assert ui_mod.pair_spec("terminal", False)[("panel", "text")][1] == -1

assert int(os.environ.get("ESCDELAY", "1000")) <= 50, os.environ.get("ESCDELAY")
scr = tui_probe.RecordingScreen(34, 120)
scr.keys = ["\x1b"]
assert ui_mod.read_key(scr) == "\x1b"
assert scr.last_timeout == -1

for dims in ((40, 130), (30, 110), (24, 90), (22, 70), (16, 54)):
    lay = ui_mod._which_key_layout(dims[0], dims[1], (("A", (("a", "x", "a"),)),))
    assert 1 <= lay["y0"], (dims, lay)
    assert lay["bottom"] <= dims[0] - 3, (dims, lay)
    assert lay["box_h"] >= 3

scr = tui_probe.RecordingScreen(34, 120)
h, w = scr.h, scr.w


def _bg():
    for y in range(h):
        ui_mod.safe_addnstr(scr, y, 0, "B" * (w - 1), w - 1, 0)


scr.keys = ["\x1b"]
ui_mod.which_key_loop(
    scr,
    (("Open", (("Enter", "Open default", "a"), ("o", "Open here", "b"))),),
    "Which-Key · test", draw_bg=_bg, dispatch=lambda aid: None,
)
assert scr.row(h - 2).strip("B ") == "", scr.row(h - 2)
assert scr.row(h - 1).strip("B ") == "", scr.row(h - 1)

with tempfile.TemporaryDirectory() as tmp:
    doc = os.path.join(tmp, "doc.md")
    with open(doc, "w", encoding="utf-8") as f:
        f.write("# Doc\n\n## A\n\nold\n\n## B\n\nb\n")
    assert ui_mod.append_under_section(doc, "## A", "NEW-A", unique_key="NEW-A") is True
    txt = open(doc, encoding="utf-8").read()
    assert txt.index("NEW-A") < txt.index("## B"), txt
    assert ui_mod.append_under_section(doc, "## A", "NEW-A", unique_key="NEW-A") is False

with tempfile.TemporaryDirectory() as tmp:
    scene = tui_probe.Scene.make_vault(tmp)
    classes = scene["classes"]
    ui_mod.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui_mod.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy.json")
    scr = tui_probe.RecordingScreen(34, 120)
    curses.getmouse = lambda: scr.mouse_queue.pop(0)
    ctui = course_mod.CourseTUI(scr, classes, os.path.join(tmp, "todos.db"))
    note = ctui.store.create_dated_note("REL321", "Unit 2/Thoughts: M5")
    assert note and not os.path.basename(note).startswith("20"), note
    head = open(note, encoding="utf-8").read()
    assert 'title: "Thoughts: M5"' in head, head
    ctui.store.reload()
    rel = next(c for c in ctui.store.courses if c["name"] == "REL321")
    assert any(n.get("subfolder") == "Unit 2" for n in rel["notes"])
    rows = course_mod.build_middle_rows(rel, ctui.expanded, "", {})
    folders = [r for r in rows if r.get("kind") == "folder"]
    assert folders and folders[0]["open"] is True
    assert any(r.get("folder_depth") == 0 for r in rows if r.get("kind") == "course_note")
    collapsed = course_mod.build_middle_rows(rel, ctui.expanded, "", {"Unit 2": False})
    assert any(r.get("kind") == "folder" and not r["open"] for r in collapsed)
    assert not any(r.get("folder_depth") == 0 for r in collapsed if r.get("kind") == "course_note")

    new_path, err = ctui.store.rename_note(note, "Unit 2/Renamed Note")
    assert new_path and os.path.basename(new_path) == "Renamed Note.md", err
    body = open(new_path, encoding="utf-8").read()
    assert "title: Renamed Note" in body and "# Renamed Note" in body, body

    scr.clear_cells()
    scr.keys = ["\x1b"]
    ctui._open_telescope("files")
    assert "Whole Vault" in scr.text(), scr.text()[:400]

with tempfile.TemporaryDirectory() as tmp:
    classes = os.path.join(tmp, "vault", "Classes")
    notes = os.path.join(classes, "REL321", "Notes")
    assigns = os.path.join(classes, "REL321", "Assignments")
    os.makedirs(notes, exist_ok=True)
    os.makedirs(assigns, exist_ok=True)
    old = os.path.join(notes, "2026-01-01-old idea.md")
    with open(old, "w", encoding="utf-8") as f:
        f.write("---\ntitle: old idea\n---\n\n# old idea\n")
    link_doc = os.path.join(assigns, "task.md")
    with open(link_doc, "w", encoding="utf-8") as f:
        f.write("See [[Notes/2026-01-01-old idea]] for context.\n")
    store = course_mod.CourseStore(vault_dir=classes, db_path=os.path.join(tmp, "todos.db"))
    report = store.migrate_note_titles(apply=False)
    assert len(report) == 1 and os.path.exists(old), report
    report = store.migrate_note_titles(apply=True)
    new = os.path.join(notes, "Old idea.md")
    assert os.path.exists(new) and not os.path.exists(old), report
    assert "[[Notes/Old idea]]" in open(link_doc, encoding="utf-8").read()

vn = ui_mod.VimNav(half=5)
assert vn.feed(curses.KEY_DOWN) == "down" and vn.feed(curses.KEY_UP) == "up"
assert vn.feed(curses.KEY_HOME) == "top" and vn.feed(curses.KEY_END) == "bottom"
assert vn.feed("j") is None and vn.feed("k") is None and vn.feed("g") is None
assert vn.feed("G") is None and vn.feed("h") is None and vn.feed("l") is None
assert vn.feed("\x04") == "half_down" and vn.feed("\x15") == "half_up"
assert vn.feed("\x06") == "page_down" and vn.feed("\x02") == "page_up"
assert vn.feed("x") is None
assert vn.feed_vim("h") == "left" and vn.feed_vim("l") == "right"
assert vn.feed_vim("j") == "down" and vn.feed_vim("k") == "up"
assert vn.feed_vim("g") == "top" and vn.feed_vim("G") == "bottom"
assert vn.feed_vim(curses.KEY_DOWN) == "down"
assert ui_mod.nav_delta("half_down", 5) == 5
assert ui_mod.nav_delta("page_up", 5, 10) == -10

scr = tui_probe.RecordingScreen(34, 120)
BG = "b"


def _bg2():
    for y in range(scr.h):
        ui_mod.safe_addnstr(scr, y, 0, BG * (scr.w - 1), scr.w - 1, 0)


scr.keys = ["\x1b"]
ui_mod.which_key_loop(
    scr,
    (("One", (("a", "Alpha", "a"), ("b", "Beta", "b"))),
     ("Two", (("c", "Gamma", "c"),)),
     ("Three", (("d", "Delta", "d"), ("e", "Epsilon", "e")))),
    "Which-Key · test", draw_bg=_bg2, dispatch=lambda aid: None,
)
top = next((y for y in range(scr.h) if "Which-Key" in scr.row(y)), -1)
assert top > 0, "sheet not drawn"
assert scr.row(top).startswith("╭") and scr.row(top).rstrip().endswith("╮")
assert len(scr.row(top)) == scr.w, "Which-Key should be full-bleed, not a centered card"
for y in range(top):
    assert set(scr.row(y)) <= {BG}, f"background above the sheet was repainted at row {y}: {scr.row(y)!r}"
for y in range(top, scr.h - 2):
    for x in range(0, scr.w - 1):
        assert scr.cp_at(y, x) != 0, f"transparent hole inside the sheet at {(y, x)}"
assert scr.row(scr.h - 2).strip(BG + " ") == ""
assert scr.row(scr.h - 1).strip(BG + " ") == ""

scr = tui_probe.RecordingScreen(34, 120)
for ch, want in (("\n", False), ("n", False), ("\x1b", False), ("y", True), ("Y", True)):
    scr.keys = [ch]
    assert ui_mod.confirm_loop(scr, "Delete?", "gone forever") is want, ch

with tempfile.TemporaryDirectory() as tmp:
    scene = tui_probe.Scene.make_vault(tmp)
    ui_mod.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui_mod.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy.json")
    scr = tui_probe.RecordingScreen(34, 120)
    ct = course_mod.CourseTUI(scr, scene["classes"], os.path.join(tmp, "todos.db"))
    assert (ct.pane, ct.course_idx, ct.show_preview) == (0, 0, False), "cold start must be courses + due soon, no preview"
    assert ct._visible_panes(120) == [0, 1]
    assert ct._visible_panes(90) == [0, 1]
    ct.pane = 1
    assert ct._visible_panes(90) == [0, 1], "narrow: classes + items while preview is closed"
    ct._toggle_preview(True)
    assert ct._visible_panes(90) == [1, 2], "narrow: items + preview once the preview is open"
    ct._toggle_sidebar()
    assert ct.show_sidebar is False and ct._visible_panes(120) == [1, 2]
    ct._toggle_sidebar()
    assert ct._visible_panes(120) == [0, 1, 2]
    ct._toggle_zen()
    assert ct.zen is True and ct._visible_panes(120) == [0, 2]
    ct._toggle_zen()
    assert ct.zen is False and ct._visible_panes(120) == [0, 1, 2]
    ct.pane = 0
    ct.course_idx = 0
    scopes, start = ct._telescope_scopes()
    assert scopes[start] == "vault", (scopes, start)
    ct.course_idx = 1
    ct.pane = 1
    scopes, start = ct._telescope_scopes()
    assert scopes[start] == "course", (scopes, start)
    rel_idx = next(i for i, c in enumerate(ct.store.courses) if c["name"] == "REL321")
    ct.course_idx = rel_idx + 1
    ct._reset_course_state()
    ct.pane = 2
    scopes, start = ct._telescope_scopes()
    assert scopes[start] == "file", (scopes, start)
    scr.clear_cells()
    scr.keys = ["\x1b"]
    ct._open_telescope("files")
    rows = [scr.row(y) for y in range(scr.h)]
    tel_y = next(y for y, r in enumerate(rows) if "Telescope" in r)
    assert rows[tel_y].startswith("╭") and len(rows[tel_y]) == scr.w, "Telescope should be full-bleed"
    assert rows[scr.h - 3].startswith("╰"), "sheet bottom must sit above the chrome bars"
    assert "Quit" in rows[scr.h - 2], "hint bar must survive the sheet"
    assert rows[scr.h - 1].startswith("▌"), "status strip must survive the sheet"
    scr.keys = [curses.KEY_DOWN, curses.KEY_RIGHT, curses.KEY_DOWN, curses.KEY_END,
                "g", "\x04", "\x15", "\x06", "\x02",
                curses.KEY_RIGHT, curses.KEY_LEFT, "b", "b", "z", "z",
                "1", "2", "3", "\x1b", "q"]
    ct.run()

with tempfile.TemporaryDirectory() as tmp:
    p = os.path.join(tmp, "ui.json")
    ui_mod.save_ui_prefs({"show_sidebar": False, "show_left": False, "show_right": True}, path=p)
    got = ui_mod.load_ui_prefs(path=p)
    assert got["show_sidebar"] is False and got["show_left"] is False and got["show_right"] is True

os.environ["STUDY_DESK_NO_PROBE"] = "1"
try:
    with tempfile.TemporaryDirectory() as tmp:
        scene = tui_probe.Scene.make_vault(tmp)
        ui_mod.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
        ui_mod.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy.json")
        scr = tui_probe.RecordingScreen(34, 120)
        vt = vai_mod.VaultAITUI(
            stdscr=scr, vault_dir=scene["classes"], concepts_dir=scene["concepts"],
            db_path=os.path.join(tmp, "todos.db"), chats_db=os.path.join(tmp, "chats.db"),
            embed_cache=os.path.join(tmp, "emb.db"), model="test", embed_model="e",
            keep_alive="5m", force_new=True,
        )
        vt.draw()
        assert "Ask" in scr.text(), "composer box should always be visible"
        vt._new_chat()
        target = vt.active_session_id
        scr.keys = ["\n"]
        vt._dispatch_action("delete_chat")
        assert vt.store.get_session(target) is not None, "Enter must not delete a chat"
        scr.keys = ["y"]
        vt._dispatch_action("delete_chat")
        assert vt.store.get_session(target) is None, "y should delete the chat"
        scr.keys = [curses.KEY_DOWN, curses.KEY_UP, curses.KEY_END, "g",
                    "\x04", "\x15", "\x06", "\x02",
                    "b", "v", "b", "v", "i", "h", "i", "\x1b", "q"]
        vt.run()
        assert vt.composer_text == "hi" and vt.composing is False
        assert vt.show_left is True and vt.show_right is True
finally:
    os.environ.pop("STUDY_DESK_NO_PROBE", None)
PY
  then
    ok "TUI invariants: sheets, vim, cold start, panes, confirm, composer, migration, opener"
  else
    bad "TUI invariants: sheets, vim, cold start, panes, confirm, composer, migration, opener"
  fi
else
  skip "TUI invariants" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Study Desk: pane focus, Telescope text entry, linked quick note =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY'
import importlib.util
import os
import sys
import tempfile

root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "share/study-tui"))
sys.path.insert(0, os.path.join(root, "tests"))
import tui_probe

tui_probe.stub_curses()
import curses
import study_ui as ui


def _load(name, path):
    from importlib.machinery import SourceFileLoader

    spec = importlib.util.spec_from_file_location(name, path, loader=SourceFileLoader(name, path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


course_mod = _load("course_mod", os.path.join(root, "bin/course"))


class RefreshProbe(tui_probe.RecordingScreen):
    def __init__(self, h, w):
        super().__init__(h, w)
        self.snaps = []

    def refresh(self):
        self.snaps.append(dict(self.cells))


with tempfile.TemporaryDirectory() as tmp:
    scene = tui_probe.Scene.make_vault(tmp)
    ui.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy.json")
    scr = RefreshProbe(34, 120)
    curses.getmouse = lambda: scr.mouse_queue.pop(0)
    ct = course_mod.CourseTUI(scr, scene["classes"], os.path.join(tmp, "todos.db"))

    ct.pane = 1
    ct.show_preview = True
    assert ct._visible_panes(120) == [0, 1, 2], ct._visible_panes(120)
    ct._focus_pane(0)
    assert ct._visible_panes(120) == [0, 1], "focus on the course list must hide pane 3"
    ct._focus_pane(1)
    assert ct._visible_panes(120) == [0, 1, 2], "pane 3 must return with the item pane"

    opened = []
    ct._open_path = lambda *a, **k: opened.append(a)
    ct.pane = 1
    scr.keys = ["g", "j", "k", "o", "\x1b"]
    ct._open_telescope("grep")
    rows = [scr.row(y) for y in range(scr.h)]
    assert any("> gjko" in r for r in rows), rows[10:16]
    assert opened == [], "typing 'g/j/k/o' must not open or navigate in Telescope"
    top = next(y for y, r in enumerate(rows) if "Telescope" in r)
    seen = False
    for idx, snap in enumerate(scr.snaps):
        snap_rows = ["".join(snap.get((y, x), (" ", 0))[0] for x in range(scr.w)) for y in range(scr.h)]
        if any("Telescope" in r for r in snap_rows):
            seen = True
        elif seen:
            raise AssertionError(f"refresh {idx} repainted the page without the sheet (flash)")
    for y in range(top, scr.h - 2):
        for x in range(scr.w):
            assert scr.cp_at(y, x) != 0, f"transparent hole at {(y, x)}"

    names = [r["course"]["name"] for r in ct._left_rows() if r.get("kind") == "course"]
    ct.course_idx = names.index("REL321") + 1
    ct._reset_course_state()
    ct.pane = 1
    rows = ct._middle_rows()
    selectable = [i for i, r in enumerate(rows) if ct._is_selectable(r)]
    assert selectable, "fixture must have selectable middle rows"
    ct.item_idx = selectable[0]
    scr.keys = ["j", "j", "q"]
    ct.run()
    assert ct.item_idx > selectable[0], f"idle 'j' must move down (item_idx={ct.item_idx})"
    scr.keys = ["G", "q"]
    ct.run()
    assert ct.item_idx == selectable[-1], f"idle 'G' must reach the bottom (item_idx={ct.item_idx})"
    scr.keys = ["g", "q"]
    ct.run()
    assert ct.item_idx == selectable[0], f"idle 'g' must jump to the top (item_idx={ct.item_idx})"

    names = [r["course"]["name"] for r in ct._left_rows() if r.get("kind") == "course"]
    ct.course_idx = names.index("CSE310") + 1
    ct._reset_course_state()
    ct.pane = 1
    ct.item_idx = next(i for i, r in enumerate(ct._middle_rows()) if r.get("kind") == "assignment")
    assign = ct._selected_middle_item()
    ct.prompt_input = lambda label, initial="": initial
    opened.clear()
    ct._create_dated_note()
    note = os.path.join(scene["classes"], "CSE310", "Notes", "HW1.md")
    assert os.path.isfile(note), os.listdir(os.path.join(scene["classes"], "CSE310"))
    assert "[[Notes/HW1]]" in open(assign["path"], encoding="utf-8").read()
    assert "[[Assignments/hw1]]" in open(note, encoding="utf-8").read()
    assert opened and opened[0][0] == note, opened
    assert ct._selected_middle_item().get("path") == note
PY
  then
    ok "Study Desk: pane focus, Telescope text entry/no-flash, linked quick note"
  else
    bad "Study Desk: pane focus, Telescope text entry/no-flash, linked quick note"
  fi
else
  skip "Study Desk quick note" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Home screen, Settings auto-detect/persistence, sections, read-only & summary banner =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY' >/dev/null 2>&1
import curses
import importlib.util
import os
import sys
import tempfile

root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "share/study-tui"))
sys.path.insert(0, os.path.join(root, "tests"))
import tui_probe

tui_probe.stub_curses(256)
import study_ui as ui


def _load(name, path):
    from importlib.machinery import SourceFileLoader

    spec = importlib.util.spec_from_file_location(name, path, loader=SourceFileLoader(name, path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


course_mod = _load("course_home_test", os.path.join(root, "bin/course"))


def _section_items(rows, key):
    out = []
    inside = False
    for row in rows:
        if row.get("kind") == "section_toggle":
            inside = row.get("section") == key
            continue
        if inside:
            out.append(row)
    return out


with tempfile.TemporaryDirectory() as tmp:
    scene = tui_probe.Scene.make_vault(tmp)
    ui.DEFAULT_UI_PREFS_PATH = os.path.join(tmp, "ui.json")
    ui.LEGACY_UI_PREFS_PATH = os.path.join(tmp, "legacy.json")
    ui.detect_vault_dir = lambda: scene["classes"]
    ui.detect_todos_db = lambda: os.path.join(tmp, "todos.db")
    ui.detect_ai_models = lambda include_ollama=True: [
        {"label": "test-model", "value": "test-model", "source": "huggingface"}
    ]

    scr = tui_probe.RecordingScreen(34, 120)
    ct = course_mod.CourseTUI(scr, scene["classes"], os.path.join(tmp, "todos.db"))
    ct.show_home = True
    ct.draw_home()
    home_txt = "\n".join(scr.row(y) for y in range(scr.h))
    assert "STUDY DESK · Home" in home_txt
    for needle in ("[Enter] Open Study Desk", "[s] Settings", "[t] Theme",
                   "[a] Vault AI", "[u] Upload", "Top 3 Active / Upcoming Courses"):
        assert needle in home_txt, needle
    assert "REL321" in home_txt and "CSE310" in home_txt
    # The banner must be clean printable block art: no U+FFFD (replacement
    # diamonds), zero double-width EAW=W glyphs in UI strings, and sanitize_curses_term().
    art_joined = "".join(course_mod.CourseTUI.HOME_ART)
    assert "\ufffd" not in art_joined
    assert all(ch.isprintable() for line in course_mod.CourseTUI.HOME_ART for ch in line)
    import unicodedata
    for ui_rel in ("share/study-tui/study_ui.py", "bin/course"):
        ui_src = open(os.path.join(root, ui_rel), encoding="utf-8").read()
        wide = [ch for ch in ui_src if ord(ch) > 127 and unicodedata.east_asian_width(ch) in ("W", "F")]
        assert not wide, f"{ui_rel} must not contain East_Asian_Width W/F chars: {set(wide)}"
    orig_term = os.environ.get("TERM")
    try:
        if sys.platform == "darwin" and tuple(getattr(curses, "ncurses_version", (9, 9))[:2]) < (6, 2):
            os.environ["TERM"] = "xterm-ghostty"
            assert ui.sanitize_curses_term() == "xterm-256color"
            assert os.environ.get("TERM") == "xterm-256color"
    finally:
        if orig_term is None:
            os.environ.pop("TERM", None)
        else:
            os.environ["TERM"] = orig_term
    # Ghostty Quick Terminal is ~52% height: every action and all Top 3
    # courses must remain visible without scrolling.
    for short_h in (14, 18, 22, 25):
        short = tui_probe.RecordingScreen(short_h, 120)
        short_ct = course_mod.CourseTUI(short, scene["classes"], os.path.join(tmp, "todos.db"))
        short_ct.show_home = True
        short_ct.draw_home()
        short_txt = "\n".join(short.row(y) for y in range(short.h))
        for needle in ("[Enter] Open Study Desk", "[s] Settings", "[t] Theme",
                       "[a] Vault AI", "[u] Upload", "Top 3 Active / Upcoming Courses"):
            assert needle in short_txt, (short_h, needle)
        assert "REL321" in short_txt and "CSE310" in short_txt, short_h
    ct.home_idx = 5
    ct._dispatch_home_row()
    assert ct.show_home is False and ct.pane == 1
    assert ct._active_course()["name"] == "CSE310"
    ct.show_home = False
    scr.keys = ["H", "q"]
    ct.run()
    assert ct.show_home is True, "H must return to the Home screen"

    prefs_path = os.path.join(tmp, "settings.json")
    cfg_path = os.path.join(tmp, "config.env")
    prefs = ui.load_ui_prefs(path=prefs_path)
    prefs["vault_dir"] = "/manually/chosen/Classes"
    saved = []

    def _save(state):
        saved.append(dict(state))
        ui.save_ui_prefs(state, path=prefs_path)
        ui.sync_config_env(state, cfg_path)

    scr2 = tui_probe.RecordingScreen(34, 120)
    scr2.keys = [curses.KEY_DOWN, "a", "\x1b"]
    ui.settings_loop(scr2, prefs, draw_bg=lambda: None, on_save=_save)
    assert saved, "settings_loop must persist changes"
    assert saved[-1]["todos_db"] == os.path.join(tmp, "todos.db")
    assert saved[-1]["vault_dir"] == "/manually/chosen/Classes", "auto-detect must be per-field"
    reloaded = ui.load_ui_prefs(path=prefs_path)
    assert reloaded["todos_db"] == os.path.join(tmp, "todos.db")
    assert reloaded["vault_dir"] == "/manually/chosen/Classes"
    cfg_txt = open(cfg_path, encoding="utf-8").read()
    assert "TODO_DB_PATH=" in cfg_txt and "STUDY_DESK_VAULT_DIR=" in cfg_txt
    assert (os.stat(cfg_path).st_mode & 0o777) == 0o600

    scr3 = tui_probe.RecordingScreen(34, 120)
    scr3.keys = [curses.KEY_DOWN, curses.KEY_DOWN, "a", "\x1b"]
    ui.settings_loop(scr3, prefs, draw_bg=lambda: None, on_save=_save)
    assert saved[-1]["ai_model"] == "test-model"
    assert "VAULT_ASK_MODEL=test-model" in open(cfg_path, encoding="utf-8").read()

    rel = next(c for c in ct.store.courses if c["name"] == "REL321")
    rows = course_mod.build_middle_rows(rel, dict(ct.expanded), "")
    sections = [r["section"] for r in rows if r.get("kind") == "section_toggle"]
    assert sections == ["docs", "assignments", "exams", "notes", "transcripts", "ai_chats"], sections
    labels = [r["label"] for r in rows if r.get("kind") == "section_toggle"]
    assert labels == [
        "Course Docs", "Assignments & Homework", "Tests & Quizzes",
        "Notes", "Transcripts", "AI Chats",
    ], labels
    with_other = dict(rel, assignments=list(rel.get("assignments", [])) + [
        {"kind": "assignment", "category": "other", "course": "REL321", "title": "Peer Feedback Form", "completed": False}
    ])
    other_rows = course_mod.build_middle_rows(with_other, dict(ct.expanded), "")
    assert [r["section"] for r in other_rows if r.get("kind") == "section_toggle"] == [
        "docs", "assignments", "exams", "other", "notes", "transcripts", "ai_chats"
    ]
    assert any(r.get("title") == "Peer Feedback Form" for r in _section_items(other_rows, "other"))
    for row in rows:
        name = (row.get("display_name") or row.get("filename") or "").lower()
        assert "-summary" not in name and ".ai/" not in name, name
    notes_rows = [r for r in _section_items(rows, "notes") if r.get("kind") == "course_note"]
    transcript_rows = [r for r in _section_items(rows, "transcripts") if r.get("kind") == "course_note"]
    assert notes_rows and all(not r.get("is_transcript") for r in notes_rows)
    assert transcript_rows and all(r.get("is_transcript") for r in transcript_rows)
    collapsed = dict(ct.expanded)
    collapsed["notes"] = False
    rows_collapsed = course_mod.build_middle_rows(rel, collapsed, "")
    assert not [r for r in _section_items(rows_collapsed, "notes") if r.get("kind") == "course_note"]

    assert ct._is_editable_path(scene["ritual"]) is True
    assert ct._is_editable_path(scene["ai_chat"]) is True
    assert ct._is_editable_path(scene["syllabus"]) is False
    assert ct._is_editable_path(scene["transcript"]) is False
    assert ct._readonly_guard(scene["syllabus"]) is True
    os.chmod(scene["syllabus"], 0o444)
    ct._open_path(scene["syllabus"], 1, "tile")
    assert ct.status_msg.startswith("[read-only]"), ct.status_msg
    assert ct._readonly_guard(scene["syllabus"], force_edit=True) is False
    ct._open_path(scene["syllabus"], 1, "inline", force_edit=True)
    assert "[read-only]" not in ct.status_msg, ct.status_msg
    assert "os.chmod(syl_path, 0o444)" in open(
        os.path.join(root, "bin/canvas-sync"), encoding="utf-8"
    ).read()
    cs_mod = _load("canvas_sync_chmod_test", os.path.join(root, "bin/canvas-sync"))
    chmod_classes = os.path.join(tmp, "chmod-vault", "Classes")
    os.makedirs(os.path.join(chmod_classes, "REL321", "Files"))
    syl_src = os.path.join(tmp, "imported-syllabus.md")
    with open(syl_src, "w", encoding="utf-8") as f:
        f.write("# Imported Syllabus\n\nFinalized policy.\n")
    assert cs_mod.import_syllabus("REL321", syl_src, chmod_classes) == 0
    assert (os.stat(os.path.join(chmod_classes, "REL321", "Syllabus.md")).st_mode & 0o777) == 0o444

    imported_src = os.path.join(tmp, "Imported Note.md")
    with open(imported_src, "w", encoding="utf-8") as f:
        f.write("# Imported Note\n\nBody from disk.\n")
    orig_path_picker = ui.path_picker_loop
    orig_confirm = ui.confirm_loop
    try:
        ui.path_picker_loop = lambda *a, **k: imported_src
        ui.confirm_loop = lambda *a, **k: False
        ct._pick_from_list = lambda title, options, hotkeys=None: (
            "REL321" if "Course" in title else "note")
        ct._run_upload_import()
    finally:
        ui.path_picker_loop = orig_path_picker
        ui.confirm_loop = orig_confirm
    imported_note = os.path.join(scene["classes"], "REL321", "Notes", "Imported Note.md")
    assert os.path.isfile(imported_note), os.listdir(os.path.join(scene["classes"], "REL321", "Notes"))
    imported_txt = open(imported_note, encoding="utf-8").read()
    assert "course: REL321" in imported_txt and "Body from disk." in imported_txt

    ct.show_home = False
    rel_idx = next(i for i, c in enumerate(ct.store.courses) if c["name"] == "REL321")
    ct.course_idx = rel_idx + 1
    ct.pane = 2
    ct.show_preview = True
    ct._reset_course_state()
    assert ct._selected_middle_item()["path"] == scene["syllabus"]
    before_source = open(scene["syllabus"], encoding="utf-8").read()
    ct.draw()
    banner_txt = "\n".join(scr.row(y) for y in range(scr.h))
    assert "AI Summary" in banner_txt
    assert "Policy one" in banner_txt and "Policy three" in banner_txt
    assert "Policy four" not in banner_txt and "Policy five" not in banner_txt, "collapsed banner must show only ~4 lines"
    assert "e:expand" in banner_txt and "Y:open in Obsidian" in banner_txt
    ct.summary_expanded = True
    scr.clear_cells()
    ct.draw()
    expanded_txt = "\n".join(scr.row(y) for y in range(scr.h))
    assert "Policy five" in expanded_txt and "e:collapse" in expanded_txt
    assert open(scene["syllabus"], encoding="utf-8").read() == before_source, "source must stay untouched"
    assert ct._item_summary(ct._selected_middle_item())[0] == scene["summary_syllabus"]
    # AI summary banner & draw_box must use callout/overlay surfaces with clean light borders
    assert "╭─" in banner_txt and "╰─" in banner_txt, "summary banner must have flush rounded borders"
    assert "callout" in ui.SURFACES and ui.THEME_PAIR_COUNT == 45

    # Progressive disclosure & pagination in class window
    import time
    now = time.time()
    many_course = {
        "name": "CS999",
        "docs": [],
        "exams": [{"kind": "exam", "category": "exam", "course": "CS999", "title": f"Quiz {i}", "completed": False, "due_epoch": now + i * 86400} for i in range(1, 5)],
        "assignments": [{"kind": "assignment", "category": "assignment", "course": "CS999", "title": f"HW {i}", "completed": i > 6, "due_epoch": now + i * 86400} for i in range(1, 13)],
        "notes": [{"kind": "course_note", "course": "CS999", "title": f"Note {i}", "display_name": f"Note {i}", "filename": f"Note {i}.md", "subfolder": ""} for i in range(1, 9)],
        "transcripts": [],
        "ai_chats": [],
        "has_syllabus": True,
    }
    p_rows = course_mod.build_middle_rows(many_course, dict(ct.expanded), "", {}, preview_limit=5, page_size=10)
    assign_shown = [r for r in _section_items(p_rows, "assignments") if r.get("kind") == "assignment"]
    assert len(assign_shown) == 5 and all(not r["completed"] for r in assign_shown), "default preview shows top 5 open assignments"
    assign_more = [r for r in _section_items(p_rows, "assignments") if r.get("kind") == "load_more"]
    assert assign_more and "12 total" in assign_more[0]["label"], assign_more
    exam_shown = [r for r in _section_items(p_rows, "exams") if r.get("kind") == "exam"]
    assert len(exam_shown) == 4, len(exam_shown)
    p_rows2 = course_mod.build_middle_rows(many_course, dict(ct.expanded), "", {}, section_limits={"assignments": 10}, preview_limit=5, page_size=10)
    assign_shown2 = [r for r in _section_items(p_rows2, "assignments") if r.get("kind") == "assignment"]
    assert len(assign_shown2) == 10, len(assign_shown2)
    notes_more = [r for r in _section_items(p_rows, "notes") if r.get("kind") == "load_more"]
    assert notes_more and "3 hidden" in notes_more[0]["label"], notes_more

    # Due Soon windows (7d/14d/30d), separated vs timeline view, pagination & AI Study Planner
    due_courses = [
        {
            "name": "BIO101",
            "exams": [
                {"kind": "exam", "course": "BIO101", "title": "Quiz 1", "completed": False, "due_epoch": now + 3 * 86400, "has_time": 0},
                {"kind": "exam", "course": "BIO101", "title": "Midterm", "completed": False, "due_epoch": now + 20 * 86400, "has_time": 0},
            ],
            "assignments": [
                {"kind": "assignment", "course": "BIO101", "title": f"Lab {i}", "completed": False, "due_epoch": now + i * 86400, "has_time": 0}
                for i in range(1, 18)
            ],
        }
    ]
    sep_7 = course_mod.build_due_soon_rows(due_courses, days_ahead=7, now_ts=now, view_mode="separated", preview_limit=15)
    sep_30 = course_mod.build_due_soon_rows(due_courses, days_ahead=30, now_ts=now, view_mode="separated", preview_limit=15, page_size=10)
    assert any(r.get("kind") == "section_toggle" and r.get("section") == "due_assignments" for r in sep_7)
    assert any(r.get("kind") == "section_toggle" and r.get("section") == "due_exams" for r in sep_7)
    assert not any(r.get("title") == "Midterm" for r in sep_7), "7d window must exclude 20d exam"
    assert any(r.get("title") == "Midterm" for r in sep_30), "30d window must include 20d exam"
    assert any(r.get("kind") == "load_more" and r.get("section") == "due_assignments" for r in sep_30)
    tl_30 = course_mod.build_due_soon_rows(due_courses, days_ahead=30, now_ts=now, view_mode="timeline", preview_limit=15)
    assert any(r.get("kind") == "header" and "This Week" in r.get("label", "") for r in tl_30)
    assert any(r.get("timeline_row") for r in tl_30)

    # Interactive Due Soon controls + AI Study Planner toggle in CourseTUI
    ct.course_idx = 0
    ct.pane = 1
    ct._set_due_window(30)
    ct._toggle_due_view()
    assert ct.due_days == 30 and ct.due_view == "timeline"
    ct._toggle_planner()
    assert ct.show_planner is True and ct.show_preview is True
    scr.clear_cells()
    ct.draw()
    planner_txt = "\n".join(scr.row(y) for y in range(scr.h))
    assert "AI Study Planner" in planner_txt and "No Deadlines" in planner_txt, planner_txt
    sample_plan = course_mod.CourseTUI._build_heuristic_plan(
        due_courses[0]["exams"] + due_courses[0]["assignments"], 30
    )
    assert "Tackle Next" in sample_plan and "Watch Out For" in sample_plan and "Suggested Study Order" in sample_plan

    # New limit settings persist and preserve existing indices 0..6
    assert [f[0] for f in ui.SETTINGS_FIELDS[:7]] == [
        "vault_dir", "todos_db", "ai_model", "open_mode", "sketchybar", "reminders", "windowing"
    ]
    prefs["class_preview_limit"] = 3
    prefs["class_page_size"] = 15
    prefs["due_preview_limit"] = 20
    ui.save_ui_prefs(prefs, path=prefs_path)
    reloaded_lim = ui.load_ui_prefs(path=prefs_path)
    assert reloaded_lim["class_preview_limit"] == 3
    assert reloaded_lim["class_page_size"] == 15
    assert reloaded_lim["due_preview_limit"] == 20
PY
  then
    ok "Home, Settings auto-detect/persistence, sections, read-only & summary banner"
  else
    bad "Home, Settings auto-detect/persistence, sections, read-only & summary banner"
  fi
else
  skip "Home/Settings" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Cross-repo link, path & dependency audit =="
if command -v python3 >/dev/null 2>&1; then
  if STUDY_DESK_REPO="$ROOT" DOTFILES_DIR="${DOTFILES_DIR:-$HOME/dotfiles}" python3 -B - "$ROOT" <<'PY'
import ast
import os
import re
import subprocess
import sys

root = os.path.realpath(sys.argv[1])
dotfiles = os.path.realpath(os.path.expanduser(os.environ.get("DOTFILES_DIR", "~/dotfiles")))
errors = []


def fail(msg):
    errors.append(msg)


def tracked(repo):
    try:
        return subprocess.check_output(["git", "-C", repo, "ls-files"], text=True).splitlines()
    except Exception:
        out = []
        for base, dirs, files in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
            for name in files:
                out.append(os.path.relpath(os.path.join(base, name), repo))
        return out


def read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


code_exts = (".py", ".sh", ".toml", ".bash")
STUDY_LITERALS = (
    (re.compile(r"(?:~|\$HOME)/\.local/share/study-tui(?!-venv)(?:/|$)"), "retired ~/.local/share/study-tui path"),
    (re.compile(r"bin/\.local/share/study-tui"), "retired bin/.local/share/study-tui path"),
    (re.compile(r"(?:~|\$HOME)/dotfiles/bin"), "retired ~/dotfiles/bin fallback"),
    (re.compile(r"/\.local/share/study-tui-venv"), "retired study-tui-venv path (legacy migration only)"),
)
DOTFILES_LITERALS = (
    (re.compile(r"(?:~|\$HOME)/\.local/share/study-tui(?!-venv)(?:/|$)"), "retired ~/.local/share/study-tui path"),
    (re.compile(r"bin/\.local/share/study-tui"), "retired bin/.local/share/study-tui path"),
    (re.compile(r"(?:~|\$HOME)/dotfiles/bin/\.local/share/study-tui"), "retired dotfiles study-tui fallback"),
)


def scan_literals(repo, patterns):
    for rel in tracked(repo):
        if not rel.endswith(code_exts) or rel.startswith("tests/"):
            continue
        path = os.path.join(repo, rel)
        if not os.path.isfile(path):
            continue
        for lineno, line in enumerate(read(path).splitlines(), 1):
            low = line.lower()
            if any(word in low for word in ("legacy", "migrat", "retired", "removed")):
                continue
            for pat, label in patterns:
                if pat.search(line):
                    fail(f"{rel}:{lineno}: {label}: {line.strip()[:140]}")


def scan_env_refs(repo, label, base, pattern):
    for rel in tracked(repo):
        if not rel.endswith(code_exts) or rel.startswith("tests/"):
            continue
        path = os.path.join(repo, rel)
        if not os.path.isfile(path):
            continue
        for lineno, line in enumerate(read(path).splitlines(), 1):
            for match in re.finditer(pattern, line):
                tail = match.group(1).rstrip(".,;:)\"'`")
                if not tail or any(ch in tail for ch in "$*{}<>"):
                    continue
                target = os.path.join(base, tail)
                if not os.path.exists(target):
                    fail(f"{rel}:{lineno}: missing {label} path: {match.group(0)}")


def check_ufffd(repo):
    for rel in tracked(repo):
        path = os.path.join(repo, rel)
        if not os.path.isfile(path):
            continue
        try:
            data = open(path, "rb").read()
        except OSError:
            continue
        if b"\xef\xbf\xbd" in data:
            fail(f"{rel}: contains U+FFFD bytes")


# 1. The checkout and every CLI wrapper must be complete and executable.
TOOLS = ("course", "vault-ai", "vault-ask", "canvas-sync", "lecturedl")
for tool in TOOLS:
    path = os.path.join(root, "bin", tool)
    if not os.path.isfile(path):
        fail(f"missing study-desk tool: bin/{tool}")
    elif not os.access(path, os.X_OK):
        fail(f"study-desk tool is not executable: bin/{tool}")
ui_path = os.path.join(root, "share", "study-tui", "study_ui.py")
if not os.path.isfile(ui_path):
    fail("missing shared UI kit: share/study-tui/study_ui.py")

# 2. No retired paths may remain in production code.
scan_literals(root, STUDY_LITERALS)
scan_env_refs(root, "dotfiles", dotfiles, r"(?:~|\$HOME)/dotfiles/([A-Za-z0-9_./-]+)")

# 3. pyproject must expose every tool, including the bash lecturedl pipeline.
pyproject = read(os.path.join(root, "pyproject.toml"))
declared = dict(re.findall(r'^([A-Za-z0-9_-]+)\s*=\s*"study_desk\.entrypoints:([A-Za-z0-9_]+)"', pyproject, re.M))
for tool in TOOLS:
    if tool not in declared:
        fail(f"pyproject.toml is missing [project.scripts] {tool}")
entrypoints = read(os.path.join(root, "study_desk", "entrypoints.py"))
for tool, func in declared.items():
    if f"def {func}(" not in entrypoints:
        fail(f"entrypoints.py is missing def {func}() for {tool}")

# 4. Runtime dependencies must be acknowledged by the installer, not assumed.
install = read(os.path.join(root, "install.sh"))
for dep in ("ffmpeg", "ffprobe", "whisper-cli", "uv", "mlx_lm.server",
            "rg", "jq", "sqlite3", "reminders-bridge", "sketchybar", "aerospace"):
    if dep not in install:
        fail(f"install.sh does not audit runtime dependency: {dep}")

# 5. Python imports in shipped tools must be stdlib (no undeclared pip package).
stdlib = getattr(sys, "stdlib_module_names", None)
if stdlib:
    for rel in [f"bin/{t}" for t in TOOLS if t != "lecturedl"] + [
            "share/study-tui/study_ui.py", "study_desk/entrypoints.py"]:
        tree = ast.parse(read(os.path.join(root, rel)), filename=rel)
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            for mod in mods:
                top = mod.split(".")[0]
                if top in ("__future__", "study_ui", "vault_ask_lib"):
                    continue
                if top not in stdlib:
                    fail(f"{rel}: non-stdlib import '{top}' is not declared in pyproject.toml")

# 6. Dotfiles must hold thin wrappers only, never a duplicated kit or stale dir.
if os.path.isdir(dotfiles):
    for tool in TOOLS:
        wrapper = os.path.join(dotfiles, "bin", ".local", "bin", tool)
        if not os.path.isfile(wrapper):
            fail(f"dotfiles thin wrapper missing: bin/.local/bin/{tool}")
            continue
        body = read(wrapper)
        if "STUDY_DESK_REPO" not in body or "exec" not in body:
            fail(f"dotfiles wrapper is not a study-desk exec wrapper: bin/.local/bin/{tool}")
    if os.path.exists(os.path.join(dotfiles, "bin", ".local", "share", "study-tui")):
        fail("dotfiles still contains bin/.local/share/study-tui")
    scan_literals(dotfiles, DOTFILES_LITERALS)
    scan_env_refs(dotfiles, "study-desk", root, r"(?:~|\$HOME)/Developer/study-desk/([A-Za-z0-9_./-]+)")

check_ufffd(root)
if os.path.isdir(dotfiles):
    check_ufffd(dotfiles)

if errors:
    for err in errors:
        print(f"      {err}", file=sys.stderr)
    sys.exit(1)
PY
  then
    ok "cross-repo links, retired paths, entrypoints & dependency audit"
  else
    bad "cross-repo links, retired paths, entrypoints & dependency audit"
  fi
else
  skip "cross-repo audit" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo ""
echo "------------------------------------------------------------"
echo "passed: $PASS   failed: $FAIL   skipped: $SKIP"
if [[ "$FAIL" -gt 0 ]]; then
  echo "Failed checks:"
  for n in "${FAILED_NAMES[@]}"; do
    echo "  - $n"
  done
  exit 1
fi
exit 0
