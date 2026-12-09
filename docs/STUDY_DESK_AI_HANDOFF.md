# Study Desk & Vault AI — AI-to-AI Handoff Document

> **Audience:** another AI/engineer who must understand this system well enough to change
> it. It is descriptive, not a test plan. Nothing here is run; it is a map of what the code
> does today.
>
> **Companion docs (read after this one):**
> - [TUI_ARCHITECTURE.md](TUI_ARCHITECTURE.md): style/geometry/pane contracts, full keymaps, recipes, gotchas
> - [AGENT.md](../AGENT.md): dotfiles routing map, stow layout, SketchyBar/AeroSpace/kanata integration
> - [RECENT_CHANGES.md](RECENT_CHANGES.md): why the last iterations happened
>
> Everything is pure Python 3 stdlib (curses) except `vault-ask`'s optional `mlx-lm` backend.
> There is no daemon, no web server, no build step. Launch bindings (`Hyper+[`, `Ctrl+7`, `Hyper+=`, the Omarchy menu) are owned by the dotfiles layer and are summarized in §11.

---

## 1. The two apps in one paragraph

There are **two separate programs**, not one app with two modes:

1. **`course` (Course Hub)**: a navigator/dispatcher. It indexes `~/vault/Classes/<Course>/` and `todos.db` and renders a 3-pane browser (courses → items → Markdown preview). It rarely does AI work itself; it *launches* the other tools (`vault-ask`, `vault-ai`, `lecturedl`, `canvas-sync`, `todo`) inline or in a new Ghostty window.
2. **`vault-ai` (Vault AI)**: a persistent, three-pane RAG chat workspace (Chats | Conversation | Inspector) backed by `chats.db`, with a streaming background worker. It is the long-lived chat UI; `vault-ask` is its engine.

Both import a shared UI kit, `study_ui.py`, and both import `vault-ask` **as a Python module** (`vault_ask_lib`) for retrieval, prompt building, and model sessions. `vault-ask` is itself a standalone CLI (single-shot Q&A, REPL, quiz, summaries).

```
                         ┌───────────────────────────┐
        (user, GUI keys) │  Ghostty / tmux / cli     │
                         └───────────┬───────────────┘
             ┌───────────────────────┼──────────────────────────┐
             ▼                       ▼                          ▼
      bin/.local/bin/course    bin/.local/bin/vault-ai     bin/.local/bin/vault-ask
      (Course Hub TUI)         (persistent AI TUI)         (RAG CLI + importable lib)
             │   │                   │    │                     │
             │   └──────── imports ──┴────┴──── vault_ask_lib ──┘
             │                              │
             │                              ├── VaultIndex (BM25, in-memory)
             │                              ├── EmbeddingCache (optional, SQLite)
             │                              ├── MLXSession ──► mlx_lm.server (:11435)
             │                              └── OllamaSession ─► ollama (:11434, fallback)
             │
             ├── studies ──► study_ui.py  (also imported by vault-ai)
             └── launches ─► canvas-sync / lecturedl / todo / open-doc.sh

      data:  ~/vault (iCloud Obsidian)   ~/.local/share/todo-tui/todos.db
             ~/.local/share/vault-ai/chats.db   ~/.local/state/study-desk/ui.json
             ~/.config/canvas-sync/config.env
```

---

## 2. File & import graph (on disk)

All paths are repo-relative under `~/dotfiles` (GNU Stow: `~/dotfiles/<pkg>` → `~/`).

| File | Lines | Role |
| :--- | ---: | :--- |
| `bin/.local/bin/course` | ~3,788 | Course Hub TUI + `CourseStore` (vault+todos.db indexer) |
| `bin/.local/bin/vault-ai` | ~2,302 | Vault AI TUI + `ChatStore` (`chats.db`) |
| `bin/.local/bin/vault-ask` | ~3,954 | RAG engine: `VaultIndex`, retrieval, prompts, `MLXSession`/`OllamaSession`, quiz, cached summaries, CLI |
| `bin/.local/bin/canvas-sync` | ~1,553 | Canvas `.ics` (+ optional REST API) → Markdown + `todos.db` |
| `bin/.local/bin/lecturedl` | ~1,348 | bash: ffmpeg download/compress + whisper.cpp transcription → `Files/`, `Notes/` |
| `bin/.local/bin/todo` | ~1,667 | To-do TUI/CLI; owns the `tasks`/`canvas_links` schema and Apple Reminders sync |
| `bin/.local/share/study-tui/study_ui.py` | ~1,692 | Shared UI kit (themes, sheets, key handling, prefs, doc opening, note helpers) |
| `scripts/open-doc.sh` | 191 | The **only** way either TUI creates document windows |
| `scripts/quick-tmux.sh`, `scripts/vicinae/float-tui.sh` | — | Tier-1 tmux / Tier-2 floating launchers that start both TUIs |
| `tests/run-tests.sh`, `tests/tui_probe.py` | — | 110 checks incl. TUI invariants; the probe stubs curses for headless assertions |
| `install.sh` (`study-tools` stage) | — | Downloads Whisper model, sets up the MLX venv, mentions Canvas/AI setup |

### How the module loading actually works

There are **no packages or `pip install`** for the apps themselves. Discovery is by absolute path and `importlib`:

```python
# bin/.local/share/study-tui/study_ui.py — both TUIs call this at import time
def _load_study_ui():
    if "study_ui" in sys.modules:
        return sys.modules["study_ui"]          # reuse (tests inject this)
    candidates = (
        Path(__file__).resolve().parent.parent / "share" / "study-tui" / "study_ui.py",  # sibling of bin/
        Path("~/.local/share/study-tui/study_ui.py").expanduser(),                       # stow target
        Path("~/dotfiles/bin/.local/share/study-tui/study_ui.py").expanduser(),          # repo copy
    )
    ...  # spec_from_file_location("study_ui", ...) → exec_module → sys.modules["study_ui"]
```

`vault-ai` then loads `vault-ask` the same way (`SourceFileLoader("vault_ask_lib", ...)` over `~/.local/bin/vault-ask`, falling back to the repo copy). This works because **`vault-ask` has no side effects at import time**: `main()` is only called under `if __name__ == "__main__"`, so `vault-ai` gets `VaultIndex`, `build_rag_messages`, `MLXSession`, `write_cached_summary`, etc. for free, and both programs always run the same retrieval code.

`course` and `vault-ai` each also carry a `_gui_env()` that prepends `~/.local/bin:/opt/homebrew/bin` to `PATH` for every child process (GUI launches don't source `.zshrc`).

> **Consequence for an AI editing this:** changing a retrieval/prompt constant in `vault-ask` changes the behaviour of `vault-ai` and of any `course` action that shells out to `vault-ask`. Do not fork a copy of retrieval logic into a TUI.

---

## 3. Components and responsibilities

### 3.1 `study_ui.py` — the UI kit

Owned by both apps:

- **`THEME_SPECS` / `THEME_NAMES`** (6: `terminal`, `catppuccin-mocha`, `tokyo-night`, `gruvbox-dark`, `nord`, `rose-pine`) and the **role × surface pair table**: `ROLES = text muted accent success warn danger badge`, `SURFACES = base panel overlay chrome`, plus `SPECIALS = header header_accent tab_active sel_focus sel_idle footer footer_key status status_accent scrollbar`. **`PAIR_IDS` = 38 curses pairs** (`THEME_PAIR_COUNT`); every surface you paint must be drawn with `ui.attr(role, surface)` or `ui.special(name)` so text carries the surface background.
- **Input:** `read_key()` returns keys, `("MOUSE", (x, y, bstate))`, or the sentinels `"__FOCUS_IN__"`, `"__FOCUS_OUT__"` (terminal focus events `ESC[I` / `ESC[O`), `"__ESC_SEQ__"`, `"SHIFT_TAB"`. It never swallows typing after a lone `Esc` (pushes the next char back with `unget_wch`).
- **Bottom sheets:** `draw_sheet_geometry`, `sheet_origin`, `draw_sheet`, `sheet_footer` (every overlay is a full-bleed sheet with its bottom border at `h-3`), plus `picker_loop`, `theme_picker_loop`, `confirm_loop` (only `y`/`Y` confirms), `which_key_loop`.
- **Bars & text:** `draw_bottom_bars` (hint bar + status strip), `draw_box`, `markdown_rows`, `render_spans`, `ellipsize`, `VimNav` (`.feed` = arrows/Home/End/Page + `Ctrl-D/U/F/B` only — printable letters always type; `.feed_vim` adds `h`/`l` pane, `j`/`k` row, `g`/`G` top/bottom for idle loops only), `HitRegistry`, `render_summary_banner`.
- **Prefs & Settings:** `load_ui_prefs` / `save_ui_prefs` over `~/.local/state/study-desk/ui.json` (`XDG_STATE_HOME` aware; legacy `~/.config/study-desk/ui.json` migrated once on load; merge-on-write; unknown keys dropped by `_normalize_prefs`; paths stored as `~`). `settings_loop`, `path_picker_loop`, `model_picker_loop`, `detect_vault_dir`/`detect_todos_db`/`detect_ai_models`/`detect_os_hooks`, `apply_auto_detect`, and `sync_config_env` power the per-field Auto-detect Settings UI and mirror overrides into `config.env` (`0600`).
- **Document opening:** `open_document(file, mode, line, title, vault_root)` → `Popen`s `scripts/open-doc.sh` and returns immediately; `open_command(cmd, work_dir, title, mode, pause)` → same helper in `--exec` mode; `build_obsidian_uri` / `open_in_obsidian`.
- **Vault helpers used across tools:** `parse_frontmatter_and_body`, `yaml_str` (YAML-safe quoting), `clean_note_stem`, `split_subfolder_title`, `append_under_section` (idempotent insert under an H2 in a note).

### 3.2 `vault-ask` — the RAG engine (see §6 for AI details)

`main()` modes: single-shot Q&A, interactive REPL, `--quiz`, `--search-only`, `--summarize-file`, `--summarize-missing`, `--warm` / `--warm-daemon`. Everything else in the file is functions that `vault-ai` imports.

### 3.3 `course` — Course Hub

- **`CourseStore`** (no curses) builds an in-memory model of the vault:
  - Scans `~/vault/Classes/<Course>/`: root `.md` (docs: `Index.md`, `Syllabus.md`, `Modules.md` first), `Assignments/*.md`, `Notes/**/*.md` (human notes), `Transcripts/**` (`.md`/`.txt`/`.srt`), `Files/*.{txt,srt}`, and `AI/**/*.md`.
  - Reads each assignment's YAML frontmatter (`course, kind, due, uid, url`) and its H1. `kind: exam` or a title matching `quiz|exam|midterm|final|test|check-in` classifies the item as an **exam**, otherwise it is an **assignment**.
  - Joins to `todos.db` by `canvas_links.uid`, falling back to `(lower(tag), lower(title))` with titles in the forms `<Course>: <Title>` or `<Title>`. Completion state and due date come from the task row when present.
  - "★ Due Soon" is a synthetic first course (index 0) listing everything within 14 days across all courses.
  - The middle pane exposes five collapsible sections (`Course Docs`, `Assignments & Exams`, `Notes`, `Transcripts`, `AI Chats`); `-summary.md` files and the hidden `.ai/` folder are excluded. Notes/transcripts/docs carry `[sum]`/`[txt·sum]`/`[srt]` badges discovered through `find_summary_path` (hidden path first, legacy `Notes/` second).
  - AI summaries are virtual preview banners: `e` expands/collapses, `Y` opens the hidden summary in Obsidian, and the source doc is never rewritten. Only `Notes/` and `AI/` are editable; imported syllabi and lecturedl transcripts are `chmod 444` (`!` forces one edit).
- **Change detection without polling:** `has_external_changes()` compares `PRAGMA data_version` of `todos.db` and a `(file count, max mtime)` signature of the vault against the last snapshot, and reloads on terminal **focus-in** only.
- **`CourseTUI`** is a thin shell over the store: pane/row/scroll state, drawing, key dispatch, and "launcher" actions (§7).

### 3.4 `vault-ai` — persistent AI workspace

- **`ChatStore`** over `~/.local/share/vault-ai/chats.db` (SQLite, WAL):
  - `sessions(id, title, course, focus_file, model, pinned, created_at, updated_at)`
  - `messages(id, session_id → sessions ON DELETE CASCADE, role, content, sources_json, web_json, model, created_at)`
  - Source citations and web hits are persisted **per assistant message** as JSON, so re-opening a chat restores its sources.
- **Startup session selection:** with `--course`/`--file`, it reuses the newest session whose `(course, focus_file)` matches; with `--new` or `--prompt`, it creates one; otherwise it reuses the most recent session (pinned first).
- **Streaming architecture:** the UI thread never blocks on inference. `_start_inference` appends the user message, spawns a `threading.Thread` worker, and sets `stdscr.timeout(50)` so the loop drains a `queue.Queue`. A persistent model session is kept in `self.ollama_session` (created once via `va.create_session`, closed by `U`/`/unload` or app exit). `Ctrl-C`/`Esc` during a stream sets `threading.Event cancel_stream`, which is passed to `chat_stream(stop_check=…)`.
- **Two model-backed operations are lazy**: nothing is loaded at launch; the first question loads the model (cold start shows `[mlx: cold]` / `[mlx: downloading model...]`).

### 3.5 `todo` — task storage consumers/owners

`todo` owns the schema (`tasks(id, parent_id, title, completed, due_epoch, has_time, est_mins, spent_mins, priority, tag, recur, collapsed, position, reminder_uuid, created_at, updated_at)`, plus `focus_state` and `canvas_links`). `course` and `canvas-sync` create the same tables with `CREATE TABLE IF NOT EXISTS` for safety. The to-do tag for course tasks is the **course folder name**, titles are `<Course>: <Title>`. `reminder_uuid` links a top-level task to an Apple Reminder; the bridge (`scripts/reminders-bridge.swift`, compiled to `bin/.local/bin/reminders-bridge`) syncs bidirectionally against that "Tasks" list on `todo sync`: it pulls completion/due changes and incomplete reminders created on iPhone, imports them, and pushes local top-level open tasks that have no `reminder_uuid` yet.

### 3.6 `open-doc.sh` — the single window factory

Called only via `Popen` by `study_ui.open_document` / `open_command`. It:
1. Cold-starts Ghostty with `--initial-window=false` if it isn't running (avoids a stray tiled blank window).
2. Builds `/bin/zsh -c '<inner>; exit 0'`, where the inner command exports PATH, sets `DISABLE_AUTO_TITLE=true`, sets the OSC title (`[FLOAT] …` for float mode), and either runs `$EDITOR [+LINE] FILE` or the `--exec` command. `--pause` appends a "press Enter to close" wait.
3. Opens a **new Ghostty window** via AppleScript (`new surface configuration` + `new window` *before* `activate`, `wait after command = false`, `name override` for the title), then for `--mode float` calls `perform action "toggle_window_float_on_top"` and polls AeroSpace `list-windows` (up to 30 × 40 ms) to apply `aerospace layout floating --window-id`.
4. **Never** calls `aerospace focus --window-id` (AeroSpace 0.21.3 crash, upstream #1311).

`--dry-run` prints `mode=… workdir=… title=… cmd=…` — useful for understanding exactly what a hotkey would run without opening anything.

---

## 4. Backends: inference, transcription, sync

### 4.1 The MLX backend we built ourselves (`vault-ask`)

There is no third-party MLX SDK integration beyond PyPI `mlx-lm`, and no server of our own. We wrote a **thin Python client/manager around `mlx_lm.server`** — Apple's bundled OpenAI-compatible local server — so that a 4-bit quantized Qwen3.5 runs natively on Apple Silicon with no Ollama daemon.

**Where it lives / how it's found** (`resolve_mlx_server_bin`):
1. `$VAULT_ASK_MLX_SERVER_BIN` if set and executable.
2. `~/.local/share/study-tui-venv/bin/mlx_lm.server` (the PEP-668-safe venv from `install.sh study-tools`, built with `uv venv` + `uv pip install mlx-lm`, or `python3 -m venv` + `pip install mlx-lm`).
3. `mlx_lm.server` on `_gui_env()` PATH (observed at `~/.local/bin/mlx_lm.server` on this machine).
4. `~/.local/bin/mlx_lm.server`.

**`MLXSession`** (`vault-ask`, class at ~L2101):

| Aspect | Behaviour |
| :--- | :--- |
| Model | `mlx-community/Qwen3.5-4B-4bit` (`VAULT_ASK_MODEL`/`--model` override) |
| Endpoint | `http://127.0.0.1:11435` (`VAULT_ASK_MLX_PORT`) — not the Ollama port |
| Process | Spawned on demand: `mlx_lm.server --model M --host 127.0.0.1 --port 11435 --prompt-cache-bytes 536870912` (cache budget `VAULT_ASK_MLX_CACHE_BYTES`), `start_new_session=True`, stderr appended to `${TMPDIR}/vault-ask-mlx.<uid>.log` |
| Liveness | `GET /v1/models` with a 0.4 s timeout. If a server is already up it is reused; if it is serving a *different* model and we own its pid (recorded in the warm-state file) it is stopped and replaced; a manually started server is reused as-is |
| Startup wait | 30 s when the HF model is already cached, 300 s when it must download; `VAULT_ASK_MLX_STARTUP_TIMEOUT` overrides |
| Chat API | `POST /v1/chat/completions`, `stream: true`, `temperature` (typically 0.1), `max_tokens` (default 2048), and **`chat_template_kwargs: {enable_thinking: bool}`** |
| Parsing | Iterates SSE lines (`data: …`, stops on `[DONE]`), reads `choices[0].delta.content` (falls back to `message.content`/`text`); also accepts a non-streaming JSON body |
| Thinking | The reasoning tokens arrive as `<think>…</think>` content. `_ThinkStreamFilter` strips them incrementally (handles partial tags across chunks, trims the newline after `</think>`), and `strip_think_blocks` cleans the final text. When thinking is enabled the blocks are displayed |
| Resume/cancel | `stop_check()` is polled per SSE line; `KeyboardInterrupt` is caught and `[interrupted]` is printed |
| Shutdown | `.close()` terminates the process it owns (SIGTERM, then SIGKILL after 3 s) and clears the warm-state file if the pid matches |
| Warm state | `${TMPDIR}/vault-ask-warm.<uid>.json` = `{backend, model, port, pid, downloading, last_used}` — written atomically, read by anyone doing `backend_status()` |

**`OllamaSession`** (fallback, kept deliberately):
- Also "zero-daemon": if `:11434/api/tags` answers it is reused; otherwise it spawns a **temporary** `ollama serve` (with `OLLAMA_KEEP_ALIVE`, default `2m`) and kills it on exit.
- Chat via `POST /api/chat` (NDJSON stream, `options.temperature/top_p/repeat_penalty/num_ctx[/num_predict]`, `think` flag, `keep_alive`).
- `unload_model()` sends `{model, messages: [], keep_alive: 0}` so the model leaves RAM immediately after a one-shot CLI run.
- Ollama is also the **embedding** provider: `POST /api/embeddings` with `nomic-embed-text` — but only if Ollama is *already running* (`/api/tags` probed with 0.15 s; MLXSession never spawns Ollama just for embeddings).

**Backend selection** (`resolve_runtime_settings`): precedence is CLI → env → `config.env` → default.

```
VAULT_ASK_BACKEND = auto | mlx | ollama     (auto → mlx if mlx_lm.server exists, else ollama)
VAULT_ASK_MODEL                             (default: mlx id, or VAULT_ASK_OLLAMA_MODEL=qwen2.5:7b)
VAULT_ASK_MLX_PORT / VAULT_ASK_MLX_CACHE_BYTES
VAULT_ASK_THINKING = auto | on | off        (auto ⇒ off for chat, on for quiz)
VAULT_ASK_KEEP_ALIVE (2m) / VAULT_ASK_EMBED_MODEL (nomic-embed-text)
VAULT_ASK_PREWARM=1  (opt-in; otherwise nothing loads at launch)
VAULT_ASK_MLX_SERVER_BIN / VAULT_ASK_MLX_STARTUP_TIMEOUT
```

`create_session(rt)` returns `MLXSession` or `OllamaSession`, and raises if `backend=mlx` was requested but no binary exists.

**Warm daemon** (optional): `vault-ask --warm` spawns a detached `--warm-daemon` that opens a session, records the pid, polls every 10 s, and exits (terminating the server) after `--idle-timeout` seconds (default 180) without `last_used` updates. A warm MLX server is only started when `VAULT_ASK_PREWARM=1` (or the user runs `vault-ask --warm`). Otherwise a first ask pays the model-load cost; a "warm" server is just the one left running from a previous TUI session.

**Status probe** (`backend_status`): pure function used by both TUI headers — a 0.15 s non-spawning probe of `/v1/models` (MLX) or `/api/tags` (Ollama) plus the HF cache check, returning labels `[mlx: warm] | [mlx: cold] | [mlx: downloading model...] | [ollama: warm|cold]`. Both TUIs cache the label for 60 s; `STUDY_DESK_NO_PROBE=1` disables it entirely.

### 4.2 Transcription backend — `lecturedl` (fire-and-forget, not imported)

`lecturedl` is **bash**; nothing imports it. `course` launches it in a new terminal (or inline). Pipeline:
`source (local file or HLS/`.m3u8`) → ffmpeg → HEVC (hardware `hevc_videotoolbox`) or `.m4a` → 16 kHz mono WAV → whisper.cpp `whisper-cli -m <ggml-model> -f wav --output-srt --output-txt --output-file <prefix>` → formatted `.txt` (with `# Transcript/Source/Course/Date` header and `====` separator) → optional `mov_text` caption embed into `.mp4` → optional cached summary.
- Presets: `lecture` (≤1080p, ≤24 fps, q=55, AAC 96k), `compact` (≤720p, ≤15 fps, q=48, mono 64k), `audio-only` (`.m4a` 64k mono).
- Model: `~/.local/share/whisper/ggml-large-v3-turbo.bin`, fallback `ggml-small.en.bin` (`WHISPER_MODEL` in config.env or `LECTUREDL_WHISPER_MODEL`).
- **Vocabulary prompt:** when a course is selected, it builds a short `--prompt` from the course's own assignments/notes (course-specific proper nouns) so ASR mishears those less.
- Auto-summary: if a course was chosen and transcription happened, it runs `vault-ask --course <C> --summarize-file <txt>` (honouring `LECTUREDL_AUTO_SUMMARIZE`) to produce the cached summary described in §6.7.

### 4.3 Sync backend — `canvas-sync`

- **Source of truth (zero-auth):** the Canvas *Calendar Feed* `.ics` URL. Optional REST enrichment (`CANVAS_BASE_URL` + `CANVAS_API_TOKEN`) adds `Syllabus.md` / `Modules.md` bodies (HTML→Markdown via a stdlib `HTMLParser`).
- Course extraction: bracket suffix (`[2026FallB-X-REL321-12345]`, `[REL 321]`) → `REL321`; leading prefix `REL321: Title`; else `COURSE_ALIASES`; else `General`. `kind` = `exam` if the title matches the exam regex.
- Writes (atomically, only if changed): `Assignments/<slug>.md` with frontmatter `course/kind/due/uid/url` + H1 + `**Course:**`, `**Due:**`, `**Canvas:**` lines + body + a preserved `## My Notes` section; and `<Course>/Index.md` with `## Course Resources` (wikilinks to Syllabus/Modules + 5 most recent notes), `## Quizzes & Exams`, `## Assignments`, preserving `## My Notes`.
- Upserts `tasks` rows (`tag=<Course>`, `title=<Course>: <Title>`) and `canvas_links(uid → task_id, course, slug, url)`; **never resurrects completed tasks**; skips events due more than 14 days ago unless `--include-past`.
- Then triggers `sketchybar --trigger todo_updated` and `todo sync` (Reminders bridge) unless `--no-reminders`.
- Other modes: `--init` (writes `~/.config/canvas-sync/config.env`, `0600`), `--import-syllabus COURSE FILE` (`.md/.txt/.pdf`; PDF text via `pdftotext`/`mdls-textutil` fallbacks) → `Syllabus.md` in the course root, and `--archive COURSE --term T` → moves Notes/Syllabus/Index to `~/vault/Archive/<term>/<Course>/` and purges the course's tasks.

---

## 5. How files are made and passed between programs

### 5.1 The vault layout (the contract everything shares)

```
~/vault/                      ← symlink to iCloud "ejc_vault" (Obsidian)
├── Classes/<Course>/         ← one folder per course; folder name == task tag == course code
│   ├── Index.md              ← generated/updated by canvas-sync (notes section preserved)
│   ├── Syllabus.md           ← created by canvas-sync --import-syllabus
│   ├── Modules.md            ← optional, Canvas API enrichment
│   ├── Assignments/<slug>.md ← created by canvas-sync; YAML: course, kind, due, uid, url
│   ├── Notes/                ← human-written .md notes only (course n)
│   ├── Transcripts/          ← .txt/.srt/.md lecture transcripts (read-only)
│   ├── Files/                ← lecturedl media (.mp4/.m4a/.srt/.txt) and imported syllabus sources
│   ├── AI/summaries/        ← generated summaries, `<stem>-summary.md` (excluded from UI lists)
│   └── AI/                   ← chat exports written by vault-ai (editable)
├── Concepts/                 ← cross-course notes (retrieved only in "all courses" scope)
└── Archive/<term>/<Course>/  ← end-of-term archive
```

### 5.2 Producer → consumer matrix

| Artifact | Produced by | Consumed by |
| :--- | :--- | :--- |
| `Assignments/<slug>.md` | `canvas-sync` | `course` (Assignments/Exams rows, preview), `vault-ask` index (`category=assignment`) |
| `Index.md` | `canvas-sync` (on every sync), `course` (`create_course` creates an empty shell) | `course` (Docs rows), `vault-ask` (`category=index`, scored ×0.35) |
| `Syllabus.md` / `Modules.md` | `canvas-sync` | `course`, `vault-ask` (`category=syllabus`, ×1.25 boost for policy-type queries) |
| `Notes/<name>.md` | user (Neovim/Obsidian), `course` (`n`), renames via `R`/`--migrate-note-titles` | both TUIs, `vault-ask` (`category=note`) |
| `AI/summaries/<stem>-summary.md` (legacy `.ai/summaries/<stem>-summary.md` + `Notes/<stem>-summary.md` still read) | `vault-ask --summarize-file(s)`, `vault-ai` summarize, `lecturedl` auto-summary | both TUIs (`[sum]` badge, green preview banner, "Open cached summary") |
| `Files/*.txt` + `.srt` + media | `lecturedl` | `course` (`[txt]` rows), `vault-ask` (`category=transcript`) |
| `AI/<title>.md` | `vault-ai` export (`e`) | `course` (AI Chats section), `vault-ask` (`category=doc`) |
| `todos.db` tasks/links | `canvas-sync`, `course` (`ensure_task_row`), `todo` TUI/CLI | `course` (completion, ★ Due Soon), `vault-ask` (course-progress block, completed-only quiz), SketchyBar, Reminders |
| `chats.db` | `vault-ai` | `vault-ai` only |
| `ui.json` | both TUIs (`save_ui_prefs`, merge-on-write) | both TUIs |
| `config.env` | `canvas-sync --init` (or hand-edit) | `canvas-sync`, `lecturedl`, `vault-ask`, `vault-ai`, `course` |

### 5.3 Sequence examples

**A. A new assignment appears end-to-end**

```
Canvas calendar  ──ICS──►  canvas-sync
                         ├─ writes  ~/vault/Classes/REL321/Assignments/<slug>.md   (frontmatter uid, due, kind)
                         ├─ rewrites ~/vault/Classes/REL321/Index.md
                         ├─ upserts tasks (tag=REL321, title="REL321: <Title>") + canvas_links(uid→task_id)
                         └─ sketchybar --trigger todo_updated ; todo sync (→ Apple Reminders)
course (already open) ──► loses focus while canvas-sync runs ──► regains focus
                         └─ has_external_changes(): PRAGMA data_version changed / vault mtime changed → CourseStore.reload()
                         └─ item appears under Assignments; preview rendered from the Markdown file
```

**B. User presses `a` in `course` on a transcript**

```
course._run_vault_ai(web=False)
├─ if selected item is a file → picker: [c] Whole Course / [f] This File / [v] Entire Vault
├─ builds argv:  vault-ai --vault-dir ~/vault/Classes --db-path …/todos.db [--course REL321] [--file <path>] [--web]
└─ ui.open_command(argv, work_dir) → Popen(scripts/open-doc.sh --mode tile --title "vault-ai (…)" --workdir … --exec …)
   └─ Ghostty window opens; TUI returns immediately (no freeze)
vault-ai
├─ va.load_env_config(config.env) → va.resolve_runtime_settings() → backend/model/thinking
├─ va.VaultIndex(course=…) .build()   (in-memory BM25 over ~/vault)
├─ ChatStore: reuse or create a session with (course, focus_file)
└─ first Enter → _start_inference → worker thread → retrieve_hybrid → build_rag_messages → MLXSession.chat_stream(on_token=queue.put)
```

**C. A user runs `vault-ask --quiz --course REL321` from the CLI** — `VaultIndex.build()` → `select_quiz_chunks()` (latest notes/transcripts, round-robin across files; with `--completed`, only chunks from files whose slug is a completed `canvas_links` task) → for each chunk one question → grade → tally + "Sections to Review".

**D. Set a Study Intention** — `course` `i` → `ensure_task_row()` (creates a task if the assignment predates the 14-day window) → `toggle_study_mode.sh set_intent_task <id>` → writes `.study_intention` / `.study_intention_id` → SketchyBar timer shows `MM:SS · <intent>`.

---

## 6. AI integration — the RAG pipeline in detail

### 6.1 Index (`VaultIndex.build`)

- Scope: one course (`--course`) or all of `~/vault/Classes/*`; in all-courses mode `~/vault/Concepts/` and other vault folders (except `classes`, `concepts`, `archive`, `.obsidian`, `.trash`) are also indexed; per-course scoping can add Concepts with `--include-concepts`.
- Per file, only `.md`/`.txt`, non-hidden. `.txt` is parsed as a **transcript** (header lines `# Transcript:/# Source:/# Course:/# Date:` then a `====…` separator); `.md` is frontmatter + heading sections.
- **Chunking:** heading-aware sections, then `_split_long_block` to ~350 words with ~60 words of overlap, splitting at paragraph and sentence boundaries, preserving 1-based line numbers (`start_line`/`end_line`) for citations.
- Each `Chunk` carries `course, category (note|transcript|syllabus|assignment|doc|index|concept), rel_path, title, heading ("H1 > H2"), text, tokens, term-frequency Counter, meta_tokens` (course/title/tags/aliases/filename/heading). `Chunk.citation` → `rel path § heading (L10-L42)`.
- All in memory, rebuilt per process (~fast, offline). Document frequency and average length are computed for BM25.

### 6.2 Retrieval

1. **Query tokens** (lowercase `[a-z0-9]+`, stopwords dropped).
2. **BM25** (`k1=1.5, b=0.75`) over chunks, plus **metadata boost** `+2.5·idf` when a query term appears in the chunk's meta tokens.
3. **Bonuses / penalties:** exact-phrase (+3), `index` chunks ×0.35, `syllabus` ×1.25 when the query is about syllabus/grades/policy/exam schedule.
4. **Selection:** top `top_k` (default 6), max 3 chunks per file while several files match, character budget 6,500, ranked by `score DESC, mtime DESC, start_line ASC`.
5. **Hybrid (default):** BM25 candidates (3× top-k) plus **embeddings** from Ollama `nomic-embed-text` if and only if Ollama is already running; embeddings are cached in `~/.cache/vault-ask/embeddings.db` keyed by `(path, model, sha256 of file)`; BM25 and vector lists are fused by **RRF** (`1/(60+rank)`); falls back to pure BM25 on any failure (`--no-embeddings` forces this).
6. **Auto-scoping by filename:** `detect_referenced_files()` matches normalized query tokens/ngrams against file stems and titles. One match ⇒ that whole file is loaded (up to 12,000 words); several ⇒ retrieval pool restricted to those files. (So "summarize lecture 7" scopes itself.)

### 6.3 Prompt assembly (`build_rag_messages`)

```
system: "You are a concise, accurate study assistant for <course|the user's Obsidian vault>."
        + citation rule (vault [1],[2] / web [W1] / full-document mode)
        + GROUNDED_RULES  (no extrapolation, don't inject unrelated franchises on ASR typos,
                           don't mix grading/syllabus policies into content summaries, say what is missing)
history: last 8 turns (in vault-ai, from chats.db)
user:   [File: rel | Course: C | Words: N] + full text      (focused mode)
        OR   Vault Excerpts: [1] [File: … | Lines: Lx-Ly] <text> …   (retrieval mode)
        +    [Course Progress from todos.db — C] (only when the question asks about due/upcoming/progress/todos/plan)
        +    Web Context: [W1] (source) title / URL / snippet
        +    Question: <user text>
```

### 6.4 Long documents (map-reduce)

If a focused file exceeds 2,000 words **and** (it's a summary request or the file exceeds 6,000 words), `run_map_reduce` runs: split into ~700-word sections (100-word overlap) → one
"extract 4-7 dense bullets" call per section (`num_ctx=4096, num_predict=360, thinking off`) → one chronological **reduce** call that must represent every section equally. Long transcripts are therefore never silently truncated (the 12,000-word cap only applies to non-map-reduce focused asks).

### 6.5 Thinking, streaming, cancellation

- `resolve_thinking_flag(setting, is_quiz)`: `auto` ⇒ off for chat, on for quiz.
- MLX controls it per request via `chat_template_kwargs.enable_thinking`; Ollama via `think`.
- Streaming is token-by-token through `on_token`; the TUI puts tokens on a queue and re-draws; the CLI writes to stdout. `<think>` blocks are stripped on the fly unless thinking is on.
- Context size: Ollama uses `compute_optimal_num_ctx` (word estimate ×1.45 + 1024, snapped to 2048/4096/8192/16384/32768); focused files use `min(32768, max(16384, words×1.5 + 2048))`.

### 6.6 Prompt-injection direction

Everything retrieved (vault notes, web snippets) goes in the **user** message; instructions go in the **system** message. Keep it that way: untrusted text must never be concatenated into the system prompt.

### 6.7 Cached summaries (the cost-saving layer)

`summary_path_for(file)` → `<Course>/AI/summaries/<stem>-summary.md` (or next to the file for non-course files; legacy `.ai/summaries/...` and `Notes/<stem>-summary.md` are still read). Frontmatter records `course, type: lecture-summary, source_file, source_sha256, model, generated_at`. `read_cached_summary` re-hashes the source and marks it **fresh** only if `source_sha256` matches; fresh summaries are returned instantly with **zero GPU** (both CLIs and TUIs show `[Cached summary hit: … — instant, 0 GPU]`). Generation uses the map-reduce-aware `summarize_file_cached` with a fixed 4-section prompt (Key Themes / Core Concepts & Figures / Examples & Critiques / 3 Likely Exam Questions). `--summarize-missing` batches every `.txt` transcript lacking a fresh summary. In `vault-ai`, a summary-shaped answer to a focused file is written back with `write_cached_summary` automatically.

### 6.8 Web lookup (optional, zero API key)

`web_lookup(q)` tries, in order: Wikipedia opensearch + REST summary (2 results), DuckDuckGo Instant Answer JSON, DuckDuckGo HTML fallback. Results are formatted as `[W1] (source) title / URL / snippet` and only supplied when `--web` / `w` / `/web` is used. They are stored in the assistant message's `web_json` and shown in the Inspector.

### 6.9 Course-progress grounding

If the question matches `PROGRESS_QUERY_RE` (due, deadline, upcoming, completed, progress, behind, next, todo, study plan) and a course is in scope, `load_course_progress()` reads `todos.db` read-only (`mode=ro`, WAL-safe) and injects completed/open task lists into the prompt.

### 6.10 Active-recall quiz

`run_quiz_session`: pick source chunks (`select_quiz_chunks`: focused file → even sampling / topic retrieval with a notes-and-transcripts preference / newest notes round-robin; `--completed` restricts to material whose linked task is done) → per chunk, one generated question (thinking follows `auto`=on for quiz) → user answers, `hint`, `skip`, or `quit` → grading prompt must start with `Verdict: Correct | Partially Correct | Needs Review` and the first line is parsed for the tally → summary prints score (`correct + 0.5·partial`) and "Sections to Review" as citations.

---

## 7. How the UIs drive the AI (wiring)

### `course` → AI (actions that shell out)

| Key | Calls | Mechanism |
| :--- | :--- | :--- |
| `s` | `canvas-sync --quiet --vault-dir … --db-path …` | blocking `subprocess.run(timeout=45)`, then reload |
| `S` | `canvas-sync --import-syllabus <Course> <file>` | via `_run_cmd_inline` (curses suspended) |
| `A` | `canvas-sync --archive <Course> --term <T>` | blocking run, reload |
| `d` | `lecturedl` (inline in `Files/`, inline with transcripts → `Notes/`, or tiled Ghostty) | `_run_cmd_inline` or `open_command` |
| `a` | `vault-ai [--course|--file|--vault]` | tiled Ghostty window via `open-doc.sh --exec` (non-blocking) |
| `w` | `vault-ai --web …` | same |
| `u` | Upload/Import TUI: file → course → type → optional summary | `path_picker_loop` + `lecturedl`/`canvas-sync`/copy + background `vault-ask --summarize-file` |
| `U` | `vault-ask --summarize-file …` (or opens cached summary) | `_run_cmd_inline` |
| `M` | `vault-ask --summarize-missing` | `_run_cmd_inline` |
| `,` | Settings sheet (paths/model/open-mode/OS hooks) | `ui.settings_loop` → `ui.sync_config_env` |
| `e` / `Y` / `!` | toggle summary banner / open summary in Obsidian / force-edit read-only | `ui.render_summary_banner`, `open_in_obsidian`, `_open_path(force_edit=True)` |
| `Q` | `vault-ask --quiz [--course]` | inline (or tiled) |
| `E` | `vault-ask --quiz --completed` (quizzes only material whose linked task is done) | inline (or tiled) |
| `x` | `todo done <id>` (or reopen + `todo sync`) then `sketchybar --trigger todo_updated` | subprocess |
| `i` | `toggle_study_mode.sh set_intent_task <id>` | subprocess |
| `Enter`/`o`/`v`/`O` | `ui.open_document(path, open_mode)` | `open-doc.sh` (or Obsidian URI / inline `$EDITOR`) |
| `C` | `open <canvas url>` from the note's `url:` frontmatter | `open` |
| `p`, `b`, `z`, `L`, `n`, `F`, `R`, `m` | local: preview toggle, sidebar, zen, link note↔task, new note (from a task: auto-titled in `Notes/`, linked both ways, selected, opened), new subfolder+note, rename, move item | `CourseStore` file operations |

`course` **never blocks** on window creation and has no in-app reading loop — the preview pane is a Markdown renderer, and "opening" always defers to `open-doc.sh` or the editor.

### `vault-ai` → AI

| Key / command | Behaviour |
| :--- | :--- |
| `i` / `a` / `Enter` | focus the persistent `Ask` composer; `Enter` submits, `Esc` closes but keeps the text, `↑/↓` recall history |
| `/help /clear /unload /think [on|off|auto] /export /append /sum /file /web /course /model` | slash commands handled in `_handle_submitted_text` before any inference |
| `w` | toggle web lookup for subsequent turns |
| `t` | cycle thinking mode (`auto→on→off`), persisted in `ui.json` |
| `c` | switch course scope (`_switch_course` rebuilds the index; also resets focus file) |
| `m` | pick model (`update_session_context(model=…)`) |
| `f` | focus a file (full-document mode) |
| `S` | summarize (uses the cached-summary path) |
| `Q` | inline quiz on recent material via `run_quiz_session` |
| `E` | exam quiz over **completed** material (`completed_only=True`) |
| `u` / `/unload` | close the model session and free RAM |
| `e` | export chat → `<Course>/AI/<title>.md` (full chat / this turn / plus a `[[wikilink]]` back into the focused note under `## Linked AI Chats`) |
| `A` | append the last reply into a chosen doc under `## AI Notes (YYYY-MM-DD)` (idempotent via `append_under_section`) |
| `y` | copy the last reply (`pbcopy`) |
| `Enter` on an Inspector source | open that cited file at its line |
| `o` / `V` / `O` | open here (inline editor) / float / Obsidian |

---

## 8. State, persistence, and the prefs schema

| Path | Kind | Schema / contents | Writers |
| :--- | :--- | :--- | :--- |
| `~/.local/share/todo-tui/todos.db` | SQLite WAL | `tasks`, `canvas_links`, `focus_state` | `todo`, `canvas-sync`, `course` |
| `~/.local/share/vault-ai/chats.db` | SQLite WAL | `sessions`, `messages` (sources/web JSON per message) | `vault-ai` |
| `~/.cache/vault-ask/embeddings.db` | SQLite WAL | `file_hashes(path, model, sha256)`, `chunk_embeddings(path, model, chunk_idx, text_hash, dim, vec BLOB float32)` | `vault-ask` hybrid retrieval |
| `~/.local/state/study-desk/ui.json` | JSON | see below | both TUIs |
| `${TMPDIR}/vault-ask-warm.<uid>.json` | JSON | `backend, model, port, pid, downloading, last_used` | `MLXSession`, `--warm` |
| `${TMPDIR}/vault-ask-mlx.<uid>.log` | text | stderr of `mlx_lm.server` | `MLXSession` |
| `~/.config/canvas-sync/config.env` | env file, `0600` | `CANVAS_ICS_URL`, optional `CANVAS_BASE_URL/API_TOKEN`, `COURSE_ALIASES`, `STUDY_DESK_VAULT_DIR`, `TODO_DB_PATH`, `VAULT_ASK_*`, `LECTUREDL_AUTO_SUMMARIZE`, `WHISPER_MODEL`, `STUDY_TUI_THEME` | `canvas-sync --init` / user |
| `~/.local/share/whisper/ggml-*.bin` | model | whisper.cpp weights | `install.sh` / `lecturedl` |
| `~/.local/share/study-tui-venv/` | venv | `mlx-lm` + `mlx_lm.server` (if used) | `install.sh` |
| `~/.cache/huggingface/hub/models--mlx-community--Qwen3.5-4B-4bit` | HF cache | downloaded model weights | `mlx_lm.server` on first start |

**`ui.json` keys** (validate new keys in `_normalize_prefs` *and* `PANE_PREFS` for booleans):

| Key | Values | Owner |
| :--- | :--- | :--- |
| `theme` | one of the 6 `THEME_NAMES` | both |
| `thinking` | `auto｜on｜off` | `vault-ai` (`t`) |
| `open_mode` | `tile｜float｜inline｜obsidian` | both (`Enter`) |
| `vault_dir` / `todos_db` | classes + DB paths (stored as `~`) | both Settings (`a` auto-detects one field) |
| `ai_model` | local HF/MLX id or Ollama tag | both Settings (`m`) |
| `sketchybar` / `reminders` / `windowing` | `auto｜on｜off` | both Settings (graceful fallbacks) |
| `show_preview` | bool | `course` (`p`) |
| `show_sidebar` | bool | `course` (`b`, session-only; boot forces shown) |
| `show_left` / `show_right` | bool | `vault-ai` (`b` / `v`) |

Env overrides that win over the file: `STUDY_TUI_THEME`, `STUDY_DESK_OPEN_MODE`, `STUDY_DESK_VAULT_DIR`, `TODO_DB_PATH`, `VAULT_ASK_MODEL`, `VAULT_ASK_THINKING`. Settings writes the first four (model included) back into `config.env` with `chmod 600`. Test/automation switches: `STUDY_DESK_HEADLESS=1` (fakes document opens as `[headless] …` and disables backend probes), `STUDY_DESK_NO_PROBE=1`, `VAULT_ASK_PREWARM=1`.

---

## 9. Concurrency, timing and performance design

- **Zero polling by default.** `stdscr.timeout(-1)` while idle; the timeout is raised to 50 ms only while a response streams (so packets from the worker queue are drained). `course` refreshes vault/DB state only on terminal focus-in.
- **The UI thread never runs inference or window creation.** Inference runs on a daemon thread feeding a queue; document windows are `Popen`+`start_new_session` of `open-doc.sh`.
- **Cold-start is intentionally cheap.** No model is loaded, no backend probe happens on the first frame (labels are cached 60 s), and `course`/`vault-ai` no longer call `vault-ask --warm` unless `VAULT_ASK_PREWARM=1`.
- **WAL everywhere** (`todos.db`, `chats.db`, `embeddings.db`) so Tier-1 tmux, Tier-2 float, Tier-3 shell, SketchyBar plugins and the TUI can read/write concurrently; writers use `busy_timeout`.
- **Atomic writes:** summaries and AI exports write `.tmp.<pid>` then `os.replace`; the warm-state file likewise. `canvas-sync` writes only when content changed (`atomic_write_if_changed`).
- **Known timing hazards** (see AGENT.md §6): `vicinae dmenu` needs `sleep 0.15` between chained calls; Ghostty float launches poll for the new window id; the AeroSpace crash forbids `focus --window-id`.

---

## 10. Invariants an AI must not break

1. **No logic duplication.** Retrieval/prompting/session code lives in `vault-ask` and is imported; UI lives in `study_ui.py` and is imported. Add a feature by extending those, not by copying into a TUI.
2. **Overlays are bottom sheets** (`draw_sheet`/`sheet_footer`), never centered cards; never repaint rows above the sheet.
3. **Every drawn surface carries its own background** (`ui.attr(role, surface)`), including pane titles and drawer/footer text.
4. **`Esc` must never eat typing**; `read_key` only consumes sequences after `ESC [`/`ESC O`, and `set_escdelay(25)` keeps Esc instant.
5. **Document opening only through `open-doc.sh`** (`ui.open_document`/`open_command`), always non-blocking, never `aerospace focus --window-id`, never a fresh AppleScript inside a TUI.
6. **Never resurrect completed tasks** when syncing or ensuring task rows; `canvas_links` dedupes by UID.
7. **Titles are YAML-quoted** (`ui.yaml_str`, `yaml_scalar`) and note stems are clean (date lives in frontmatter, not filenames); `--migrate-note-titles` is the sanctioned way to fix legacy stems and rewrites wikilinks.
8. **Filenames are the API.** `<Course>/AI/summaries/<stem>-summary.md` is the canonical summary path (legacy `.ai/summaries/...` and `Notes/<stem>-summary.md` are read-only compatibility). Renaming `Assignments/`, `Notes/`, `Transcripts/`, or `AI/` breaks `canvas-sync`, `course` and `vault-ask` simultaneously.
9. **Cache freshness is SHA-256-based.** If you change how summaries are identified, update `read_cached_summary`, `course.find_summary_path`/`_summary_is_fresh`, `lecturedl`, and `summary_path_for` together. Never write summaries into `Notes/` or into the source document.
10. **`tests/run-tests.sh` encodes the TUI contract** (38 pairs, sheet geometry, cold start, composer, opener, append idempotency). After edits, `dotmap` (or `dotsync`) regenerates `REPO_MAP.txt`, and [RECENT_CHANGES.md](RECENT_CHANGES.md) must get an entry with exact paths.

---

## 11. Entry points (outside the two files)

| Where | Command |
| :--- | :--- |
| Shell | `course`, `vault-ai`, `vault-ask …`, `canvas-sync …`, `lecturedl|ldl|transcribe`, `todo|td` |
| Tier 1 tmux Quick Terminal (`control+space`) | `quick:7` → `course` (pre-warmed by `scripts/quick-tmux.sh`) |
| Tier 2 float | `float-tui.sh course` (`Hyper+=`) — single `[FLOAT]` slot, pinned on top |
| Kanata/AeroSpace | `Hyper+[` → `quick-tmux.sh switch course` |
| Omarchy menu (`Alt+Space`) | `Course Hub (Tiled)`, `Vault AI Assistant (vault-ai)`, `Lecture Downloader & Transcriber` |

Inside `course`, `Space`/`?` opens Which-Key; inside `vault-ai`, `?`/`/help` does.

---

## 12. Glossary

- **RAG** — retrieval-augmented generation: retrieve vault excerpts (BM25 / hybrid), put them in the user message with citation markers, ask the local model to answer grounded in them.
- **RRF** — Reciprocal Rank Fusion, combines two ranked lists without score calibration.
- **map-reduce** — per-section bullet extraction over a long document, then one synthesis pass.
- **Due Soon** — synthetic course (index 0) listing every course item due within 14 days.
- **cached summary** — `<stem>-summary.md` with `source_sha256`; instant to display, regenerated only when the source changes.
- **Tier 1/2/3** — tmux quick terminal / floating Ghostty window / plain shell launch of the same TUI.
- **Open mode** — `tile` (new tiled Ghostty window running nvim), `float` (`[FLOAT]` + pinned window), `inline` (suspend curses, run `$EDITOR` in place), `obsidian` (Obsidian URI).
- **warm / cold** — whether `mlx_lm.server` (or Ollama) is currently answering on its port.
