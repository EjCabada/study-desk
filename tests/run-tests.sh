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
  if python3 -IB - "$ROOT" <<'PY'
from pathlib import Path
import sys

package = Path(sys.argv[1]) / "study_desk"
for path in sorted(package.rglob("*.py")):
    compile(path.read_bytes(), str(path), "exec")
PY
  then
    ok "compile study_desk package recursively"
  else
    bad "compile study_desk package recursively"
  fi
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
echo "== Config parsing, tool lookup, and CLI precedence =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
from study_desk import entrypoints
from study_desk.canvas import cli as canvas
from study_desk.config.env import cfg_setting
from study_desk.integrations.tools import find_exec, gui_env, sibling_candidates

from study_desk.ask import cli as ask_cli

from study_desk.ask import runtime as ask
from study_desk.chat import cli as chat
from study_desk.course import cli as course_cli, controller as course

with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
    os.environ["HOME"] = tmp
    work = Path(tmp)
    config = work / "config.env"
    config.write_text(
        "# fixture\n\nINVALID\n = empty key\nexport EXPORTED='a=b'\n"
        "PAIRED=\"a=b\"\nMISMATCH=\"unbalanced'\nSINGLE=\"\n"
        "NESTED=\"'inner'\"\nDUP=first\nDUP=second # literal\n", encoding="utf-8",
    )
    cases = [
        ("EXPORTED", "export EXPORTED", "a=b", "a=b"),
        ("PAIRED", "PAIRED", "a=b", "a=b"),
        ("MISMATCH", "MISMATCH", "\"unbalanced'", "unbalanced"),
        ("SINGLE", "SINGLE", "\"", ""),
        ("NESTED", "NESTED", "'inner'", "inner"),
        ("DUP", "DUP", "second # literal", "second # literal"),
    ]
    with patch.object(course, "CONFIG_ENV_PATH", str(config)):
        values = course.CourseTUI._load_config_env()
        assert values == {ckey: cvalue for _, ckey, _, cvalue in cases}
    readers = (ask.load_env_config, chat.load_env_config, canvas.load_env_config)
    for read in readers:
        assert read(str(config)) == {key: val for key, _, val, _ in cases}
        assert read(str(work / "missing.env")) == {}
    with patch.object(course, "CONFIG_ENV_PATH", str(work / "missing.env")):
        assert course.CourseTUI._load_config_env() == {}
    with patch("builtins.open", side_effect=PermissionError):
        assert ask.load_env_config(str(config)) == {}
        with patch.object(course, "CONFIG_ENV_PATH", str(config)):
            assert course.CourseTUI._load_config_env() == {}
        try:
            canvas.load_env_config(str(config))
        except PermissionError:
            pass
        else:
            raise AssertionError("Canvas must propagate config read errors")

    for new, old, expected in (("new", "old", "new"), ("", "old", "old"), ("", "", "")):
        assert cfg_setting({"STUDY_DESK_VAULT_DIR": new, "COURSE_VAULT_DIR": old},
                           "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") == expected
    prefix = f"{tmp}/.local/bin:/opt/homebrew/bin"
    for path, expected in ((None, f"{prefix}:/usr/bin:/bin"), ("/usr/bin", f"{prefix}:/usr/bin"),
                           (f"{prefix}:/usr/bin", f"{prefix}:/usr/bin"),
                           (f"{prefix}-old", f"{prefix}:{prefix}-old"), ("", f"{prefix}:")):
        os.environ.pop("PATH", None)
        if path is not None:
            os.environ["PATH"] = path
        env = gui_env()
        assert env["PATH"] == expected and "OLLAMA_KEEP_ALIVE" not in env
        assert ask._gui_env("7m")["OLLAMA_KEEP_ALIVE"] == "7m"
        assert os.environ.get("PATH") == path
    with patch.dict(os.environ, {"OLLAMA_KEEP_ALIVE": "9m"}):
        assert ask._gui_env("7m")["OLLAMA_KEEP_ALIVE"] == "9m"
    siblings = sibling_candidates(str(work / "bin"), "vault-ask")
    assert siblings == (str(work / "bin/vault-ask"), str(work / ".local/bin/vault-ask"))
    for candidate in map(Path, siblings):
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.touch()
    assert find_exec(siblings) is None
    os.chmod(siblings[1], 0o700)
    assert find_exec(siblings) == siblings[1]
    os.chmod(siblings[0], 0o700)
    assert find_exec(siblings) == siblings[0]

    config.write_text(
        "export STUDY_DESK_VAULT_DIR='~/canonical-config'\nCOURSE_VAULT_DIR=~/legacy-config\n"
        "TODO_DB_PATH=~/config.db\nVAULT_ASK_MODEL=config-model\n", encoding="utf-8",
    )
    os.environ.update(COURSE_VAULT_DIR="~/legacy-env", TODO_DB_PATH="~/env.db", VAULT_ASK_MODEL="env-model")
    cli_paths = ["--vault-dir", "~/cli-vault", "--db-path", "~/cli.db"]
    cli_values = (str(work / "cli-vault"), str(work / "cli.db"))
    canonical = str(work / "canonical-config")
    legacy_env = str(work / "legacy-env")
    cfg_db = str(work / "config.db")
    env_db = str(work / "env.db")

    def selected(fields):
        return fields["vault_dir"], fields["db_path"]

    with contextlib.redirect_stdout(io.StringIO()), patch.object(
        course.ui, "DEFAULT_UI_PREFS_PATH", str(work / "ui.json")
    ), patch.object(course.ui, "LEGACY_STATE_UI_PREFS_PATH", str(work / "legacy-state.json")), patch.object(
        course.ui, "LEGACY_UI_PREFS_PATH", str(work / "legacy-ui.json")
    ):
        with patch.object(course, "CONFIG_ENV_PATH", str(config)), patch.object(course_cli, "CourseStore") as store:
            for flags, expected in (([], (legacy_env, env_db)), (cli_paths, cli_values)):
                assert course_cli.main(["--migrate-note-titles", *flags]) == 0
                assert selected(store.call_args.kwargs) == expected

        with patch.object(canvas, "archive_course", return_value=0) as archive:
            for flags, expected in (([], (canonical, cfg_db)), (cli_paths, cli_values)):
                assert canvas.main(["--archive", "CSE310", "--config", str(config), *flags]) == 0
                assert selected(archive.call_args.kwargs) == expected

        # Ask and Vault AI use a nonempty argparse DB default. An explicit empty
        # flag reaches the fallback, while omitting the flag masks it.
        for flags, ask_expected, chat_expected, model in (
            ([], (canonical, ask_cli.DEFAULT_DB_PATH), (legacy_env, chat.DEFAULT_DB_PATH), "env-model"),
            (["--db-path", ""], (canonical, cfg_db), (legacy_env, env_db), "env-model"),
            ([*cli_paths, "--model", "cli-model"], cli_values, cli_values, "cli-model"),
        ):
            with patch.object(ask_cli, "VaultIndex") as index, patch.object(
                ask_cli, "run_quiz_session", return_value=0
            ) as quiz:
                assert ask_cli.main(["--config", str(config), "--search-only", "--quiz", *flags]) == 0
                assert (index.call_args.kwargs["vault_dir"], quiz.call_args.kwargs["db_path"]) == ask_expected
                assert quiz.call_args.kwargs["model"] == model
            with patch.object(chat.sys, "stdin", SimpleNamespace(isatty=lambda: True)), patch.object(
                chat.os, "isatty", return_value=True
            ), patch.object(chat.ui, "sanitize_curses_term"), patch.object(
                chat.curses, "wrapper", side_effect=lambda run: run(None)
            ), patch.object(chat, "VaultAITUI") as tui:
                assert chat.main(["--config", str(config), *flags]) == 0
                assert selected(tui.call_args.kwargs) == chat_expected
                assert tui.call_args.kwargs["model"] == model
PY
  then
    ok "config parsing policies, sibling lookup, GUI PATH and CLI precedence"
  else
    bad "config parsing policies, sibling lookup, GUI PATH and CLI precedence"
  fi
else
  skip "config parsing and CLI precedence" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Preference merges, migration, and config mirroring =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
from study_desk import entrypoints

with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
    work = Path(tmp)
    os.environ.update(HOME=tmp, XDG_STATE_HOME=str(work / "xdg"))
    from study_desk.course import controller as course
    from study_desk.chat import cli as chat
    ui = course.ui
    assert Path(ui.DEFAULT_UI_PREFS_PATH) == work / "xdg/study-desk/ui.json"
    current = work / "ui.json"
    legacy_state = work / "legacy-state.json"
    legacy_config = work / "legacy-config.json"
    ui.DEFAULT_UI_PREFS_PATH = str(current)
    ui.LEGACY_STATE_UI_PREFS_PATH = str(legacy_state)
    ui.LEGACY_UI_PREFS_PATH = str(legacy_config)
    legacy_state.write_text('{"theme": "nord"}', encoding="utf-8")
    legacy_config.write_text('{"theme": "rose-pine", "future": true}', encoding="utf-8")

    assert ui.load_ui_prefs(path=str(work / "explicit-missing.json"))["theme"] == "terminal"
    assert not current.exists()
    assert ui.load_ui_prefs()["theme"] == "nord"
    legacy_state.write_text('{"theme": "gruvbox-dark"}', encoding="utf-8")
    assert ui.load_ui_prefs()["theme"] == "nord"
    current.unlink()
    legacy_state.write_text('{"invalid"', encoding="utf-8")
    assert ui.load_ui_prefs()["theme"] == "rose-pine"
    assert json.loads(current.read_text(encoding="utf-8"))["future"] is True

    current.write_text('{"theme": "terminal", "future": {"keep": true}}', encoding="utf-8")
    hub = SimpleNamespace(ui_prefs=ui.load_ui_prefs(), show_sidebar=False, show_preview=True,
                          theme_name="terminal", stdscr=None, draw=lambda: None)
    vault = SimpleNamespace(ui_prefs=ui.load_ui_prefs(), show_left=True, pane=1)

    def pick_theme(_screen, _draw, save, current):
        save("nord")
        return "nord"

    with patch.object(ui, "theme_picker_loop", side_effect=pick_theme):
        course.CourseTUI._open_theme_picker(hub)
    chat.VaultAITUI._dispatch_action(vault, "toggle_left")
    course.CourseTUI._persist_panes(hub)
    assert ui.load_ui_prefs()["theme"] == "nord"
    assert ui.load_ui_prefs()["show_left"] is False

    # Apply the same one-key update as the dotfiles theme adapter while both
    # apps still hold their older in-memory snapshots.
    disk = json.loads(current.read_text(encoding="utf-8"))
    disk["theme"] = "gruvbox-dark"
    current.write_text(json.dumps(disk), encoding="utf-8")
    hub.show_preview = False
    course.CourseTUI._persist_panes(hub)
    disk = json.loads(current.read_text(encoding="utf-8"))
    assert disk["theme"] == "gruvbox-dark" and not disk["show_sidebar"] and not disk["show_preview"]
    assert not disk["show_left"] and disk["future"] == {"keep": True}
    with patch.dict(os.environ, {"STUDY_TUI_THEME": "omarchy-cyber"}):
        assert ui.load_ui_prefs()["theme"] == "omarchy-cyber"
    assert ui.load_ui_prefs()["theme"] == "gruvbox-dark"

    config = work / "config.env"
    untouched = (
        b"  # comment = keep spacing  \r\n"
        b"export CANVAS_API_TOKEN='fake=token # literal'  \r\n"
        b"OTHER_SECRET=\"fake-only\"\n"
    )
    config.write_bytes(untouched + b"STUDY_DESK_OPEN_MODE=tile\r\n\r\n")
    config.chmod(0o644)
    ui.DEFAULT_CONFIG_ENV = str(config)
    settings = ui.load_ui_prefs()
    settings.update(vault_dir=str(work / "Classes"), todos_db=str(work / "todos.db"),
                    ai_model="local/model", open_mode="float")
    assert ui.sync_config_env(settings)
    result = config.read_bytes()
    assert result.startswith(untouched + b"STUDY_DESK_OPEN_MODE=float\r\n\r\n")
    assert b"STUDY_DESK_VAULT_DIR=~/Classes\n" in result
    assert b"TODO_DB_PATH=~/todos.db\n" in result
    assert b"VAULT_ASK_MODEL=local/model\n" in result
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert ui.sync_config_env(settings) and config.read_bytes() == result
    new_config = work / "new/config.env"
    assert ui.sync_config_env(settings, str(new_config))
    assert stat.S_IMODE(new_config.stat().st_mode) == 0o600

    def edit_settings(_screen, prefs, draw_bg, on_save, title):
        on_save(dict(prefs, vault_dir=str(work / "New Classes"), ai_model="another/model"))

    hub.stdscr = None
    hub.store = SimpleNamespace(vault_dir=str(work / "Classes"), db_path=str(work / "todos.db"))
    hub.open_mode = "tile"
    hub._reset_course_state = lambda: None
    hub._apply_os_hooks = lambda: None
    hub._apply_settings = lambda state: course.CourseTUI._apply_settings(hub, state)
    vault.stdscr = None
    vault.draw = lambda: None
    vault.config_path = str(new_config)
    vault.theme_name = "terminal"
    vault.open_mode = "tile"
    vault.model = "old/model"
    vault.active_session_id = 9

    with patch.object(ui, "settings_loop", side_effect=edit_settings), patch.object(
        ui, "init_theme", side_effect=ui.normalize_theme
    ), patch.object(course, "CONFIG_ENV_PATH", str(config)), patch.object(
        course, "CourseStore"
    ) as rebuild, patch.object(vault, "_close_ollama", create=True) as close, patch.object(
        vault, "store", create=True
    ) as chats:
        course.CourseTUI._open_settings(hub)
        chat.VaultAITUI._open_settings(vault)
    assert rebuild.call_args.kwargs["vault_dir"] == str(work / "New Classes")
    rebuild.return_value.reload.assert_called_once()
    close.assert_called_once()
    chats.update_session_context.assert_called_once_with(9, model="another/model")
    assert vault.model == "another/model" and vault._backend_cache == (0.0, "")
    assert b"VAULT_ASK_MODEL=another/model" in config.read_bytes()
    assert b"VAULT_ASK_MODEL=another/model" in new_config.read_bytes()
    assert ui.load_ui_prefs()["theme"] == "gruvbox-dark"
    assert ui.load_ui_prefs()["show_left"] is False
PY
  then
    ok "interleaved theme and pane saves, migration order, config contents and 0600 mode"
  else
    bad "interleaved theme and pane saves, migration order, config contents and 0600 mode"
  fi
else
  skip "preferences and config mirroring" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Course store, deterministic rows and planner, and recorded views =="
if python3 -IB - "$ROOT" <<'PY'
import curses
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "tests")]
from tui_probe import RecordingScreen, Scene, stub_curses
from study_desk.course import planner, rows, ui
from study_desk.course.controller import CourseTUI
from study_desk.storage.todos import ensure_todo_schema
stub_curses()
with tempfile.TemporaryDirectory() as tmp:
    scene = Scene.make_vault(tmp)
    classes = Path(scene["classes"])
    db = Path(tmp) / "todo.db"
    with sqlite3.connect(db) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        ensure_todo_schema(writer)
        writer.execute("INSERT INTO tasks (title, tag, created_at, updated_at) VALUES ('HW1', 'CSE310', 1, 1)")
    screen = RecordingScreen()
    hub = CourseTUI(screen, str(classes), str(db))
    course = lambda: next(c for c in hub.store.courses if c["name"] == "CSE310")
    assert not course()["assignments"][0]["completed"]
    assert not hub.store.has_external_changes()
    vault_signature = hub.store.last_vault_sig
    with sqlite3.connect(db) as writer:
        writer.execute("UPDATE tasks SET completed = 1 WHERE title = 'HW1'")
    assert hub.store._vault_signature() == vault_signature
    assert hub.store.has_external_changes()
    hub._read_key = Mock(side_effect=["__FOCUS_IN__", "q"])
    hub.run()
    assert course()["assignments"][0]["completed"]
    assert not hub.store.has_external_changes()

    created = hub.store.create_dated_note("REL321", "One/Two/Before")
    renamed, error = hub.store.rename_note(created, "Three/Four/After")
    assert not error and Path(renamed) == classes / "REL321/Notes/Three/Four/After.md"
    assert "# After" in Path(renamed).read_text() and not Path(created).exists()
    item = course()["assignments"][0]
    hub.store.sketchybar_enabled = False
    moved = hub.store.move_item_to_course(item, "rel321")
    assert Path(moved) == classes / "REL321/Assignments/hw1.md"
    assert "course: REL321" in Path(moved).read_text() and not Path(item["path"]).exists()
    with sqlite3.connect(db) as reader:
        assert reader.execute("SELECT tag, completed FROM tasks WHERE id = ?", (item["task_id"],)).fetchone() == ("REL321", 1)

    legacy = Path(renamed).with_name("2025-01-01-old-note.md")
    legacy.write_text("# Legacy\n")
    link = Path(scene["ritual"])
    link.write_text(link.read_text() + "\n[[2025-01-01-old-note|Alias]]\n")
    report = hub.store.migrate_note_titles()
    assert len(report) == 1 and legacy.exists()
    assert hub.store.migrate_note_titles(apply=True) == report
    assert "[[Old note|Alias]]" in link.read_text()
    assert hub.store.migrate_note_titles(apply=True) == []

    fixed_now = 1_750_000_000
    task = {"kind": "exam", "course": "REL321", "title": "Quiz", "due_epoch": fixed_now + 3600, "has_time": 1}
    courses = [{"name": "REL321", "exams": [task]}]
    assert "Quiz (Quiz/Exam · 1h)" in planner.build_heuristic_plan([task], 7, fixed_now)
    assert rows.build_due_soon_rows(courses, days_ahead=7, now_ts=fixed_now)[-1]["title"] == "Quiz"
    assert rows.build_due_soon_rows([], now_ts=fixed_now)[-1]["kind"] == "empty_hint"
    assert not any(r.get("section") == "other" for r in rows.build_middle_rows({"name": "Empty"}, {}, ""))

    with patch.object(planner.time, "time", return_value=fixed_now), patch.object(planner.threading, "Thread") as thread, patch.object(
        planner.subprocess, "run", side_effect=[SimpleNamespace(stdout="outdated", returncode=0), SimpleNamespace(stdout="current", returncode=0)]
    ):
        model = planner.StudyPlanner()
        store = SimpleNamespace(courses=courses, vault_dir=str(classes), db_path=str(db))
        model.ensure(store, 7, "/fixture/vault-ask")
        model.ensure(store, 7, "/fixture/vault-ask", force=True)
        first, second = (call.kwargs for call in thread.call_args_list)
        first["target"](*first["args"])
        assert model.snapshot()[0] == "loading"
        second["target"](*second["args"])
        assert model.snapshot() == ("ai", "current")
        thread.reset_mock()
        hub.store.courses = courses
        hub.show_planner = True
        hub._ensure_study_plan(force=True)
        assert hub._planner.snapshot()[0] == "heuristic"
        thread.assert_not_called()

    hub.store.reload()
    hub.course_idx = next(i for i, c in enumerate(hub.store.courses, 1) if c["name"] == "REL321")
    hub.pane, hub.show_preview = 1, True
    assert hub._select_path(scene["syllabus"])
    for width, panes in ((107, {1, 2}), (108, {0, 1, 2})):
        screen.w = width
        hub.draw()
        assert set(hub._pane_bounds) == panes
        assert screen.has_text("Preview") and screen.has_text("Syllabus")
    assert not hub._is_editable_path(scene["syllabus"])
    assert not hub._is_editable_path(scene["transcript"])
    hub._open_path(scene["syllabus"], mode="inline")
    hub.draw()
    assert screen.has_text("[read-only]")
    assert not hub.summary_expanded and not screen.has_text("Policy five")
    hub._toggle_summary()
    hub.draw()
    assert hub.summary_expanded and screen.has_text("Policy five")
    hub.show_sidebar = False
    hub.draw()
    assert set(hub._pane_bounds) == {1, 2}
    hub.show_sidebar = hub.zen = True
    hub.draw()
    assert set(hub._pane_bounds) == {0, 2}
    note_dir = classes / "REL321/Notes"
    for i in range(8):
        (note_dir / f"Selection {i}.md").write_text(f"# Selection {i}\n")
    hub.store.reload()
    hub.zen = False
    hub._reset_course_state()
    hub.item_idx = next(i for i, row in enumerate(hub._middle_rows()) if row.get("section") == "notes" and row["kind"] == "load_more")
    before = hub._middle_rows()
    hub._activate_middle_item()
    assert hub._selected_middle_item()["kind"] == "course_note"
    assert len(hub._middle_rows()) > len(before)

    screen.h = 14
    hub.show_home = True
    hub.draw()
    assert screen.has_text("[u] Upload") and screen.has_text("Top 3 Active")
PY
then
  ok "Course store, planner and views"
else
  bad "Course store, planner and views"
fi

echo "== Shared UI loader and installer import =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import shutil
import sys
import tempfile

root = Path(sys.argv[1])
ui_path = root / "share/study-tui/study_ui.py"


def load(name, path):
    loader = SourceFileLoader(name, str(path))
    module = module_from_spec(spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp)
    assert str(root) not in sys.path
    os.environ.pop("STUDY_TUI_THEME", None)

    # install.sh loads the compatibility module by absolute path.
    installer_ui = load("study_ui", ui_path)
    prefs_path = Path(tmp) / "installer-ui.json"
    installer_ui.DEFAULT_UI_PREFS_PATH = str(prefs_path)
    installer_ui.save_ui_prefs({"theme": "nord"})
    assert prefs_path.is_file()
    assert installer_ui.load_ui_prefs()["theme"] == "nord"

    override = Path(tmp) / "custom_ui.py"
    shutil.copyfile(ui_path, override)
    missing = Path(tmp) / "missing_ui.py"
    for first, second in (("course", "vault-ai"), ("vault-ai", "course")):
        for override_path, expected in ((None, ui_path), (override, override), (missing, ui_path)):
            for name in list(sys.modules):
                if name == "study_ui" or name.startswith(("study_desk.course", "study_desk.chat")):
                    sys.modules.pop(name)
            if override_path is None:
                os.environ.pop("STUDY_DESK_UI_PATH", None)
            else:
                os.environ["STUDY_DESK_UI_PATH"] = str(override_path)
            first_mod = load("first_ui_cli", root / "bin" / first)
            assert Path(first_mod.ui.__file__).resolve() == expected.resolve()

            # A loaded kit must be reused even when the override changes.
            os.environ["STUDY_DESK_UI_PATH"] = str(ui_path if expected == override else override)
            second_mod = load("second_ui_cli", root / "bin" / second)
            assert first_mod.ui is second_mod.ui is sys.modules["study_ui"]
PY
  then
    ok "shared UI loader, override and installer-style import outside checkout"
  else
    bad "shared UI loader, override and installer-style import outside checkout"
  fi
else
  skip "shared UI loader and installer import" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Course optional backend status =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
from study_desk.course import commands
from study_desk.course.controller import CourseTUI

with patch.dict(os.environ, clear=True), patch.object(commands, "backend_status") as status:
    tui = CourseTUI.__new__(CourseTUI)
    tui._backend_cache = (0, "")
    tui.config_env = {"VAULT_ASK_MODEL": "fixture-model"}
    status.side_effect = [OSError("backend unavailable"), {"label": "fixture-model"}]
    assert tui._get_backend_label() == "", "Course must work without a backend"

    for flag in ("STUDY_DESK_HEADLESS", "STUDY_DESK_NO_PROBE"):
        with patch.dict(os.environ, {flag: "1"}):
            assert tui._get_backend_label() == ""

    assert tui._get_backend_label() == "fixture-model"
    assert tui._get_backend_label() == "fixture-model"
    assert status.call_count == 2
    status.assert_called_with(cfg=tui.config_env)
PY
  then
    ok "Course optional backend status, probe guards and cache"
  else
    bad "Course optional backend status, probe guards and cache"
  fi
else
  skip "Course optional backend status" "python3 not available"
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
sys.modules[spec.name] = va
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
echo "== Ask package regressions =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY'
import os
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock

sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "tests")]
from tui_probe import Scene
from study_desk.ask.files import detect_referenced_files, load_focused_file, resolve_file_arg
from study_desk.ask.index import VaultIndex
from study_desk.ask.retrieval import rrf_fuse

with tempfile.TemporaryDirectory() as tmp:
    scene = Scene.make_vault(tmp)
    index = VaultIndex(scene["classes"], scene["concepts"], "rel321")
    index.build()
    manifest = {
        "Classes/REL321/Notes/ritual.md": "note",
        "Classes/REL321/Syllabus.md": "syllabus",
        "Classes/REL321/Transcripts/Lecture 1.txt": "transcript",
    }
    assert {f.rel_path: f.category for f in index.files} == manifest, index.files
    assert [(c.start_line, c.end_line) for c in index.chunks if c.file_path == scene["ritual"]] == [(4, 5)]
    lecture = load_focused_file(resolve_file_arg('"Lecture 1"', index), index)
    assert lecture.file_path == scene["transcript"] and lecture.text == "Ritual and myth."
    assert [(c.start_line, c.end_line) for c in lecture.chunks] == [(4, 4)]
    assert [f.file_path for f in detect_referenced_files("Summarize Lecture 1", index)] == [scene["transcript"]]
    assert {f.file_path for f in detect_referenced_files("Compare Lecture 1 with Syllabus", index)} == {
        scene["transcript"], scene["syllabus"],
    }

    rel = Path(scene["classes"]) / "REL321"
    notes = rel / "Notes"
    primary = notes / "Primary.md"
    primary.write_text("\n".join(f"## Section {i}\nquasar nebula cluster spectrum photon" for i in range(1, 6)))
    secondary = notes / "Secondary.md"
    secondary.write_text("## Section\nquasar nebula cluster spectrum photon")
    os.utime(primary, (1000, 1000))
    os.utime(secondary, (500, 500))
    index.build()
    hits = index.retrieve("quasar", top_k=5)
    assert [(Path(ch.file_path).stem, ch.start_line) for _, ch in hits] == [
        ("Primary", 1), ("Primary", 3), ("Primary", 5), ("Secondary", 1), ("Primary", 7),
    ]
    assert len(index.retrieve("quasar", top_k=5, max_chars=1)) == 1
    first, second = hits[0][1], hits[3][1]
    tied = rrf_fuse([second, first], [first, second])
    assert tied[0][0] == tied[1][0]
    assert [ch for _, ch in tied] == [first, second]
    same_time = replace(second, start_line=0, mtime=first.mtime)
    assert rrf_fuse([first, same_time], [same_time, first])[0][1] == same_time

    cache_path = str(Path(tmp) / "emb.db")
    session = Mock()
    disabled = index.retrieve_hybrid("quasar", session, "", cache_path)
    assert disabled == index.retrieve("quasar")
    assert session.mock_calls == [] and not Path(cache_path).exists()
    session.supports_embeddings.return_value = True
    session.embed_text.return_value = [1.0, 0.0]
    pool = [ch for ch in index.chunks if ch.file_path == str(primary)]
    first_run = index.retrieve_hybrid("quasar", session, "embed", cache_path, chunks_override=pool)
    assert session.embed_text.call_count == 1 + len(pool)
    session.reset_mock()
    assert index.retrieve_hybrid("quasar", session, "embed", cache_path, chunks_override=pool) == first_run
    session.embed_text.assert_called_once_with("quasar", model="embed")

    assignments = rel / "Assignments"
    assignments.mkdir()
    for slug in ("submitted", "pending"):
        (assignments / f"{slug}.md").write_text("quasar nebula cluster spectrum photon")
    index.build()
    selected = index.select_quiz_chunks(10, topic="quasar", completed_slugs=["SUBMITTED"])
    assert [Path(ch.file_path).stem for ch in selected if ch.category == "assignment"] == ["submitted"]
PY
  then
    ok "Ask file manifest, citation offsets, focus, BM25, RRF and embedding reuse"
  else
    bad "Ask file manifest, citation offsets, focus, BM25, RRF and embedding reuse"
  fi

  if python3 -B - "$ROOT" <<'PY'
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, sys.argv[1])
from study_desk import entrypoints
from study_desk.ask import cli, runtime, warm
from study_desk.ask.backends import mlx, ollama

with patch.object(runtime, "_probe_http_json", return_value={}) as probe, patch.object(
    runtime, "read_warm_state", return_value={}
):
    assert runtime.backend_status(backend="ollama", model="fixture")["label"] == "[ollama: warm]"
    assert probe.call_args.args[0].endswith("/api/tags")
    assert probe.call_args.kwargs["timeout"] == 0.15

from study_desk.course import commands, controller as course
tui = course.CourseTUI.__new__(course.CourseTUI)
with patch.dict(os.environ, {"VAULT_ASK_PREWARM": "0", "VAULT_ASK_NO_WARM": "0"}), patch.object(
    commands.sys.stdout, "isatty", return_value=True
), patch.object(commands, "_find_exec", return_value="/fixture/bin/vault-ask"), patch.object(
    commands.subprocess, "Popen"
) as start:
    tui._maybe_prewarm()
    start.assert_not_called()
    os.environ["VAULT_ASK_PREWARM"] = "1"
    with patch.dict(os.environ, {"VAULT_ASK_NO_WARM": "1"}):
        tui._maybe_prewarm()
    start.assert_not_called()
    tui._maybe_prewarm()
    assert start.call_args.args[0] == ["/fixture/bin/vault-ask", "--warm", "--idle-timeout", "180"]
    assert start.call_args.kwargs["start_new_session"]

from study_desk.chat import controller as chat
tui = chat.VaultAITUI.__new__(chat.VaultAITUI)
tui._backend_cache = (0, "")
tui.config_env, tui.model, tui.backend = {}, "fixture", "ollama"
with patch.object(chat.time, "monotonic", side_effect=[100, 101, 159.99, 160]), patch.object(
    chat, "backend_status", side_effect=[{"label": "cold"}, {"label": "warm"}]
) as status, patch.dict(os.environ, {"STUDY_DESK_NO_PROBE": "1"}):
    assert tui._get_backend_label() == ""
    status.assert_not_called()
    os.environ["STUDY_DESK_NO_PROBE"] = "0"
    assert [tui._get_backend_label() for _ in range(3)] == ["cold", "cold", "cold"]
    status.assert_called_once()
    with patch.object(chat.time, "monotonic", return_value=161):
        assert tui._get_backend_label() == "warm"
    assert status.call_count == 2

rt = runtime.resolve_runtime_settings(args_backend="mlx", args_model="fixture")
launcher = Path(sys.argv[1]) / "bin/vault-ask"
with patch.object(warm, "backend_status", return_value={"warm": False}), patch.object(
    warm.subprocess, "Popen"
) as start:
    assert warm.trigger_warm_background(rt, "config.env", 2, launch_target=launcher) == 0
    assert start.call_args.args[0] == [
        sys.executable, str(launcher), "--warm-daemon", "--idle-timeout", "15",
        "--config", "config.env", "--backend", "mlx", "--model", "fixture",
    ]
    assert start.call_args.kwargs["start_new_session"]
    start.side_effect = OSError("spawn error")
    assert warm.trigger_warm_background(rt, "config.env", launch_target=launcher) == 1
with patch.object(cli, "trigger_warm_background", return_value=0) as trigger:
    assert cli.main(["--warm", "--backend", "mlx"]) == 0
    assert trigger.call_args.kwargs["launch_target"] == launcher
with patch.object(warm, "backend_status", return_value={"warm": True}), patch.object(
    warm.subprocess, "Popen"
) as start, patch.object(warm, "touch_warm_state") as touch:
    assert warm.trigger_warm_background(rt, "config.env", launch_target=launcher) == 0
    start.assert_not_called()
    touch.assert_called_once()

session = mlx.MLXSession(model="fixture", server_bin="/fixture/mlx")
proc = Mock(pid=701)
proc.poll.return_value = None
with patch.object(mlx, "touch_warm_state"), patch.object(mlx, "read_warm_state", return_value={"pid": proc.pid}), patch.object(
    mlx, "clear_warm_state"
) as clear, patch.object(mlx, "is_hf_model_cached", return_value=True), patch.object(
    mlx, "MLX_LOG_PATH", os.devnull
), patch.object(mlx.subprocess, "Popen", return_value=proc), patch.object(
    session, "_served_models", side_effect=[None, ["fixture"]]
), patch.object(warm, "MLXSession", return_value=session), patch.object(
    warm, "read_warm_state", return_value={"last_used": 100}
), patch.object(warm, "touch_warm_state"), patch.object(warm, "clear_warm_state"), patch.object(
    warm.time, "sleep"
) as sleep, patch.object(warm.time, "time", return_value=116):
    assert warm.run_warm_daemon(rt, idle_timeout=15) == 0
    sleep.assert_called_once_with(10)
    proc.terminate.assert_called_once()
    proc.wait.assert_called_once_with(timeout=3.0)
    clear.assert_called_once()
    assert session._owned_proc is None

session = ollama.OllamaSession()
def ndjson(*tokens):
    return io.BytesIO(b"garbage\n" + b"".join(
        (json.dumps({"message": {"content": token}, "done": False}) + "\n").encode()
        for token in tokens
    ) + b'{"done": true}\n')

with patch.object(session._opener, "open", return_value=io.BytesIO(b'{"models": []}')) as request, patch.object(
    subprocess, "Popen"
) as start:
    with session:
        assert session._owned_proc is None
    start.assert_not_called()
    assert request.call_args.args[0].full_url.endswith("/api/tags")

with patch.object(session._opener, "open", return_value=ndjson(
    "<th", "ink>secret", "</TH", "INK>\nResult ", "here."
)) as request:
    tokens = []
    answer = session.chat_stream([], "fixture", print_tokens=False, enable_thinking=False, on_token=tokens.append)
    assert answer == "".join(tokens) == "Result here."
    payload = json.loads(request.call_args.args[0].data)
    assert payload["think"] is False and payload["options"]["num_ctx"] == 2048

with patch.object(session._opener, "open", return_value=ndjson("kept", "discarded")):
    tokens = []
    assert session.chat_stream(
        [], "fixture", print_tokens=False, on_token=tokens.append, stop_check=lambda: bool(tokens),
    ) == "kept"

for transport, name in ((session, "Ollama"), (mlx.MLXSession(model="fixture"), "MLX")):
    error = urllib.error.HTTPError("http://localhost/chat", 503, "Unavailable", None, io.BytesIO(b"fixture error"))
    with patch.object(transport._opener, "open", side_effect=error):
        try:
            transport.chat_stream([], "fixture", print_tokens=False)
        except RuntimeError as exc:
            assert str(exc) == f"{name} HTTP 503: fixture error"
        else:
            raise AssertionError("Expected HTTP failure to be surfaced")

session = mlx.MLXSession(model="fixture")
with patch.object(mlx, "_probe_http_json", return_value=None) as probe, patch.object(
    subprocess, "Popen"
) as start, patch.object(mlx, "touch_warm_state"), patch.object(
    session, "_served_models", return_value=["fixture"]
):
    with session:
        assert session._owned_proc is None
        assert not session.supports_embeddings("embed")
        assert session.embed_text("query", "embed") is None
    probe.assert_called_once()
    start.assert_not_called()
PY
  then
    ok "Ask probe cache, prewarm ownership, backend reuse, stream cancellation and errors"
  else
    bad "Ask probe cache, prewarm ownership, backend reuse, stream cancellation and errors"
  fi

  if python3 -B - "$ROOT" <<'PY'
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "tests")]
from tui_probe import Scene
from study_desk import entrypoints
from study_desk.ask import cli, web
from study_desk.vault.summaries import read_cached_summary, write_cached_summary

class FakeSession:
    def __init__(self):
        self.calls = []
        self.ensured = []
        self.unloaded = []
        self.model_available = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def ensure_model(self, model):
        self.ensured.append(model)
        return self.model_available

    def unload_model(self, model):
        self.unloaded.append(model)

    def chat_stream(self, messages, **options):
        self.calls.append((messages, options))
        response = f"Response {len(self.calls)}"
        if options["print_tokens"]:
            print(response)
        return response

with tempfile.TemporaryDirectory() as tmp:
    scene = Scene.make_vault(tmp)
    db_path = str(Path(tmp) / "todos.db")
    args = [
        "--vault-dir", scene["classes"], "--concepts-dir", scene["concepts"], "--course", "REL321",
        "--db-path", db_path, "--config", str(Path(tmp) / "config.env"), "--model", "fixture", "--no-embeddings",
    ]

    def run(*options, tty=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        stdout.isatty = lambda: tty
        with redirect_stdout(stdout), redirect_stderr(stderr), patch.object(
            sys, "stdin", SimpleNamespace(isatty=lambda: tty)
        ):
            try:
                rc = cli.main([*args, *options])
            except SystemExit as exc:
                rc = exc.code
        return rc, stdout.getvalue(), stderr.getvalue()

    with patch.object(cli, "create_session", side_effect=AssertionError("Unexpected model startup")):
        rc, stdout, stderr = run("--search-only", "symbol")
        assert rc == 0 and "Search: symbol" in stdout and "L4-L5" in stdout and not stderr
        rc, stdout, stderr = run("--search-only", "Compare Lecture 1 and Syllabus")
        assert rc == 0 and "matched files" in stderr, (stdout, stderr)
        assert "Lecture 1.txt" in stdout and "Syllabus.md" in stdout and "ritual.md" not in stdout
        rc, stdout, stderr = run("--search-only", "--file", scene["ritual"], "summarize Lecture 1")
        assert rc == 0 and "ritual.md" in stdout and "Lecture 1" not in stdout and not stderr

        assignments = Path(scene["classes"]) / "REL321" / "Assignments"
        assignments.mkdir()
        for name in ("submitted", "pending"):
            (assignments / f"{name}.md").write_text("quasar nebula cluster spectrum photon")
        with sqlite3.connect(db_path) as db:
            db.executescript("""
                CREATE TABLE tasks (id, title, tag, completed, due_epoch, has_time, parent_id);
                CREATE TABLE canvas_links (task_id, slug);
                INSERT INTO tasks VALUES (1, 'Submitted', 'REL321', 1, NULL, 0, NULL);
                INSERT INTO canvas_links VALUES (1, 'submitted');
            """)
        rc, stdout, stderr = run("--quiz", "--completed", "--search-only", "quasar")
        assert rc == 0 and "Quiz Source Selection (1 chunks)" in stdout and not stderr
        assert "submitted.md" in stdout and "pending.md" not in stdout

        write_cached_summary(scene["transcript"], "Cached lecture summary.", "REL321", "fixture")
        rc, stdout, stderr = run("--summarize-file", scene["transcript"])
        assert rc == 0 and stdout.strip().endswith("Cached lecture summary.") and "Cached summary hit" in stderr
        rc, stdout, stderr = run("--summarize-missing")
        assert rc == 0 and "All 1 transcript(s) already have fresh cached summaries" in stdout and not stderr
        rc, stdout, stderr = run("--summarize-file", "missing file")
        assert rc == 1 and not stdout and "File not found" in stderr
        rc, stdout, stderr = run("--course", "UNKNOWN")
        assert rc == 1 and not stdout and "not found" in stderr
        assert run("--backend", "unsupported")[0] == 2

    session = FakeSession()
    with patch.object(cli, "create_session", return_value=session):
        with patch.object(sys, "argv", ["vault-ask", *args, "--search-only"]), redirect_stdout(io.StringIO()):
            assert entrypoints.vault_ask() == 0
        rc, stdout, stderr = run("--once", "Summarize Lecture 1")
        assert rc == 0 and "Cached lecture summary." in stdout and "(cached summary)" in stdout
        assert "Auto-scoped to:" in stderr and "Cached summary hit" in stderr
        assert session.calls == [] and session.ensured == []

        with patch("builtins.input", side_effect=AssertionError("Unexpected interactive read")):
            rc, stdout, stderr = run("--once", "--file", scene["ritual"], "--sources", "Explain the symbols", tty=True)
        assert rc == 0 and stdout.index("Focused File:") < stdout.index("Response 1") and not stderr
        messages, options = session.calls[-1]
        assert [m["role"] for m in messages] == ["system", "user"]
        assert "STRICT GROUNDING RULES" in messages[0]["content"]
        assert "L4-L5" not in messages[1]["content"] and "# Ritual Notes\nMyth and symbol." in messages[1]["content"]
        assert options["print_tokens"] and options["num_ctx"] == 16384
        assert session.unloaded == ["fixture", "fixture"]

        with patch.object(web, "_http_get_text", side_effect=[
            '["symbol", ["Web fixture"]]',
            '{"title":"Web fixture","extract":"External evidence"}',
            '{}',
        ]) as http:
            rc, stdout, stderr = run("--once", "--web", "--top-k", "1", "--max-chars", "500", "symbol")
        urls = [call.args[0] for call in http.call_args_list]
        assert [u.split("/")[2] for u in urls] == ["en.wikipedia.org", "en.wikipedia.org", "api.duckduckgo.com"]
        assert "search=symbol" in urls[0] and urls[1].endswith("/Web_fixture")
        assert rc == 0 and not stderr
        assert stdout.index("Response 2") < stdout.index("Sources:") < stdout.index("Web Sources:")
        assert "External evidence" not in stdout
        messages, options = session.calls[-1]
        assert "cite vault" in messages[0]["content"].lower() and "[W1]" in messages[0]["content"]
        user = messages[-1]["content"]
        assert user.count("[File:") == 1 and "Lines: L4-L5" in user
        assert "Web Context:" in user and "External evidence" in user and options["num_ctx"] is None

        long_file = Path(scene["transcript"]).with_name("Long Lecture.txt")
        long_file.write_text("\n\n".join(
            " ".join(f"{part} evidence number {i} has key sources." for i in range(100))
            for part in ["First", "Middle", "Last"]
        ))
        session.calls.clear()
        rc, stdout, stderr = run("--once", "--file", str(long_file), "Summarize the document")
        assert rc == 0 and "Long Lecture.txt" in stdout and "map-reduce" in stdout
        maps, (reduce_messages, reduce_options) = session.calls[:-1], session.calls[-1]
        total = len(maps)
        assert total >= 3 and stdout.count("Response") == 1
        assert "First evidence" in maps[0][0][-1]["content"]
        assert "Last evidence" in maps[-1][0][-1]["content"]
        reduce = reduce_messages[-1]["content"]
        cursor = 0
        for number, (messages, options) in enumerate(maps, 1):
            assert f"(Section {number}/{total})" in messages[-1]["content"]
            assert options["num_ctx"] == 4096 and options["num_predict"] == 360
            assert not options["print_tokens"] and not options["enable_thinking"]
            assert f"[Map {number}/{total}]" in stderr and f"[Map {number}/{total}]" not in stdout
            cursor = reduce.index(f"### Section {number}/{total}\nResponse {number}", cursor) + 1
        assert reduce.endswith("User Request: Summarize the document")
        assert reduce_options["print_tokens"] and 4096 <= reduce_options["num_ctx"] <= 32768

        rc, stdout, stderr = run("--summarize-file", scene["transcript"], "--force-summary")
        assert rc == 0 and "Response" in stdout and "Saved summary:" in stderr
        assert read_cached_summary(scene["transcript"])[1].endswith(stdout.strip())
        rc, stdout, stderr = run("--summarize-missing")
        assert rc == 0 and "generated 1 summary file(s), skipped 1 fresh" in stdout
        assert read_cached_summary(long_file)[2]

        with patch("builtins.input", side_effect=EOFError) as prompt:
            rc, stdout, stderr = run(tty=True)
        assert rc == 0 and "vault-ask" in stdout and not stderr
        prompt.assert_called_once()
        session.model_available = False
        rc, stdout, stderr = run("--once", "symbol")
        assert rc == 1 and not stdout and "model 'fixture' not installed" in stderr

    result = subprocess.run([str(Path(sys.argv[1]) / "bin/vault-ask"), *args, "--search-only", "symbol"],
                            cwd=tmp, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and "Search: symbol" in result.stdout and not result.stderr
PY
  then
    ok "Ask CLI modes, exit codes, REPL EOF, prompts, sources and chronological map-reduce"
  else
    bad "Ask CLI modes, exit codes, REPL EOF, prompts, sources and chronological map-reduce"
  fi

  if python3 -B - "$ROOT" <<'PY'
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    tools = work / ".local/bin"
    tools.mkdir(parents=True)
    classes = work / "vault/Classes"
    (classes / "REL321").mkdir(parents=True)
    model = work / "whisper.bin"
    with model.open("wb") as f:
        f.truncate(105_000_000)
    media = work / "audio.wav"
    media.touch()
    script = work / "lecturedl"
    shutil.copy2(Path(sys.argv[1]) / "bin/lecturedl", script)

    def stub(path, script):
        path.write_text("#!/bin/bash\n" + script + "\n")
        path.chmod(0o755)

    stub(tools / "ffmpeg", 'printf "WAV" > "${!#}"')
    stub(tools / "whisper-cli", 'printf "Spoken fixture.\\n" > "${!#}.txt"')
    stub(tools / "vault-ask", 'exit 99')
    invocation = work / "ask-args"
    stub(work / "vault-ask", 'printf "%s\\n" "$@" > "$ASK_INVOCATION"')
    result = subprocess.run(
        [str(script), "transcribe", str(media), "Fixture Lecture", "--course", "REL321", "--summarize"],
        cwd=tmp, capture_output=True, text=True, timeout=10,
        env=dict(os.environ, HOME=tmp, LECTUREDL_CLASSES_DIR=str(classes),
                 LECTUREDL_WHISPER_MODEL=str(model), ASK_INVOCATION=str(invocation)),
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    argv = invocation.read_text().splitlines()
    assert argv[:3] == ["--course", "REL321", "--summarize-file"]
    assert len(argv) == 4 and Path(argv[3]).name == "Fixture Lecture.txt"
    assert "Spoken fixture." in Path(argv[3]).read_text()
    assert "Auto-summary skipped" not in result.stderr
PY
  then
    ok "lecturedl hands course and quoted transcript to its vault-ask sibling"
  else
    bad "lecturedl hands course and quoted transcript to its vault-ask sibling"
  fi
else
  skip "Ask package regressions" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Vault AI views, turns, actions and controller =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -B - "$ROOT" <<'PY'
import curses
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import patch
import os
import sys

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "tests")]
from tui_probe import RecordingScreen, Scene, stub_curses

stub_curses()

from study_desk.chat import actions, cli, stream, views
from study_desk.chat.cli import VaultAITUI, ui

os.environ["STUDY_DESK_NO_PROBE"] = "1"
ui_thread = get_ident()


class ChatScreen(RecordingScreen):
    def timeout(self, ms):
        assert get_ident() == ui_thread
        super().timeout(ms)

    def get_wch(self):
        assert self.last_timeout in (-1, 0, 50)
        assert get_ident() == ui_thread
        self.read_timeout = self.last_timeout
        return super().get_wch()


def make_chat(screen=None, **kwargs):
    return VaultAITUI(
        screen or ChatScreen(18, 120), scene["classes"], scene["concepts"],
        str(work / "tasks.db"), str(work / "chats.db"), str(work / "emb.db"),
        "fixture", "", "2m", initial_course="REL321", backend="ollama",
        config_path=str(work / "config.env"), **kwargs,
    )


def wait_for_terminal(chat):
    events = []
    while not events or events[-1][0] not in ("done", "error"):
        events.append(chat.stream_q.get(timeout=5))
    for event in events:
        chat.stream_q.put(event)
    chat._drain_stream_queue()
    assert chat.stdscr.last_timeout == -1 and not chat.streaming
    return events[-1]


with TemporaryDirectory() as tmp:
    work = Path(tmp)
    scene = Scene.make_vault(tmp)
    ui.DEFAULT_UI_PREFS_PATH = str(work / "ui.json")
    ui.LEGACY_STATE_UI_PREFS_PATH = str(work / "legacy-state.json")
    ui.LEGACY_UI_PREFS_PATH = str(work / "legacy.json")
    source = {"citation": "Ritual Notes", "rel_path": "Classes/REL321/Notes/ritual.md", "start_line": 7}

    # Record narrow and wide frames and the associated click/wheel rectangles.
    chat = make_chat()
    screen = chat.stdscr
    session_id = chat.active_session_id
    chat.store.add_message(session_id, "user", "Early question")
    chat.store.add_message(session_id, "assistant", "\n\n".join(f"Study point {i}" for i in range(15))
                           + "\n\nFinal citation [1]", sources=[source])
    chat._load_last_sources_from_active()
    screen.w = 91
    chat.draw()
    assert "Ask" in screen.row(screen.h - 5) and screen.row(screen.h - 3).count("╰") == 1
    assert "panes 1·2" in screen.row(screen.h - 1)
    assert not screen.has_text("Context & Sources")
    assert screen.has_text("Final citation [1]") and not screen.has_text("┃ Early question")

    screen.w = 120
    chat.draw()
    assert "panes 1·2·3" in screen.row(screen.h - 1)
    assert "Ask" in screen.row(screen.h - 5) and screen.has_text("Context & Sources")
    _, mx, _, _ = chat._pane_bounds[1]
    _, sx, _, _ = chat._pane_bounds[2]
    source_y = next(y for y in range(2, screen.h - 2) if "[1] Ritual Notes" in screen.row(y)[sx:])
    assert screen.cp_at(source_y, sx + 3) == ui.CP_ACCENT
    assert chat.hits.hit(source_y, sx + 3) == ("open_insp_source", (scene["ritual"], 7))
    assert chat.hits.hit(source_y, sx - 1) is None
    assert chat.hits.hit(2, 1) == ("select_chat", 0)
    assert chat.hits.hit(1, sx) == ("focus_pane", 2)
    with patch.object(ui, "open_document", return_value=("inline", "")) as open_doc, patch.object(
        chat, "_open_file_at_line"
    ) as open_line:
        chat._handle_mouse(sx + 3, source_y, ui.BUTTON1_CLICKED)
        assert open_doc.call_args.kwargs["line"] == 7
        open_line.assert_called_once_with(scene["ritual"], 7)
    chat._handle_mouse(sx + 3, source_y, ui.BUTTON5_PRESSED)
    assert chat.insp_scroll == 2 and chat.auto_follow
    old_offset = chat.msg_scroll
    chat._handle_mouse(mx + 3, 3, ui.BUTTON4_PRESSED)
    chat.draw()
    assert chat.msg_scroll == old_offset - 3 and not chat.auto_follow
    assert screen.has_text("Study point") and not screen.has_text("Final citation [1]")
    assert list(views.pane_bounds(18, 67, False, True)) == [1]
    assert list(views.pane_bounds(18, 68, False, True)) == [1, 2]

    # Prompt editing, history, and slash dispatch go through normal key input.
    with patch.object(chat, "_start_inference") as infer:
        screen.keys = ["i", "j", "\n", "i", "k", "\n", "i", curses.KEY_UP, curses.KEY_UP,
                       curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_UP, "x", "\x1b", "q"]
        chat.run()
        assert [call.args for call in infer.call_args_list] == [("j",), ("k",)]
        assert chat.composer_text == "kx" and not chat.composing
        screen.keys = ["i", "\x15", *"/web Grounded?", "\n", "q"]
        chat.run()
        infer.assert_called_with("Grounded?", use_web=True)
    chat._handle_submitted_text("/think off")
    assert chat.thinking_mode == "off"
    chat._handle_submitted_text("/file ritual.md")
    assert chat.focused_file.file_path == scene["ritual"]
    chat._handle_submitted_text("/file off")
    assert not chat.store.get_session(session_id)["focus_file"]

    chat.store.add_message(session_id, "user", "Latest question")
    chat.store.add_message(session_id, "assistant", "Latest reply")
    screen.keys = ["t"]
    chat._handle_submitted_text("/export Last Turn")
    export = next((work / "vault/Classes/REL321/AI").glob("*Last Turn*.md")).read_text()
    assert "Latest question" in export and "Latest reply" in export and "Study point 0" not in export

    with patch.object(ui, "open_document", return_value=("inline", "")) as open_doc, patch.object(
        chat, "_open_file_at_line"
    ) as open_line:
        chat._open_target("inline")
        assert open_doc.call_args.kwargs["line"] == 7
        open_line.assert_called_once_with(scene["ritual"], 7)
    chat._handle_submitted_text("/file ritual.md")
    with patch.object(actions, "suspend_curses", return_value=nullcontext()), patch.object(
        actions.documents, "run_inline_command"
    ) as inline:
        chat._run_quiz_inline()
        chat._run_quiz_inline(completed_only=True)
    regular, completed = (call.args[0] for call in inline.call_args_list)
    assert regular == [str(root / "bin/vault-ask"), "--quiz", "--vault-dir", chat.vault_dir,
                       "--concepts-dir", chat.concepts_dir, "--db-path", chat.db_path,
                       "--model", chat.model, "--course", "REL321", "--file", scene["ritual"]]
    assert completed == regular[:-4] + ["--completed", "--course", "REL321"]

    assert make_chat(initial_file="ritual.md").active_session_id == session_id
    fresh = make_chat(force_new=True)
    assert fresh.active_session_id != session_id
    boot = make_chat(initial_prompt="  Start once  ")
    assert boot.active_session_id not in (session_id, fresh.active_session_id)
    with patch.object(boot, "_start_inference") as infer, patch.object(boot, "_close_ollama") as close:
        for _ in range(2):
            boot.stdscr.keys = ["q"]
            boot.run()
        infer.assert_called_once_with("Start once")
        assert close.call_count == 2 and boot.stdscr.read_timeout == -1
        assert boot.stdscr.reads == 2
    boot.store.add_message(boot.active_session_id, "user", "Keep until confirmed")
    for action in ("clear_chat", "delete_chat"):
        target = boot.active_session_id
        boot.stdscr.keys = ["\n"]
        boot._dispatch_action(action)
        assert boot.store.get_messages(target)
        boot.stdscr.keys = ["Y"]
        boot._dispatch_action(action)
        assert not boot.store.get_messages(target)
        assert (boot.store.get_session(target) is None) == (action == "delete_chat")
        boot.store.add_message(boot.active_session_id, "user", "After confirmation")
    screen.keys = ["b", "v", "q"]
    chat.run()
    reopened = make_chat()
    assert reopened.show_left is False and reopened.show_right is False
    with patch.object(cli.sys, "stdin", SimpleNamespace(isatty=lambda: False)), patch.object(
        cli.curses, "wrapper"
    ) as wrapper:
        assert cli.main([]) == 0
        wrapper.assert_not_called()

    # Hold the backend at a known event while the UI drains and changes sessions.
    chat = make_chat(force_new=True, initial_file="ritual.md")
    started, release = Event(), Event()
    calls = []
    closed = []

    class Backend:
        def __enter__(self):
            assert get_ident() != ui_thread
            return self

        def has_model(self, model):
            return model == "fixture"

        def chat_stream(self, _messages, *, stop_check, on_token=None, **kwargs):
            assert get_ident() != ui_thread
            calls.append((on_token is not None, stop_check))
            if on_token:
                on_token("Partial")
            started.set()
            assert release.wait(5)
            return "Partial" if on_token else "Map content"

        def unload_model(self, model):
            closed.append(model)

        def close(self):
            closed.append("closed")

    backend = Backend()
    with patch.object(stream, "create_session", return_value=backend):
        original = chat.active_session_id
        chat._start_inference("Explain this")
        assert chat.stdscr.last_timeout == 50 and started.wait(5)
        chat._drain_stream_queue()
        assert chat.stream_status == "Streaming fixture…" and chat.stream_buf == "Partial"
        assert chat.last_sources[0]["file_path"] == scene["ritual"]
        chat._new_chat()
        assert chat.active_session_id != original and chat.last_sources == []
        chat.cancel_stream.set()
        assert calls[-1][1]()
        release.set()
        assert wait_for_terminal(chat)[0] == "done"
        assert chat.store.get_messages(original)[-1]["content"] == "Partial\n\n*(cancelled)*"
        assert not chat.store.get_messages(chat.active_session_id) and not chat.last_sources

        started.clear()
        release.clear()
        deleted = chat.active_session_id
        chat._start_inference("Explain again")
        assert started.wait(5)
        chat._new_chat()
        chat.store.delete_session(deleted)
        chat._drain_stream_queue()
        assert not chat.last_sources and chat.stdscr.last_timeout == 50
        release.set()
        final = wait_for_terminal(chat)
        assert final[:2] == ("done", deleted)
        assert chat.store.get_session(deleted) is None and not chat.store.get_messages(chat.active_session_id)

        started.clear()
        release.clear()
        chat.focused_file = SimpleNamespace(
            file_path=scene["transcript"], rel_path="Lecture 1.txt", word_count=2400,
            text=" ".join(["lecture"] * 2400),
        )
        chat._start_inference("Summarize this file", force_summary=True)
        assert started.wait(5)
        chat._drain_stream_queue()
        assert chat.stream_status.startswith("Map 1/") and calls[-1][0] is False
        chat.cancel_stream.set()
        release.set()
        assert wait_for_terminal(chat) == ("error", "Generation cancelled.")
        assert [message["role"] for message in chat.store.get_messages(chat.active_session_id)] == ["user"]
        assert [is_final for is_final, _ in calls] == [True, True, False]

    chat.focused_file = None
    chat.stdscr.keys = ["q"]
    chat.run()
    assert closed == ["fixture", "closed"]

    quitting = make_chat(force_new=True, initial_file="ritual.md")
    started.clear()
    closed.clear()

    def block_until_quit(_messages, **kwargs):
        started.set()
        assert quitting.cancel_stream.wait(5)
        assert kwargs["stop_check"]()
        return ""

    with patch.object(backend, "chat_stream", side_effect=block_until_quit), patch.object(
        stream, "create_session", return_value=backend
    ):
        quitting._start_inference("Quit during this response")
        assert started.wait(5)
        quitting.stdscr.keys = ["q"]
        quitting.run()
    assert quitting.cancel_stream.is_set() and quitting.stdscr.last_timeout == -1
    assert closed == ["fixture", "closed"]
PY
  then
    ok "Vault AI recorded panes, worker events and cancellation, composer/actions and session lifecycle"
  else
    bad "Vault AI recorded panes, worker events and cancellation, composer/actions and session lifecycle"
  fi
else
  skip "Vault AI views, turns, actions and controller" "python3 not available"
fi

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
echo "== Shared SQLite repositories =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from study_desk.canvas import archive
from study_desk.canvas.sync import upsert_todos
from study_desk.integrations import desktop
from study_desk.storage import todos
from study_desk.storage.chats import ChatStore
from study_desk.storage.embeddings import EmbeddingCache
from study_desk.storage.sqlite import connect_reader, connect_writer

from study_desk.ask.index import EmbeddingCache as AskEmbeddingCache
from study_desk.chat.cli import ChatStore as VaultAIChatStore
from study_desk.course import controller as course

assert VaultAIChatStore is ChatStore
assert AskEmbeddingCache is EmbeddingCache

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    db = work / "data" / "todo ?#.db"
    classes = work / "Classes"
    assignments = classes / "CS101" / "Assignments"
    assignments.mkdir(parents=True)
    store = course.CourseStore(str(classes), str(db))
    store.sketchybar_enabled = False

    now = int(time.time())
    event = dict(uid="canvas-1", title="Renamed", course="CS101", slug="linked",
                 due_epoch=now + 3600, has_time=1, url="https://example.invalid")
    past = dict(event, uid="canvas-past", title="Past", slug="past", due_epoch=now - 20 * 86400)

    def progress():
        return todos.load_course_progress("cs101", db)

    def sync(*events, **flags):
        return upsert_todos(list(events), db, **flags)

    store.reload()
    assert todos.load_task_maps(db) == ({}, {}, -1)
    assert not progress()["upcoming_tasks"] and not todos.load_all_completed_slugs(db)
    assert sync(event, past, dry_run=True)["skipped_past"] == 1
    assert not db.parent.exists()
    db.parent.mkdir()
    db.touch()
    assert todos.load_task_maps(db)[:2] == ({}, {})
    assert not progress()["completed_tasks"]
    assert sync(event, dry_run=True)["inserted"] == 1
    assert db.read_bytes() == b"" and sorted(db.parent.iterdir()) == [db]

    # The dotfiles todo schema includes tasks and focus_state before Canvas runs.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript("""
            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
                title TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0,
                due_epoch INTEGER, has_time INTEGER NOT NULL DEFAULT 0,
                est_mins INTEGER, spent_mins INTEGER NOT NULL DEFAULT 0,
                priority INTEGER NOT NULL DEFAULT 0, tag TEXT NOT NULL DEFAULT '',
                recur TEXT NOT NULL DEFAULT '', collapsed INTEGER NOT NULL DEFAULT 0,
                position INTEGER NOT NULL DEFAULT 0, reminder_uuid TEXT,
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
            );
            CREATE TABLE focus_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                task_id INTEGER, start_epoch INTEGER, end_epoch INTEGER
            );
            INSERT INTO focus_state VALUES (1, 1, 100, 200);
            INSERT INTO tasks (title, tag, reminder_uuid, created_at, updated_at)
            VALUES ('Legacy', 'cs101', 'reminder-1', 0, 0);
        """)
    (assignments / "legacy.md").write_text("# Legacy\n")
    store.reload()
    assert store.courses[0]["assignments"][0]["task_id"] == 1
    assert progress()["upcoming_tasks"][0]["title"] == "Legacy"
    assert sync(dict(event, title="Legacy"), dry_run=True)["updated"] == 1
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='canvas_links'").fetchone()

    assert sync(dict(event, title="Legacy"))["updated"] == 1
    assert sync(event)["updated"] == 1  # same UID, different title
    assert sync(event)["unchanged"] == 1
    updated = dict(event, due_epoch=now + 7200, has_time=0)
    with closing(connect_reader(db, timeout=3.0)) as reader, closing(connect_writer(db)) as writer:
        assert reader.execute("PRAGMA busy_timeout").fetchone()[0] == 3000
        assert writer.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert reader.execute("SELECT due_epoch FROM tasks").fetchone()[0] == event["due_epoch"]
        assert sync(updated)["updated"] == 1
        assert reader.execute("SELECT due_epoch FROM tasks").fetchone()[0] == updated["due_epoch"]
        with writer:
            writer.execute("UPDATE tasks SET completed = 1")
        assert sync(dict(updated, due_epoch=now))["skipped_done"] == 1
        assert progress()["completed_slugs"] == ["linked"]
        assert todos.load_all_completed_slugs(db) == ["linked"]
        assert reader.execute("SELECT due_epoch FROM tasks").fetchone()[0] == updated["due_epoch"]

    linked = assignments / "linked.md"
    linked.write_text("---\nuid: canvas-1\n---\n# A different title\n")
    store.reload()
    item = next(it for it in store.courses[0]["assignments"] if it["path"] == str(linked))
    assert item["task_id"] == 1 and item["completed"]
    store.reopen_task(1)
    assert not progress()["completed_tasks"]
    assert sync(past)["skipped_past"] == 1
    assert sync(past, include_past=True)["inserted"] == 1

    dry = dict(event, title="Dry run", uid="dry")
    before = db.read_bytes(), db.stat().st_mtime_ns
    assert sync(dry, dry_run=True)["inserted"] == 1
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before
    assert "dry" not in todos.load_task_maps(db)[0]

    # Force the link write to fail after the task write.
    with closing(connect_writer(db)) as conn, conn:
        conn.execute("""
            CREATE TRIGGER reject_link BEFORE INSERT ON canvas_links
            WHEN NEW.uid = 'reject' BEGIN SELECT RAISE(ABORT, 'reject link'); END
        """)
    for failed in (dict(event, uid="reject", title="Rollback"),
                   dict(event, uid="reject", title="Renamed", due_epoch=now)):
        try:
            sync(failed)
        except sqlite3.IntegrityError as exc:
            assert "reject link" in str(exc)
        else:
            raise AssertionError("expected the link write to fail")
    assert set(todos.load_task_maps(db)[0]) == {"canvas-1", "canvas-past"}

    assert todos.load_task_maps(db)[0]["canvas-1"]["due_epoch"] == updated["due_epoch"]
    assert not any(key[1] == "cs101: rollback" for key in todos.load_task_maps(db)[1])

    store.create_course("CS202")
    moved = store.move_item_to_course(dict(item, task_id=None), "CS202")
    assert Path(moved).is_file() and not linked.exists()
    with closing(connect_writer(db, foreign_keys=True)) as conn, conn:
        assert tuple(conn.execute(
            "SELECT title, tag, reminder_uuid FROM tasks WHERE id=1"
        ).fetchone()) == ("CS202: Renamed", "CS202", "reminder-1")
        assert tuple(conn.execute(
            "SELECT course, slug FROM canvas_links WHERE uid='canvas-1'"
        ).fetchone()) == ("CS202", "linked")
        conn.execute("INSERT INTO tasks (parent_id,title,created_at,updated_at) VALUES (2,'Child',0,0)")

    with patch.object(desktop, "notify_bar_and_reminders") as notify, redirect_stdout(StringIO()):
        assert archive.archive_course("cs101", "Term", str(classes), db, dry_run=True) == 0
        assert assignments.is_dir() and "canvas-past" in todos.load_task_maps(db)[0]
        notify.assert_not_called()
        assert archive.archive_course("cs101", "Term", str(classes), db) == 0
        notify.assert_called_once_with(sync_reminders=False)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT id FROM tasks").fetchall() == [(1,)]
        assert conn.execute("SELECT uid FROM canvas_links").fetchall() == [("canvas-1",)]
        assert conn.execute("SELECT * FROM focus_state").fetchall() == [(1, 1, 100, 200)]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()

    chat_db = work / "chats.db"
    chat = ChatStore(chat_db)
    sid = chat.create_session("Existing chat")
    sources = [{"citation": "Notes/lecture.md:7", "line": 7}]
    web = [{"title": "Reference", "url": "https://example.invalid"}]
    mid = chat.add_message(sid, "assistant", "Answer", sources=sources, web=web, model="model")
    reopened = ChatStore(chat_db)
    message, = reopened.get_messages(sid)
    assert (message["id"], message["sources"], message["web"], message["model"]) == (mid, sources, web, "model")
    reopened.delete_session(sid)
    with closing(sqlite3.connect(chat_db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0

    embed_db = work / "embeddings.db"
    cache = EmbeddingCache(embed_db)
    cache.store_file_embeddings("file", "one", "hash-a", ["chunk"], [[0.5]])
    cache.store_file_embeddings("file", "two", "hash-b", ["chunk"], [[0.25]])
    cache.store_file_embeddings("file", "one", "hash-c", ["chunk"], [[1.0]])
    cache.close()
    cache = EmbeddingCache(embed_db)
    assert cache.get_file_embeddings("file", "one", "hash-a", 1) is None
    assert cache.get_file_embeddings("file", "one", "hash-c", 1) == [[1.0]]
    assert cache.get_file_embeddings("file", "two", "hash-b", 1) == [[0.25]]
    cache.close()
PY
  then
    ok "todo reads and mutations, rollback, dry-run, chat and vector persistence"
  else
    bad "todo reads and mutations, rollback, dry-run, chat and vector persistence"
  fi
else
  skip "shared SQLite repositories" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Shared vault text, layout, and summary helpers =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, sys.argv[1])
from study_desk.canvas import archive, events
from study_desk.storage.chats import ChatStore
from study_desk.vault import frontmatter, layout, summaries
from study_desk.vault.files import atomic_write_if_changed, file_sha256
from study_desk.vault.notes import preserve_notes_section, retarget_wikilinks

from study_desk.ask.index import VaultIndex
from study_desk.course import controller as course
from study_desk.course.commands import default_term_label
from study_desk.course.store import EXAM_RE

assert EXAM_RE is events.EXAM_RE is layout.EXAM_RE
assert default_term_label is archive.default_term_label is layout.default_term_label

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    classes = work / "Classes"
    cdir = classes / "BIO101"
    store = course.CourseStore(str(classes), str(work / "missing.db"))
    assert store.create_course("BIO101") == "BIO101"

    def put(root, rel, content="Some useful course material.\n"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    title = "Research: topic #2 [draft]"
    assert frontmatter.yaml_str(title) == frontmatter.yaml_scalar(title) == f'"{title}"'
    punctuated = 'A "quote": #2 \\ draft'
    assert frontmatter.yaml_str(punctuated) == frontmatter.yaml_scalar(punctuated)
    assert frontmatter.yaml_str(punctuated) == r'"A \"quote\": #2 \\ draft"'
    header = (
        f"---\ntitle: {frontmatter.yaml_str(title)}\n"
        "tags: [alpha, 'beta']\naliases:\n  - 'First: one'\n  - second\n---\n"
    )
    body = "\n# First topic\nThis passage should cite the original line.\n"
    source = put(cdir, "Notes/lecture.md", header + body)
    meta, raw_body, line = frontmatter.parse_frontmatter(header + body)
    assert (meta["title"], meta["tags"], meta["aliases"]) == (title, "alpha, beta", "First: one, second")
    assert raw_body == body and line == 8
    assert course.ui.parse_frontmatter_and_body(header + body)[1] == body.lstrip("\n")
    index = VaultIndex(str(classes), course="bio101")
    index.build()
    first = next(chunk for chunk in index.chunks if chunk.file_path == str(source))
    assert first.start_line == 9 and first.end_line == 10
    assert first.citation.endswith("(L9-L10)"), first.citation

    section = "## Linked Notes\n\nOriginal\n\n### Nested\n\nDetail\n\n## Next\n\nMore\n"
    doc = put(work, "course-link.md", section)
    kit_doc = put(work, "kit-link.md", section)
    assert store._append_wikilink_under_section(doc, "## Linked Notes", "Notes/New")
    text = doc.read_text()
    assert text.index("### Nested") < text.index("[[Notes/New]]") < text.index("## Next")
    assert course.ui.append_under_section(kit_doc, "## Linked Notes", "New entry", unique_key="New entry")
    assert kit_doc.read_text().index("New entry") < kit_doc.read_text().index("### Nested")
    assert not course.ui.append_under_section(kit_doc, "## Linked Notes", "New entry", unique_key="New entry")
    alias = put(work, "alias.md", section + "\n[[Notes/New|My Alias]]\n")
    old = alias.read_bytes(), alias.stat().st_mtime_ns
    assert not store._append_wikilink_under_section(alias, "## Linked Notes", "Notes/New")
    assert (alias.read_bytes(), alias.stat().st_mtime_ns) == old
    assert retarget_wikilinks("[[Deep/Old|alias]] [[Old]] [[Older]]", "Old", "New") == (
        "[[Deep/New|alias]] [[New]] [[Older]]"
    )
    generated = put(work, "generated.md", "## Linked Notes\n\n- [[Notes/New]]\n\n## My Notes\n\nMy work.\n")
    old = generated.read_bytes(), generated.stat().st_mtime_ns
    assert not atomic_write_if_changed(generated, generated.read_text())
    assert (generated.read_bytes(), generated.stat().st_mtime_ns) == old
    assert "My work." in preserve_notes_section(generated)
    assert "[[Notes/New]]" in preserve_notes_section(generated)
    assert atomic_write_if_changed(generated, "different\n")

    first_note = Path(store.create_dated_note("BIO101", "Unit 2/Observations: draft"))
    second_note = Path(store.create_dated_note("BIO101", "Unit 2/Observations: draft"))
    assert first_note.name == "Observations- draft.md"
    assert second_note.name == "Observations- draft (2).md"
    chat = ChatStore(work / "chats.db")
    sid = chat.create_session("2026-01-01 Observations: draft", course="BIO101")
    chat.add_message(sid, "user", "First turn")
    chat.add_message(sid, "assistant", "Earlier answer")
    chat.add_message(sid, "user", "Second turn")
    chat.add_message(sid, "assistant", "Recent answer", sources=[{"citation": "lecture.md:9"}])
    export = Path(chat.export_session_markdown(sid, classes, work, only_last_turn=True))
    export_bytes = export.read_bytes()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(chat.export_session_markdown, sid, classes, work) for _ in range(2)]
        more = {Path(future.result()).name for future in futures}
    assert more == {"Observations- draft (2).md", "Observations- draft (3).md"}
    assert export.read_bytes() == export_bytes
    assert b"First turn" not in export_bytes and b"lecture.md:9" in export_bytes

    source_snapshot = source.read_bytes(), source.stat().st_mtime_ns
    digest = file_sha256(source)
    canonical = cdir / "AI/summaries/lecture-summary.md"
    dot_ai = cdir / ".ai/summaries/lecture-summary.md"
    notes = cdir / "Notes/lecture-summary.md"

    def summary_text(text, sha=digest):
        return f"---\nsource_sha256: {sha}\n---\n\n{text}\n"

    put(cdir, notes.relative_to(cdir), summary_text("Notes fallback"))
    assert summaries.read_cached_summary(source) == (str(notes), "Notes fallback", True)
    assert store.find_summary_path("BIO101", source) == str(notes)
    put(cdir, dot_ai.relative_to(cdir), summary_text("Hidden fallback"))
    assert summaries.read_cached_summary(source) == (str(dot_ai), "Hidden fallback", True)
    assert store.read_summary("BIO101", source) == "Hidden fallback"
    assert summaries.write_cached_summary(source, "# Canonical\n\nNew summary", "BIO101", "test") == str(canonical)
    assert summaries.read_cached_summary(source) == (str(canonical), "# Canonical\n\nNew summary", True)
    assert store.find_summary_path("BIO101", source) == str(canonical)
    assert course.CourseTUI._summary_is_fresh(canonical, source)
    assert (source.read_bytes(), source.stat().st_mtime_ns) == source_snapshot

    canonical.write_text(summary_text(""))
    assert summaries.read_cached_summary(source) == (str(canonical), "", False)
    assert course.CourseTUI._summary_is_fresh(canonical, source)  # Course checks the header only.
    canonical.write_text(summary_text("Stale", sha="old digest"))
    assert summaries.read_cached_summary(source) == (str(canonical), "Stale", False)
    assert not course.CourseTUI._summary_is_fresh(canonical, source)
    canonical.write_text("---\n" + "# padding\n" * 16 + f"source_sha256: {digest}\n---\n\nBody")
    assert summaries.read_cached_summary(source)[2] and not course.CourseTUI._summary_is_fresh(canonical, source)

    custom = work / "Custom Courses"
    custom_source = put(custom, "MATH/Notes/Lecture.txt")
    custom_store = course.CourseStore(str(custom), str(work / "missing.db"))
    explicit = custom / "MATH/AI/summaries/Lecture-summary.md"
    assert custom_store.summary_path_for("MATH", custom_source) == str(explicit)
    assert summaries.write_cached_summary(custom_source, "Custom", "MATH", "test",
                                          course_dir=str(custom / "MATH")) == str(explicit)
    assert custom_store.find_summary_path("MATH", custom_source) == str(explicit)
    assert summaries.summary_path_for(custom_source) == str(custom_source.with_name("Lecture-summary.md"))

    outside = put(work, "outside/data.txt")
    adjacent = outside.with_name("data-summary.md")
    assert summaries.write_cached_summary(outside, "Adjacent summary", "", "test") == str(adjacent)
    assert summaries.read_cached_summary(outside)[2]

    # The scoped index stays shallow. The browser includes nested notes,
    # transcripts and exports, with its own extension and cache exclusions.
    for rel in (
        "Assignments/exam.md", "Assignments/nested/ignored.md", "Notes/memo.txt",
        "Notes/Unit/nested.md", "Notes/.hidden/private.md", "Notes/Unit/old-summary.md",
        "Transcripts/root.md", "Transcripts/nested/lecture.srt", "Files/readme.md",
        "Files/captions.srt", "Files/nested/ignored.txt", "AI/Folder/chat.md",
        "AI/summaries/hidden-summary.md",
    ):
        put(cdir, rel)
    index.build()
    store.reload()
    scanned = {Path(item.file_path).relative_to(cdir).as_posix() for item in index.files}
    assert scanned == {
        "Index.md", "Assignments/exam.md", "Notes/lecture.md", "Notes/lecture-summary.md",
        "Notes/memo.txt", "Transcripts/root.md", "Files/readme.md",
    }
    record, = store.courses
    browser = {
        Path(item["path"]).relative_to(cdir).as_posix()
        for field in ("docs", "assignments", "exams", "notes", "transcripts", "ai_chats")
        for item in record[field]
    }
    assert browser == {
        "Index.md", "Assignments/exam.md", "Notes/lecture.md", "Notes/memo.txt",
        "Notes/Unit/nested.md", f"Notes/Unit 2/{first_note.name}", f"Notes/Unit 2/{second_note.name}",
        "Transcripts/root.md", "Transcripts/nested/lecture.srt", "Files/captions.srt",
        "AI/Folder/chat.md", f"AI/{export.name}", *(f"AI/{name}" for name in more),
    }
PY
  then
    ok "vault metadata, citation lines, links, collisions, layout and summary fallbacks"
  else
    bad "vault metadata, citation lines, links, collisions, layout and summary fallbacks"
  fi
else
  skip "vault text, layout and summary helpers" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Canvas feed, vault, and command regressions =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" <<'PY'
import datetime
import hashlib
import os
import sys
import time
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
from study_desk.canvas.events import assign_unique_slugs, parse_course_aliases, parse_ics_events
from study_desk.canvas.html import html_to_markdown

feed = r"""BEGIN:VCALENDAR
BEGIN:VEVENT
UID:exam\,one
SUMMARY:Midterm [Data Structures]
DTSTART;TZID="America/Phoenix":20300501T090000
DESCRIPTION:Fallback https://canvas.example/assignments/1.
X-ALT-DESC;FMTTYPE=text/html:<p>Read <strong>chapter
\t 1</strong> &amp; review.</p>
END:VEVENT
BEGIN:VEVENT
UID:exam-two
SUMMARY:CS310: Midterm!
DTSTART;VALUE=DATE:20300502
DESCRIPTION:First\nSecond\, with\; punctuation and \\backslash.
END:VEVENT
BEGIN:VEVENT
UID:lab
SUMMARY:MAT210: Lab
DTEND:20300503T123456Z
URL:https://canvas.example/assignments/2
DESCRIPTION:<p>HTML fallback</p>
END:VEVENT
BEGIN:VEVENT
UID:other
SUMMARY:MAT210: Midterm!
END:VEVENT
END:VCALENDAR
""".replace("\\t", "\t").replace("\n", "\r\n")
aliases = parse_course_aliases('{"Data Structures":"CSE310", "CS310":"CSE310"}')
assert parse_course_aliases("Data Structures=CSE310;CS310=CSE310") == aliases
try:
    with patch.dict(os.environ, TZ="UTC"):
        time.tzset()
        events = parse_ics_events(feed, aliases)
finally:
    time.tzset()

first, collision, utc, other_course = events
assert (first["uid"], first["course"], first["title"], first["kind"]) == (
    "exam,one", "CSE310", "Midterm", "exam"
)
assert first["due_iso"] == "2030-05-01T16:00" and first["has_time"] == 1
assert first["url"] == "https://canvas.example/assignments/1"
assert first["body_md"] == "Read **chapter 1** & review."
assert (collision["course"], collision["due_iso"], collision["has_time"]) == ("CSE310", "2030-05-02", 0)
assert collision["due_epoch"] == datetime.datetime(2030, 5, 2, 23, 59, tzinfo=datetime.timezone.utc).timestamp()
assert collision["body_md"] == "First\nSecond, with; punctuation and \\backslash."
assert utc["due_iso"] == "2030-05-03T12:34" and utc["has_time"] == 1
assert utc["due_epoch"] == datetime.datetime(2030, 5, 3, 12, 34, 56, tzinfo=datetime.timezone.utc).timestamp()
assert utc["kind"] == "assignment" and utc["body_md"] == "HTML fallback"
assert other_course["due_epoch"] is None
assign_unique_slugs(events)
suffix = hashlib.sha1(b"exam-two").hexdigest()[:6]
assert [ev["slug"] for ev in events] == ["midterm", f"midterm-{suffix}", "lab", "midterm"]
assert html_to_markdown(
    '<style>hidden</style><h2>Unit 1</h2><ol><li><em>Read</em></li>'
    '<li><a href="https://canvas.example">Open</a></li></ol><pre>x &lt; 2</pre>'
) == "## Unit 1\n\n1. *Read*\n2. [Open](https://canvas.example)\n\n```\nx < 2\n```"
PY
  then
    ok "Canvas ICS normalization, slug collisions, and HTML conversion"
  else
    bad "Canvas ICS normalization, slug collisions, and HTML conversion"
  fi

  if python3 -IB - "$ROOT" <<'PY'
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "tests")]
from study_desk.canvas import cli, syllabus
from study_desk.course.store import CourseStore
from study_desk.integrations import desktop
from study_desk.storage.todos import load_task_maps
from tui_probe import Scene

feed = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:exam-fixture
SUMMARY:REL321: Midterm
DESCRIPTION:Read chapter 2.
END:VEVENT
BEGIN:VEVENT
UID:lab-fixture
SUMMARY:CSE310: Lab 1
END:VEVENT
END:VCALENDAR
"""
courses = [{"id": 42, "course_code": "REL 321", "name": "Religion",
            "syllabus_body": "<p>Read <strong>chapters 1 and 2</strong>.</p>"}]
modules = [{"name": "Week 1", "items": [
    {"title": "Reading", "type": "Page", "html_url": "https://canvas.example/reading"},
    {"title": "Review"},
]}, {"name": "Week 2"}]
url = "https://canvas.example"
feed_url = f"{url}/calendar.ics"
courses_url = f"{url}/api/v1/courses?enrollment_state=active&include[]=syllabus_body&per_page=50"
modules_url = f"{url}/api/v1/courses/42/modules?include[]=items&per_page=50"
responses = {
    feed_url: feed.encode(),
    courses_url: json.dumps(courses).encode(),
    modules_url: json.dumps(modules).encode(),
}

def fetch(request, timeout):
    assert timeout == 20 and request.get_header("User-agent") == "canvas-sync/1.0"
    if request.full_url != feed_url:
        assert request.get_header("Authorization") == "Bearer fixture"
        assert request.get_header("Accept") == "application/json"
    response = responses[request.full_url]
    if isinstance(response, Exception):
        raise response
    return BytesIO(response)

def invoke(*args):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main(list(args))
    return status, out.getvalue(), err.getvalue()

def files_snapshot(folder):
    return {path.relative_to(folder): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in folder.rglob("*") if path.is_file()}

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    config = work / "config" / "config.env"
    env = {"HOME": tmp, "PATH": os.environ["PATH"]}
    launcher = work / "canvas-sync"
    launcher.symlink_to(root / "bin/canvas-sync")
    initialized = subprocess.run([str(launcher), "--config", str(config), "--init"],
                                 cwd=tmp, env=env, capture_output=True, text=True, timeout=15)
    assert initialized.returncode == 0 and "Created config template" in initialized.stdout, initialized
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert stat.S_IMODE(config.parent.stat().st_mode) == 0o700
    assert 'CANVAS_ICS_URL=""' in config.read_text()
    config.write_text("# Custom config\n")
    with patch.dict(os.environ, env, clear=True):
        args = ("--config", str(config))
        assert "left untouched" in invoke(*args, "--init")[1]
        assert config.read_text() == "# Custom config\n"

        scene = Scene.make_vault(tmp)
        classes = Path(scene["classes"])
        rel = classes / "REL321"
        db = work / "db" / "todos.db"
        paths = (*args, "--vault-dir", str(classes), "--db-path", str(db))
        before = files_snapshot(classes)
        assert "CANVAS_ICS_URL is not set" in invoke(*paths)[2]
        failures = [
            (("--ics-file", str(work / "missing.ics")), "ICS file not found"),
            (("--archive", "MISSING"), "course folder not found"),
            (("--import-syllabus", "REL321", str(work / "missing.pdf")), "syllabus file not found"),
        ]
        for flags, message in failures:
            code, out, err = invoke(*paths, *flags)
            assert code == 1 and out == "" and message in err, (code, out, err)
        invalid = subprocess.run([str(launcher), "--not-an-option"], cwd=tmp, env=env,
                                 capture_output=True, text=True, timeout=15)
        assert invalid.returncode == 2 and "unrecognized arguments" in invalid.stderr
        assert invoke(*paths)[0] == 1
        assert files_snapshot(classes) == before and not db.parent.exists()

        config.write_text(f"CANVAS_ICS_URL={feed_url}\nCANVAS_BASE_URL={url}\nCANVAS_API_TOKEN=fixture\n")
        pdf = work / "Local Syllabus.pdf"
        pdf.write_bytes(b"%PDF-1.4\nBT (Office hours) Tj ET\n")
        fake_pdftotext = work / "pdftotext"
        fake_pdftotext.touch(mode=0o700)
        with patch.object(syllabus, "PDFTOTEXT_BIN", str(fake_pdftotext)), patch(
            "subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="Office hours\fGrading")
        ) as extractor:
            flags = ("--import-syllabus", "rel321", f'"{pdf}"')
            code, out, err = invoke(*paths, *flags, "--dry-run")
            assert code == 0 and out.startswith("[DRY RUN]") and not err
            assert files_snapshot(classes) == before
            code, out, err = invoke(*paths, *flags)
            assert code == 0 and out.startswith("Imported syllabus for REL321:") and not err
            assert extractor.call_args.args[0] == [str(fake_pdftotext), "-layout", str(pdf), "-"]
        syl = Path(scene["syllabus"])
        assert "Office hours\n\n---\n\nGrading" in syl.read_text()
        assert stat.S_IMODE(syl.stat().st_mode) == 0o444
        assert (rel / "Files" / pdf.name).read_bytes() == pdf.read_bytes()

        notes = "## My Notes\n\nKeep this thought.\n\n## Linked Notes\n\n- [[Notes/ritual]]\n"
        syl.chmod(0o600)
        syl.write_text(syl.read_text().split("## My Notes")[0] + notes)
        before = files_snapshot(classes)
        bar, todo = work / "sketchybar", work / "todo"
        for app in (bar, todo):
            app.touch(mode=0o700)
        notify = partial(desktop.notify_bar_and_reminders, bar=str(bar), todo_candidates=(str(todo),))
        with patch("urllib.request.urlopen", side_effect=fetch) as http, patch(
            "subprocess.run"
        ) as process, patch.object(desktop, "notify_bar_and_reminders", notify):
            code, out, err = invoke(*paths, "--dry-run")
            assert (code, out, err) == (
                0, "[DRY RUN] Synced 2 events across 2 course(s): "
                "+2 new, ~0 updated, 0 past skipped, 6 vault file(s) written\n", ""
            )
            assert files_snapshot(classes) == before and not db.parent.exists()
            process.assert_not_called()

            code, out, err = invoke(*paths, "--no-reminders")
            assert code == 0 and "6 vault file(s) written" in out and not err
            assert [call.args[0] for call in process.call_args_list] == [[str(bar), "--trigger", "todo_updated"]]
            process.reset_mock()
            assert "Read **chapters 1 and 2**." in syl.read_text() and syl.read_text().endswith(notes)
            mod = (rel / "Modules.md").read_text()
            assert "- [Reading](https://canvas.example/reading) (Page)" in mod and "- _(No items)_" in mod
            index = (rel / "Index.md").read_text()
            assert "[[Syllabus]]" in index and "[[Modules]]" in index and "[[Assignments/midterm|Midterm]]" in index

            before = files_snapshot(classes)
            code, out, err = invoke(*paths)
            assert code == 0 and "+0 new, ~0 updated" in out and "0 vault file(s) written" in out and not err
            assert files_snapshot(classes) == before
            process.assert_not_called()

            assignment = rel / "Assignments" / "midterm.md"
            assignment.write_text(assignment.read_text().split("## My Notes")[0] + notes)
            local = work / "calendar.ics"
            local.write_text(feed.replace("chapter 2", "chapter 3"))
            http.reset_mock()
            code, out, err = invoke(*paths, "--ics-file", str(local), "--quiet")
            assert code == 0 and out.count("\n") == 1 and "1 vault file(s) written" in out and not err
            assert "Read chapter 3." in assignment.read_text() and assignment.read_text().endswith(notes)
            http.assert_not_called()

            course = CourseStore(str(classes), str(db))
            course.reload()
            rel_course = next(c for c in course.courses if c["name"] == "REL321")
            exam, = rel_course["exams"]
            assert exam["title"] == "Midterm" and exam["task_id"]
            assert {"Index", "Modules", "Syllabus"} <= {doc["title"] for doc in rel_course["docs"]}

            responses[modules_url] = URLError("fixture API unavailable")
            code, out, err = invoke(*paths, "--dry-run")
            assert code == 0 and "Modules fetch failed for REL321" in err
            assert invoke(*paths, "--dry-run", "--quiet") == (0, out, "")
            responses[feed_url] = URLError("fixture feed unavailable")
            code, out, err = invoke(*paths)
            assert code == 1 and out == "" and "failed to fetch ICS feed" in err

            note = Path(scene["ritual"])
            note.write_text(note.read_text() + "\n## Linked Assignments\n\n- [[Assignments/midterm]]\n")
            archive_flags = ("--archive", "rel321", "--term", "Fall 2030")
            archive = classes.parent / "Archive" / "Fall-2030" / "REL321"
            before = files_snapshot(classes)
            db_before = files_snapshot(db.parent)
            code, out, err = invoke(*paths, *archive_flags, "--dry-run")
            assert code == 0 and out.startswith("[DRY RUN]") and not err
            assert files_snapshot(classes) == before and files_snapshot(db.parent) == db_before
            assert not archive.exists()
            process.assert_not_called()

            code, out, err = invoke(*paths, *archive_flags)
            assert code == 0 and "removed 1 task(s)" in out and not err
            assert not rel.exists() and (archive / "Syllabus.md").is_file() and (archive / "Files" / pdf.name).is_file()
            assert (archive / "Modules.md").is_file() and (archive / "Index.md").is_file()
            assert not (archive / "Assignments").exists()
            assert "[[Assignments/" not in (archive / "Notes" / note.name).read_text()
            assert set(load_task_maps(db)[0]) == {"lab-fixture"}
            assert [call.args[0] for call in process.call_args_list] == [[str(bar), "--trigger", "todo_updated"]]
PY
  then
    ok "Canvas REST and PDF fixtures, vault resync, CLI options, and archive"
  else
    bad "Canvas REST and PDF fixtures, vault resync, CLI options, and archive"
  fi
else
  skip "Canvas feed, vault, and command regressions" "python3 not available"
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


from study_desk.course import controller as course_mod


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
    ui.LEGACY_STATE_UI_PREFS_PATH = os.path.join(tmp, "legacy-state.json")
    course_mod.CONFIG_ENV_PATH = os.path.join(tmp, "course-config.env")
    ui.detect_vault_dir = lambda: scene["classes"]
    ui.detect_todos_db = lambda: os.path.join(tmp, "todos.db")
    hooks = dict.fromkeys(ui.OS_HOOK_KEYS, False)
    ui.detect_os_hooks = lambda: dict(hooks)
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
    # The banner must be clean printable block art.
    art_joined = "".join(course_mod.CourseTUI.HOME_ART)
    assert "\ufffd" not in art_joined
    assert all(ch.isprintable() for line in course_mod.CourseTUI.HOME_ART for ch in line)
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
    for enabled, expected in ((True, "[read-only]"), (False, "[headless] obsidian: Syllabus.md")):
        hooks["windowing"] = enabled
        window_screen = tui_probe.RecordingScreen(34, 120)
        window_ct = course_mod.CourseTUI(window_screen, scene["classes"], os.path.join(tmp, "todos.db"))
        assert window_ct.windowing_enabled is enabled
        window_ct._open_path(scene["syllabus"], 1, "tile")
        assert window_ct.status_msg.startswith(expected), window_ct.status_msg
        if enabled:
            assert "press ! to edit anyway" in window_ct.status_msg
        assert window_ct._readonly_guard(scene["syllabus"], force_edit=True) is False
        window_ct._open_path(scene["syllabus"], 1, "inline", force_edit=True)
        assert window_ct.status_msg == "[headless] inline: Syllabus.md", window_ct.status_msg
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
echo "== Telescope, Course commands, actions and CLI =="
if python3 -IB - "$ROOT" <<'PY'
from contextlib import redirect_stdout
import curses
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "tests")]
from tui_probe import RecordingScreen, Scene, stub_curses
from study_desk.course import cli, commands, controller, imports, search, ui
from study_desk.course.telescope import open_telescope
from study_desk.ui import terminal

stub_curses()
with tempfile.TemporaryDirectory() as tmp:
    scene = Scene.make_vault(tmp)
    classes = Path(scene["classes"])
    db = str(Path(tmp) / "todo.db")
    screen = RecordingScreen(34, 120)
    hub = controller.CourseTUI(screen, str(classes), db)
    hub.course_idx = next(i for i, c in enumerate(hub.store.courses, 1) if c["name"] == "REL321")
    hub.show_preview = True
    assert hub._select_path(scene["ritual"])
    hub.pane = 2
    scopes, start_scope = hub._telescope_scopes()
    assert scopes == ["file", "course", "vault"] and start_scope == 0

    # Scope changes search immediately. Query edits give queued keys 120 ms.
    events = iter(["\t", "v", "o", curses.KEY_RESIZE, "\t", "\t", "\x0f"])
    reads = []
    redraw = Mock()
    picked = Mock()

    def read_key(screen, **kwargs):
        reads.append(screen.last_timeout)
        key = next(events)
        if key == curses.KEY_RESIZE:
            screen.w = 108
        return key

    def fake_rg(argv, **kwargs):
        assert screen.last_timeout == -1
        query, target = argv[-2:]
        assert query == "vo"
        if target == scene["ritual"]:
            return SimpleNamespace(stdout="5:vo matches here\n")
        return SimpleNamespace(stdout=f"{scene['ritual']}:5:vo matches here\n")

    with patch.object(ui, "read_key", side_effect=read_key), patch.object(
        search, "_find_exec", return_value="/fixture/rg"
    ), patch.object(search.subprocess, "run", side_effect=fake_rg) as grep:
        open_telescope(
            screen, mode="grep", scopes=scopes, scope_idx=start_scope,
            collect_files=hub._collect_telescope_files, grep_files=hub._run_telescope_grep,
            draw_backdrop=redraw, open_result=picked,
        )
    assert reads == [-1, -1, 120, 120, -1, -1, -1]
    assert screen.last_timeout == -1 and redraw.call_count == 2
    assert [invocation.args[0][-1] for invocation in grep.call_args_list] == [
        str(classes / "REL321"), hub._vault_root(), scene["ritual"],
    ]
    result, mode = picked.call_args.args
    assert result["path"] == scene["ritual"] and result["line_no"] == 5 and mode == "inline"

    # The keyboard and Which-Key use the same actions.
    hub.pane = 1
    hub.show_preview = False
    hub._dispatch_palette_action("toggle_preview")
    from_palette = hub.show_preview
    hub.show_preview = False
    hub._read_key = Mock(side_effect=["p", "__FOCUS_OUT__", "__FOCUS_IN__", "q"])
    with patch.object(hub.store, "reload", wraps=hub.store.reload) as reload_store, patch.object(
        hub.store, "has_external_changes", return_value=False
    ) as changed, patch.object(controller, "set_focus_reporting") as focus:
        hub.run()
        assert hub.show_preview == from_palette
        changed.assert_called_once_with()
        reload_store.assert_not_called()
        assert focus.call_args_list == [call(True), call(False)]
    assert screen.last_timeout == -1

    # Recorded Enter, mouse, and resize dispatch for selecting expandable rows.
    hub.pane = 1
    hub.class_preview_limit = 5
    for i in range(8):
        (classes / f"REL321/Notes/Item {i}.md").write_text(f"# Item {i}\n")
    hub.store.reload()
    for kind in ("load_more", "folder", "section_toggle"):
        hub.item_idx = next(i for i, row in enumerate(hub._middle_rows()) if
                            row["kind"] == kind and (kind == "folder" or row["section"] == "notes"))
        before = hub._middle_rows()
        if kind == "section_toggle":
            hub.draw()
            rect = next((y, x) for y in range(2, screen.h - 2) for x in range(screen.w)
                        if hub.hits.hit(y, x) == ("select_middle", hub.item_idx))
            y, x = rect
            event = ("MOUSE", (x, y, ui.BUTTON1_DOUBLE_CLICKED))
        else:
            event = "\n"
        hub._read_key = Mock(side_effect=[curses.KEY_RESIZE, event, "q"])
        hub.run()
        assert hub._middle_rows() != before
        if kind == "section_toggle":
            hub._dispatch_palette_action("open_default")

    hub.windowing_enabled = False
    hub.open_mode = "tile"
    assert hub._select_path(scene["syllabus"])
    with patch.object(ui, "open_document", return_value=("inline", "")) as opener, patch.object(
        hub, "_open_in_editor"
    ) as editor:
        hub._dispatch_palette_action("force_edit")
        assert opener.call_args.args[:2] == (scene["syllabus"], "inline")
        editor.assert_called_once_with(scene["syllabus"], 1, force_edit=True)
        hub._dispatch_palette_action("open_inline")
        editor.assert_called_once()
        assert "[read-only]" in hub.status_msg
        hub._open_path(str(classes / "REL321" / "gone.md"), mode="inline")
        assert hub.status_msg == "File not found: gone.md"
        opener.assert_called_once()

    target = classes / "REL321/Assignments/linked.md"
    target.parent.mkdir(exist_ok=True)
    target.write_text("# Linked\n")
    from study_desk.course import notes
    append = notes.append_wikilink_under_section
    with patch.object(notes, "append_wikilink_under_section") as links:
        def partial(path, heading, link):
            if path == str(target):
                raise PermissionError
            return append(path, heading, link)
        links.side_effect = partial
        try:
            hub.store.link_note_and_assignment(scene["ritual"], str(target))
        except PermissionError:
            pass
        else:
            raise AssertionError("Expected the second link to fail")
    assert hub.store.link_note_and_assignment(scene["ritual"], str(target)) == (False, True)
    assert hub.store.link_note_and_assignment(scene["ritual"], str(target)) == (False, False)

    env_args = ["--vault-dir", str(classes), "--db-path", db]
    hub.reminders_enabled = False
    with patch.object(commands, "_find_exec", side_effect=lambda candidates: candidates[0]), patch.object(
        commands.subprocess, "run", return_value=SimpleNamespace(stdout="", stderr="", returncode=0)
    ) as run, patch.object(hub.store, "reload", wraps=hub.store.reload) as reload_store:
        hub._run_canvas_sync()
        assert run.call_args.args[0] == [commands.CANVAS_SYNC_CANDIDATES[0], "--quiet", *env_args, "--no-reminders"]
        reload_store.assert_called_once()
        assert "/opt/homebrew/bin" in run.call_args.kwargs["env"]["PATH"]
        run.side_effect = OSError("unavailable")
        hub._run_canvas_sync()
        assert "canvas-sync failed" in hub.status_msg and reload_store.call_count == 2

    with patch.object(commands, "_find_exec", side_effect=lambda candidates: candidates[0]), patch.object(
        hub, "_run_cmd_inline", return_value=True
    ) as inline, patch.object(hub, "_launch_cmd_in_tiled_ghostty") as window, patch.object(
        hub, "_pick_from_list", side_effect=["inline_notes", "file", "inline", "file"]
    ):
        hub._run_lecturedl()
        assert inline.call_args.args[0] == [
            commands.LECTUREDL_CANDIDATES[0], "--course", "REL321",
            "--transcript-dir", str(classes / "REL321/Notes"),
        ]
        hub._run_vault_ask(quiz=True, web=True)
        assert inline.call_args.args[0] == [
            commands.VAULT_ASK_CANDIDATES[0], *env_args, "--course", "REL321",
            "--file", scene["syllabus"], "--quiz", "--web",
        ]
        hub._run_vault_ai(web=True)
        assert window.call_args.args[0] == [
            commands.VAULT_AI_CANDIDATES[0], *env_args, "--course", "REL321",
            "--file", scene["syllabus"], "--web",
        ]

    hub.show_home = True
    with patch.object(ui, "path_picker_loop", return_value="/fixture/lecture.mov"), patch.object(
        ui, "confirm_loop", return_value=True
    ), patch.object(hub, "_pick_from_list", side_effect=["REL321", "lecture"]), patch.object(
        imports, "_find_exec", return_value="/fixture/lecturedl"
    ), patch.object(hub, "_run_cmd_inline", return_value=False) as inline, patch.object(
        hub, "_start_background_summary"
    ) as enqueue:
        hub._run_upload_import()
        assert inline.call_args.args[0] == [
            "/fixture/lecturedl", "transcribe", "/fixture/lecture.mov", "--course", "REL321",
            "--transcript-dir", str(classes / "REL321/Transcripts"),
        ]
        enqueue.assert_not_called()
        assert hub.show_home

    task = {"kind": "assignment", "completed": False, "title": "Test task"}
    with patch.object(hub, "_selected_middle_item", return_value=task), patch.object(
        hub.store, "ensure_task_row", return_value=19
    ), patch.object(hub.store, "reopen_task") as reopen, patch.object(
        commands, "_find_exec", side_effect=lambda candidates: candidates[0]
    ), patch.object(commands.subprocess, "run") as run, patch.object(
        commands.desktop, "trigger_todo_updated"
    ) as bar, patch.object(commands.desktop, "sync_todo_reminders") as sync_reminders:
        hub._set_study_intention()
        assert run.call_args.args[0] == [commands.TOGGLE_STUDY_CANDIDATES[0], "set_intent_task", "19"]
        hub._toggle_done()
        assert run.call_args.args[0] == [commands.TODO_CANDIDATES[0], "done", "19"]
        run.side_effect = subprocess.CalledProcessError(2, ["todo"])
        hub._toggle_done()
        assert "todo done failed" in hub.status_msg
        task["completed"] = True
        hub.store.sketchybar_enabled = False
        hub._toggle_done()
        reopen.assert_called_once_with(19)
        bar.assert_not_called()
        sync_reminders.assert_not_called()
        hub.store.sketchybar_enabled = True
        hub._toggle_done()
        bar.assert_called_once_with(commands.SKETCHYBAR_CANDIDATES[0])

    with patch.object(terminal, "set_focus_reporting") as focus, patch.object(
        curses, "endwin"
    ) as endwin, patch.object(commands.documents, "run_inline_command", side_effect=OSError("missing")), patch.object(
        hub.store, "reload", wraps=hub.store.reload
    ) as reload_store:
        assert not hub._run_cmd_inline(["missing"], tmp, "Fixture", pause=False)
        assert hub.status_msg == "Fixture error: missing"
        assert focus.call_args_list == [call(False), call(True)]
        endwin.assert_called_once()
        reload_store.assert_called_once()

    with patch.object(cli.signal, "signal"), patch.object(cli.ui, "sanitize_curses_term"), patch.object(
        cli.curses, "wrapper", side_effect=lambda callback: callback(screen)
    ) as wrapper, patch.object(cli.sys.stdin, "isatty", return_value=True), patch.object(
        cli.os, "isatty", return_value=True
    ), patch.object(controller.CourseTUI, "run", autospec=True) as run:
        assert cli.main([*env_args, "--course", "rel321"]) == 0
        chosen = run.call_args.args[0]
        assert not chosen.show_home and chosen._active_course()["name"] == "REL321" and chosen.pane == 1
        assert cli.main([*env_args, "--course", "rel321", "--home"]) == 0
        assert run.call_args.args[0].show_home
        wrapper.reset_mock()
        with patch.object(cli.os, "isatty", return_value=False):
            assert cli.main(env_args) == 0
        wrapper.assert_not_called()
        old = classes / "REL321/Notes/2025-01-01-legacy.md"
        old.write_text("# Legacy\n")
        with redirect_stdout(StringIO()) as output:
            assert cli.main([*env_args, "--migrate-note-titles"]) == 0
        assert old.is_file() and "(dry run)" in output.getvalue()
        wrapper.assert_not_called()
PY
then
  ok "Telescope, Course commands, actions and CLI"
else
  bad "Telescope, Course commands, actions and CLI"
fi

echo "== Shared UI and desktop integration regressions =="
if command -v python3 >/dev/null 2>&1; then
  if python3 -IB - "$ROOT" "${DOTFILES_DIR:-$HOME/dotfiles}" <<'PY'
import ast
import curses
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import URLError

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "tests")]
from study_desk.canvas import cli as canvas, sync
from study_desk.integrations import desktop, documents
from study_desk.integrations.tools import load_study_ui
from study_desk.ui import markdown, terminal, theme, widgets
from tui_probe import RecordingScreen, Scene, stub_curses

os.environ["STUDY_DESK_NO_PROBE"] = "1"
ui = load_study_ui(str(root / "bin"))
from study_desk.course import commands, controller as course
from study_desk.chat import cli as chat
assert ui.PAIR_IDS is theme.PAIR_IDS and ui.markdown_rows is markdown.markdown_rows

# RecordingScreen normally simulates an empty nonblocking queue. These events
# deliberately arrive during the escape lookahead, and resize before dispatch.
class FrameScreen(RecordingScreen):
    def __init__(self, keys=(), h=26, w=58):
        super().__init__(h, w)
        self.keys = list(keys)
        self.frames = []

    def get_wch(self):
        if not self.keys:
            raise curses.error("no input")
        key = self.keys.pop(0)
        if key == curses.KEY_RESIZE:
            self.h, self.w = 30, 68
        return key

    def ungetch(self, key):
        self.keys.insert(0, key)

    def refresh(self):
        self.frames.append((self.h, self.w, dict(self.cells)))


for colors in (8, 256):
    pairs = stub_curses(colors)
    assert ui.init_theme("missing-theme") == "terminal"
    terminal_pairs = dict(pairs)
    assert ui.special("status") & curses.A_REVERSE
    assert ui.special("status_accent") & curses.A_REVERSE
    assert not ui.special("footer") & curses.A_REVERSE
    previews = []
    screen = FrameScreen([curses.KEY_DOWN, "\x1b"])
    saved = Mock()
    assert widgets.theme_picker_loop(
        screen, lambda: previews.append(dict(pairs)), saved, "terminal"
    ) is None
    saved.assert_not_called()
    catppuccin = theme.pair_spec("catppuccin-mocha", use_256=(colors == 256))
    assert previews == [terminal_pairs, {theme.PAIR_IDS[k]: v for k, v in catppuccin.items()}]
    assert (previews[0] == previews[1]) == (colors == 8)
    assert pairs == terminal_pairs and ui._ACTIVE_THEME == "terminal"
    screen.keys = [curses.KEY_DOWN, "\n"]
    assert ui.theme_picker_loop(screen, lambda: None, saved, "terminal") == "catppuccin-mocha"
    saved.assert_called_once_with("catppuccin-mocha")
    assert not ui.special("status") & curses.A_REVERSE
    assert all(-1 <= c < colors for pair in pairs.values() for c in pair)

adapter = Path(sys.argv[2]) / "lib/theme/adapters.py"
if adapter.is_file():
    tree = ast.parse(adapter.read_text(encoding="utf-8"))
    names = next(ast.literal_eval(node.value) for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                 and node.targets[0].id == "STUDY_DESK_VALID_THEMES")
    assert tuple(ui.THEME_NAMES) == names

# Preview and chat paint the same wrapped citation with the requested surface.
text = "One two three four [12] and [W3]"
rows = ui.markdown_rows(text, 16)
assert [row for row, _ in rows] == ["One two three", "four [12] and", "[W3]"]
preview, conversation = RecordingScreen(), RecordingScreen()
info = ui.render_markdown_lines(preview, text, 1, 3, 4, 16, surface="panel")
assert info["total_lines"] == 3
for offset, (_, spans) in enumerate(rows):
    ui.render_spans(conversation, 1 + offset, 3, 16, spans, surface="panel")
assert preview.cells == conversation.cells
assert preview.cells[(2, 8)] == ("[", ui.attr("badge", "panel", bold=True))
assert preview.cells[(3, 3)] == ("[", ui.attr("badge", "panel", bold=True))
assert preview.cells[(2, 3)] == ("f", ui.attr("text", "panel"))

screen = FrameScreen([curses.KEY_MOUSE])
with patch.object(curses, "getmouse", return_value=(0, 5, 4, 0, ui.BUTTON1_CLICKED)):
    assert ui.read_key(screen) == ("MOUSE", (5, 4, ui.BUTTON1_CLICKED))
from study_desk.chat.views import mouse_target

state = SimpleNamespace(_pane_bounds={1: (2, 3, 3, 3), 2: (2, 7, 3, 4)}, pane=0)
for y, x, expected in [(2, 3, 1), (4, 5, 1), (4, 6, 0), (4, 7, 2), (5, 5, 0), (1, 3, 0)]:
    assert course.CourseTUI._hovered_pane(state, y, x) == expected
    assert mouse_target(state._pane_bounds, None, state.pane, y, x, ui.BUTTON4_PRESSED) == (
        "scroll", (expected, -1)
    )
screen = FrameScreen(["\x1b", "j", "\x1b", "[", "I", "\x1b", "["])
with patch.object(curses, "unget_wch", side_effect=lambda key: screen.keys.insert(0, key)):
    assert terminal.read_key(screen) == "\x1b" and screen.last_timeout == -1
    assert terminal.read_key(screen) == "j"
    state = SimpleNamespace(stdscr=screen, streaming=True)
    state._restore_timeout = lambda: chat.VaultAITUI._restore_timeout(state)
    assert chat.VaultAITUI._read_key(state) == "__FOCUS_IN__" and screen.last_timeout == 50
    assert chat.VaultAITUI._read_key(state) == "__ESC_SEQ__" and screen.last_timeout == 50

# Record every sheet refresh, including repeated frames at the same size.
screen = FrameScreen([curses.KEY_DOWN, curses.KEY_RESIZE, "\x1b"])
backdrops = {}

def draw_backdrop():
    screen.erase()
    h, w = screen.getmaxyx()
    for y in range(h - 2):
        ui.safe_addnstr(screen, y, 0, "x" * w, w, ui.attr("text", "base"))
    ui.draw_bottom_bars(screen, [("q", "Quit")], "Ready")
    backdrops[(h, w)] = dict(screen.cells)

draw = Mock(side_effect=draw_backdrop)
assert ui.picker_loop(screen, "Pick", [("First", 1), ("Second", 2)], draw_bg=draw) is None
assert draw.call_count == 2 and len(screen.frames) == 3
for h, w, cells in screen.frames:
    y0 = ui.sheet_origin(h, ui.draw_sheet_geometry(h, 2))
    assert cells[(h - 3, 0)][0] == "╰" and cells[(h - 3, w - 1)][0] == "╯"
    assert all(cells[(y, x)] == backdrops[(h, w)][(y, x)]
               for y in range(y0) for x in range(w))
    assert {p: cell for p, cell in cells.items() if p[0] >= h - 2} == {
        p: cell for p, cell in backdrops[(h, w)].items() if p[0] >= h - 2
    }
for key in ("\n", "n", " ", "\x1b", "y", "Y"):
    screen = FrameScreen([curses.KEY_RESIZE, key])
    assert ui.confirm_loop(screen, "Delete chat?", "Remove this chat") == (key in "yY")
    assert len(screen.frames) == 2

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    scene = Scene.make_vault(tmp)
    relocated = Scene.make_vault(str(work / "other"))["classes"]
    todo_db = str(work / "todos.db")
    ui.DEFAULT_UI_PREFS_PATH = str(work / "ui.json")
    ui.LEGACY_STATE_UI_PREFS_PATH = str(work / "old-state.json")
    ui.LEGACY_UI_PREFS_PATH = str(work / "old-config.json")
    course.CONFIG_ENV_PATH = str(work / "course.env")
    assert ui.save_ui_prefs({"vault_dir": scene["classes"], "todos_db": todo_db})
    saved_prefs = (work / "ui.json").read_bytes()
    hub = course.CourseTUI(FrameScreen(), scene["classes"], todo_db)
    vault = chat.VaultAITUI(FrameScreen(), scene["classes"], scene["concepts"], todo_db,
                           str(work / "chats.db"), str(work / "emb.db"), "old/model", "", "2m",
                           config_path=str(work / "vault-ai.env"))
    old_store = hub.store

    # Escape closes the nested path picker, then Settings, without persisting.
    hub.stdscr.keys = ["\n", "\x1b", "\x1b"]
    hub._open_settings()
    assert hub.store is old_store and not (work / "course.env").exists()
    assert (work / "ui.json").read_bytes() == saved_prefs
    assert any(
        "Select Vault Directory" in "".join(frame.get((y, x), (" ", 0))[0] for x in range(w))
        for h, w, frame in hub.stdscr.frames for y in range(h)
    )

    hooks = dict.fromkeys(ui.OS_HOOK_KEYS, False)
    detect_vault = Mock(return_value=relocated)
    detect_db = Mock(side_effect=AssertionError("unrelated path detection"))
    detect_model = Mock(return_value=[{"label": "New", "value": "new/model"}])
    with patch.object(ui, "detect_os_hooks", return_value=hooks), patch.object(
        ui, "detect_vault_dir", detect_vault
    ), patch.object(ui, "detect_todos_db", detect_db), patch.object(ui, "detect_ai_models", detect_model):
        hub_prefs = dict(hub.ui_prefs)
        hub.stdscr.keys = ["a", "\x1b"]
        hub._open_settings()
        detect_vault.assert_called_once_with()
        detect_db.assert_not_called()
        detect_model.assert_not_called()
        assert hub.store is not old_store and hub.store.vault_dir == relocated
        assert hub.store.db_path == todo_db
        assert hub.ui_prefs == dict(hub_prefs, vault_dir=relocated)
        assert ui.load_ui_prefs()["vault_dir"] == relocated

        vault_prefs, chat_store = dict(vault.ui_prefs), vault.store
        vault.stdscr.keys = [curses.KEY_DOWN, curses.KEY_DOWN, "\n", "\x12", "\n", "\x1b"]
        with patch.object(vault, "_close_ollama") as close:
            vault._open_settings()
        close.assert_called_once_with()
        assert detect_model.call_count == 2  # initial candidates and Ctrl-R refresh
        assert detect_vault.call_count == 1
        detect_db.assert_not_called()
        assert vault.store is chat_store and vault.model == "new/model"
        assert chat_store.get_session(vault.active_session_id)["model"] == "new/model"
        assert vault.ui_prefs == dict(vault_prefs, ai_model="new/model")

    with patch.object(ui, "_hf_cache_roots", return_value=[str(work)]), patch(
        "urllib.request.urlopen", side_effect=URLError("offline")
    ) as tags, patch("subprocess.Popen", side_effect=AssertionError("spawned while detecting")), patch(
        "subprocess.run", side_effect=AssertionError("ran a process while detecting")
    ):
        assert ui.detect_ai_models()
    tags.assert_called_once_with("http://127.0.0.1:11434/api/tags", timeout=0.3)

    note = scene["ritual"]
    bridge = str(work / "open-doc")
    Path(bridge).touch(mode=0o700)
    with patch.object(ui, "OPEN_DOC_CANDIDATES", (bridge,)), patch.object(
        ui, "headless_enabled", return_value=False
    ), patch.object(documents.subprocess, "Popen") as popen, patch.dict(
        os.environ, {"PATH": "/usr/bin:/bin", "HOME": tmp}
    ):
        assert ui.open_document(note, "float", line=8, title="Reading")[0] == "spawned"
        assert ui.open_command(["tool", "a b"], tmp, "Tool", pause=True)[0] == "spawned"
        assert [call.args[0] for call in popen.call_args_list] == [
            [bridge, "--mode", "float", "--line", "8", "--title", "Reading", note],
            [bridge, "--mode", "tile", "--title", "Tool", "--workdir", tmp, "--exec",
             "tool", "a b", "--pause"],
        ]
        for call in popen.call_args_list:
            assert call.kwargs["start_new_session"] and call.kwargs["close_fds"]
            assert call.kwargs["env"]["PATH"].split(":") == [
                str(work / ".local/bin"), "/opt/homebrew/bin", "/usr/bin", "/bin"
            ]
        assert popen.return_value.mock_calls == []

    screen = FrameScreen()
    screen.refresh = Mock()
    order = Mock()
    order.attach_mock(screen.refresh, "refresh")
    endwin, update = Mock(), Mock()
    order.attach_mock(endwin, "endwin")
    order.attach_mock(update, "update")
    output = StringIO()
    with patch.object(curses, "endwin", endwin), patch.object(curses, "doupdate", update), patch(
        "subprocess.run", side_effect=OSError("fixture launch failed")
    ) as run, patch.dict(os.environ, {"EDITOR": "/usr/bin/vim"}), redirect_stdout(output):
        vault.stdscr = screen
        vault._open_file_at_line(note, 7)
    assert run.call_args.args[0] == ["/usr/bin/vim", "+7", note]
    assert "/opt/homebrew/bin" in run.call_args.kwargs["env"]["PATH"].split(":")
    assert [call[0] for call in order.mock_calls] == ["endwin", "refresh", "update"]
    assert output.getvalue() == "\x1b[?1004l\x1b[?1004h"
    assert vault.status_msg == "Editor error: fixture launch failed"

    bar, todo = work / "sketchybar", work / "todo"
    for path in (bar, todo):
        path.touch(mode=0o700)
    feed = work / "calendar.ics"
    feed.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n", encoding="utf-8")
    argv = ["--quiet", "--ics-file", str(feed), "--config", str(work / "empty.env"),
            "--vault-dir", scene["classes"], "--db-path", todo_db]
    stats = {"inserted": 1, "updated": 0, "skipped_past": 0}
    notify = desktop.notify_bar_and_reminders
    with patch.object(
        desktop, "notify_bar_and_reminders",
        side_effect=lambda **kwargs: notify(bar=str(bar), todo_candidates=(str(todo),), **kwargs),
    ), patch.object(sync, "upsert_todos", return_value=stats), patch(
        "subprocess.run"
    ) as run, redirect_stdout(StringIO()):
        assert canvas.main(argv + ["--no-reminders"]) == 0
        assert [call.args[0] for call in run.call_args_list] == [[str(bar), "--trigger", "todo_updated"]]
        run.reset_mock()
        assert canvas.main(argv) == 0
        assert [call.args[0] for call in run.call_args_list] == [
            [str(bar), "--trigger", "todo_updated"], [str(todo), "sync"]
        ]
        assert [call.kwargs["timeout"] for call in run.call_args_list] == [5, 15]

    hub.reminders_enabled = False
    with patch.object(commands, "_find_exec", return_value="canvas-sync"), patch(
        "subprocess.run", return_value=SimpleNamespace(stdout="", stderr="", returncode=0)
    ) as run:
        hub._run_canvas_sync()
    assert "--no-reminders" in run.call_args.args[0]
    with patch("subprocess.Popen") as popen:
        desktop.trigger_todo_updated(str(bar))
    assert popen.call_args.args[0] == [str(bar), "--trigger", "todo_updated"]
    assert popen.return_value.mock_calls == []
PY
  then
    ok "palette rollback, input, recorded sheets, Settings, launchers and notifications"
  else
    bad "palette rollback, input, recorded sheets, Settings, launchers and notifications"
  fi
else
  skip "Shared UI and desktop integration regressions" "python3 not available"
fi

# ---------------------------------------------------------------------------
echo "== Cross-repo link, path & dependency audit =="
if command -v python3 >/dev/null 2>&1; then
  if STUDY_DESK_REPO="$ROOT" DOTFILES_DIR="${DOTFILES_DIR:-$HOME/dotfiles}" python3 -B - "$ROOT" <<'PY'
import ast
from importlib.machinery import PathFinder
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import unicodedata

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


def check_ufffd(repo, extra_paths=()):
    for rel in sorted(set(tracked(repo)).union(extra_paths)):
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

# 5. Shipped Python may import the stdlib and local modules.
package_paths = sorted(Path(root, "study_desk").rglob("*.py"))
kit_rel = "share/study-tui/study_ui.py"
python_sources = [f"bin/{tool}" for tool in TOOLS if tool != "lecturedl"] + [kit_rel]
python_sources.extend(str(path.relative_to(root)) for path in package_paths)
local_modules = {"study_desk", "study_ui"}
stdlib = getattr(sys, "stdlib_module_names", None)


def is_stdlib(name):
    if stdlib is not None:
        return name in stdlib
    # Python 3.9 has no stdlib_module_names. Search only its stdlib directories.
    stdlib_path = sysconfig.get_path("stdlib")
    paths = [stdlib_path, sysconfig.get_path("platstdlib"),
             os.path.join(stdlib_path, "lib-dynload"), sysconfig.get_config_var("DESTSHARED")]
    return name in sys.builtin_module_names or PathFinder.find_spec(name, [p for p in paths if p]) is not None


for rel in python_sources:
    source = read(os.path.join(root, rel))
    tree = ast.parse(source, filename=rel)
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods = [node.module]
        for mod in mods:
            top = mod.split(".")[0]
            if top not in local_modules and not is_stdlib(top):
                fail(f"{rel}:{node.lineno}: non-stdlib import '{top}' is not declared in pyproject.toml")

    # Include the destination packages for the shared, Course and Vault AI UI.
    if rel in (kit_rel, "bin/course", "bin/vault-ai") or rel.startswith(
        ("study_desk/ui/", "study_desk/course/", "study_desk/chat/")
    ):
        wide = {ch for ch in source if ord(ch) > 127 and unicodedata.east_asian_width(ch) in ("W", "F")}
        if wide:
            fail(f"{rel}: contains East_Asian_Width W/F chars: {''.join(sorted(wide))}")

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

check_ufffd(root, (str(path.relative_to(root)) for path in package_paths))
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
