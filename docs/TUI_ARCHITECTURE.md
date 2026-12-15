# Study Desk & Vault AI — TUI Architecture Map

> **Read this before editing `study_desk/course/`, `study_desk/chat/`, or
> the shared UI.** It is the 200-line substitute for reading
> ~8,000 lines of code. Everything below is a contract enforced by
> `tests/run-tests.sh` (the "TUI invariants" block) and `tests/tui_probe.py`.
> Deep history: `git log -n 10 --stat -- bin/course`.

## 1. Files & import graph

```
course/cli.py → course/controller.py
                  ├── store.py / notes.py
                  ├── rows.py / planner.py / home.py / views.py
                  └── actions.py / commands.py / imports.py / search.py / telescope.py
chat/cli.py   → chat/controller.py
                  ├── views.py / composer.py / actions.py
                  └── stream.py → ask/turns.py
              Uses storage/chats.py for session and message persistence.
```

Both apps share the `study_ui` compatibility facade through
[integrations/tools.py](../study_desk/integrations/tools.py). It resolves the kit in
`share/study-tui/` in a checkout or `study_desk/_vendor/share/study-tui/` in a wheel
and reuses `sys.modules["study_ui"]` so the apps see the same preference paths.
Sibling commands resolve from the checkout or vendored `bin/` before `~/.local/bin`.

The implementation lives in [theme.py](../study_desk/ui/theme.py),
[terminal.py](../study_desk/ui/terminal.py), [markdown.py](../study_desk/ui/markdown.py),
[widgets.py](../study_desk/ui/widgets.py), and [settings.py](../study_desk/ui/settings.py).
Document and command launching live in [documents.py](../study_desk/integrations/documents.py).
Canvas sync and Course share desktop notifications through
[desktop.py](../study_desk/integrations/desktop.py).

## 2. Style system (roles × surfaces)

- **Roles** (foreground): `text muted accent success warn danger badge`
- **Surfaces** (background): `base panel overlay chrome callout` — `base` is the terminal
  default (`-1`), `panel` = sidebar (distinct per-theme shade), `overlay` = bottom sheets, `chrome` = header/footer, `callout` = green-tinted AI card background.
- `PAIR_IDS` allocates one curses pair per `(surface, role)` plus `SPECIALS`
  (`header header_accent tab_active sel_focus sel_idle footer footer_key status
  status_accent scrollbar`) → currently **45 pairs** (`THEME_PAIR_COUNT`).
- **Rule:** never use `attr("fg")`-style pairs on a surface you did not also fill.
  Draw through `ui.attr(role, surface)` / `ui.special(name)` so text always carries
  the surface background (no `49` holes). The tests assert this per theme.
- `special("status"/"status_accent")` adds `A_REVERSE` on the `terminal` theme
  (all backgrounds are `-1` there) → Vim-style statusline without hard-coded colors.
- Themes: `THEME_NAMES` (14) + `THEME_LABELS`; `pair_spec(theme)` is the single table
  used by `init_theme`. Add a theme = add to `THEME_SPECS` + `THEME_NAMES` + labels.

### Chrome ladder (why it looks the way it does)

| Layer | Pair | Catppuccin bg |
| :--- | :--- | :--- |
| Header (row 0) | `special("header")` | `chrome` 233 |
| Key-hint bar (h-2) | `special("footer")` + `footer_key` | `chrome` 233 |
| Status strip (h-1) | `special("status")` + accent rail `▌` | `chrome_hi` 236 |
| Sidebar | `attr(role, "panel")` | `panel` 235 |
| Bottom sheets | `surface="overlay"` | `overlay` 238 |

`ui.draw_bottom_bars(stdscr, hints, status, active_input, right_status)` is the only
bottom-bar renderer in both apps. Hints are `(key, label)`; `right_status` is the
right-aligned pane indicator (`panes 1·2`).

## 3. Prefs (single XDG file, merge-on-write)

`~/.local/state/study-desk/ui.json` — `load_ui_prefs` / `save_ui_prefs`. The UI
facade forwards current paths to [config/prefs.py](../study_desk/config/prefs.py).
Detector callbacks come from [config/detection.py](../study_desk/config/detection.py)
and are resolved through the facade when Settings uses them.

| Key | Values | Owner |
| :--- | :--- | :--- |
| `theme` | one of `THEME_NAMES` | both |
| `thinking` | `auto\|on\|off` | vault-ai |
| `open_mode` | `tile\|float\|inline\|obsidian` | both (`Enter` default) |
| `vault_dir` | Classes path, stored as `~` | both (`ui.detect_vault_dir`) |
| `todos_db` | todos.db path, stored as `~` | both (`ui.detect_todos_db`) |
| `ai_model` | local HF/MLX id or Ollama tag | both (`ui.detect_ai_models`) |
| `sketchybar` / `reminders` / `windowing` | `auto\|on\|off` | both (`ui.detect_os_hooks`) |
| `show_preview` | bool | course (`p`) |
| `show_sidebar` | bool | course (`b`, session-only; boot forces shown) |
| `show_left` / `show_right` | bool | vault-ai (`b` / `v`) |
| `class_preview_limit` | int (`3\|5\|8\|10`, default `5`) | course (Settings) |
| `class_page_size` | int (`5\|10\|15\|20`, default `10`) | course (Settings) |
| `due_preview_limit` | int (`5\|10\|15\|20\|30`, default `15`) | course (Settings) |

On first load, migration checks the legacy XDG state file under
`course-hub/ui.json`, followed by `~/.config/course-hub/ui.json`. Merge writes
preserve existing on-disk keys. The UI exposes fields from `normalize_prefs`.
Register pane visibility fields in `PANE_PREFS`. Env overrides: `STUDY_TUI_THEME`, `STUDY_DESK_OPEN_MODE`, `STUDY_DESK_VAULT_DIR`, `TODO_DB_PATH`, `VAULT_ASK_MODEL`, `VAULT_ASK_THINKING`.

### Settings sheet, detection & config.env sync

`ui.settings_loop(stdscr, prefs, draw_bg, on_save)` is the shared full-bleed
Settings modal used by both apps. Fields are `vault_dir`, `todos_db`, `ai_model`,
`open_mode`, and the three OS hooks. Keys: arrows select, `Enter` edits, `Space`
cycles a toggle/choice, `a` **auto-detects only the focused field**, `e` types a
path, `Esc` closes. `ui.apply_auto_detect` never touches other fields.

* `path_picker_loop(start, mode="dir|file")` — folders first, `Ctrl-S` selects the
  current folder, `Ctrl-H` goes up, typing filters, and the right split previews
  the selected folder's contents or file text.
* `model_picker_loop(models)` — searchable list built by `ui.detect_ai_models()`:
  cached `models--*` entries under the HF hub plus a non-spawning Ollama `/api/tags`
  probe. `Ctrl-R` refreshes.
* `ui.sync_config_env(prefs, config.env)` merges `STUDY_DESK_VAULT_DIR`, `TODO_DB_PATH`,
  `VAULT_ASK_MODEL`, and `STUDY_DESK_OPEN_MODE` into `config.env`, preserving other
  keys and forcing `0600`.

## 4. Bottom sheets (the one modal idiom)

Both apps render every overlay as a **full-bleed bottom sheet**, never a centered card:
one continuous `overlay` surface, no repaint of the rows above, bottom border at
`h-3`, so the two chrome rows stay interactive.

```python
box_h = ui.draw_sheet_geometry(h, body_rows)   # clamp to terminal
y0    = ui.sheet_origin(h, box_h)              # h-2-box_h
ui.draw_sheet(stdscr, y0, box_h, "Title", surface="overlay")
ui.sheet_footer(stdscr, y0, box_h, footer, right=pos)
```

| Sheet | Builder | Notes |
| :--- | :--- | :--- |
| Which-Key | `which_key_loop` / `_which_key_layout` | 1/2/3 columns (`w<60 / <84 / ≥84`), whole groups per column, auto-scroll keeps the selection visible |
| Telescope | `telescope.open_telescope` | prompt row + `├──┬──┤` split: results left, preview right. Query edits use a 120 ms debounce and the sheet restores blocking input |
| List picker | `picker_loop` | course/model/source pickers |
| Theme picker | `theme_picker_loop` | redraws the backdrop when the previewed theme or terminal size changes; Esc reverts |
| Confirm | `confirm_loop` | destructive guard; **only `y`/`Y` confirms** |

Geometry contract: body rows are `y0+1 … y0+box_h-3`, footer at `y0+box_h-2`.

## 5. Study Desk (`study_desk/course/`)

**Role:** navigator + dispatcher (preview off by default; no in-app reading loop).

### State
`pane` (`0` courses, `1` items, `2` preview), `course_idx` (`0` = ★ Due Soon),
`item_idx`, `expanded{docs,assignments,notes,transcripts,ai_chats}`,
`folder_state{path: bool}`, `show_sidebar`, `show_preview`, `zen`, `open_mode`,
`show_home`, `home_idx`, `summary_expanded`, `vim = ui.VimNav(half=5)` (`feed` = arrows/modifiers only; `feed_vim` adds `h`/`l` pane, `j`/`k` row, `g`/`G` top/bottom, used only when no text field is focused).

### Cold start
`course` opens the **Home screen** (`show_home=True`): ASCII-art dashboard with
`[Enter] Open Study Desk`, `s`/`,` Settings, `t` Theme, `a` Vault AI,
`u` Upload/Import, and the top 3 active/upcoming courses (Enter on a course jumps
straight to it). `H` or the Which-Key **Home Screen** action returns here.
`--course NAME` skips Home and lands in that class; `--home` forces Home.
Inside the Hub: `pane=0`, `course_idx=0` (Due Soon), preview hidden, sidebar shown;
the item pane lists everything due in 14 days and the preview stays closed until asked.

### Responsive layout — `_visible_panes(w)` / `_layout(w)`

| Condition | Panes |
| :--- | :--- |
| focus 0 (course list) | courses + items — **pane 3 always steps aside**, at any width |
| `w ≥ 108`, focus 1 or 2 | every visible pane (`[0,1]`, `[0,1,2]`, …) |
| `w < 108`, focus 0 | courses + items |
| `w < 108`, focus 1 or 2 | items + preview (preview open) / courses + items (closed) |
| `zen` | courses + preview (no item list) |

Pane 3 is the *reading* pane for the item list: choosing a class (`1`, `h`) drops it and
widens the list; `2`/`3`/`l`/`p` bring it back. `p` from the course list also moves focus
to the item pane, because there is no pane 3 to read beside the course list.

`_layout` returns `{pane: (x, width)}`; separators are 1 column before each pane after
the first. `draw()` must tolerate a missing pane 1 (zen) — titles/`bounds` are guarded.

### Navigation

| Keys | Action |
| :--- | :--- |
| `Tab` / `Shift-Tab` / `←` / `→` / `h` / `l` | move pane (right **reveals** the preview) |
| `1` `2` `3` | focus/reveal that pane directly |
| `↑` `↓` / `j` `k` / Home / End / `g` `G` | move selection / scroll preview / jump to edges |
| `Ctrl-D` `Ctrl-U` `Ctrl-F` `Ctrl-B`, PgUp/PgDn | half/page scroll |
| `b` | hide/show the course list (session) |
| `z` | zen: courses + preview |
| `p` | toggle preview |
| `Enter` | open in `open_mode`; on a section header collapse/expand; on `[+ New Course]` create |
| `o` / `v` / `O` / `C` | inline / floating / Obsidian / Canvas URL (read-only guard applies) |
| `!` | force-edit the selected read-only file once |
| `e` / `Y` | expand/collapse the AI summary; open it in Obsidian |
| `/` `f` | Telescope files / live grep |
| `\` | in-place filter |
| `L` | link note ↔ task |
| `n` `F` `R` `N` | note (from a task: auto-title + link) / subfolder+note / rename note / new course |
| `x` `i` `m` `s` `S` `A` `d` `a` `w` | task done, intention, move, sync, syllabus, archive, lecturedl, vault-ai, vault-ai+web |
| `u` / `U` / `M` | Upload/Import, summarize selected, summarize all missing |
| `Q` `E` `T` `,` `H` | quizzes, theme, Settings, Home |
| `Space` / `?` | Which-Key |

### Row model (`build_middle_rows` / `build_due_soon_rows`)
The middle pane has distinct collapsible sections, in order: **Course Docs**
(`Syllabus.md`, `Modules.md`, `Index.md`), **Assignments & Homework**, **Tests & Quizzes**,
optional **Other Tasks** (catch-all emitted only when non-empty), **Notes**
(human `.md` only), **Transcripts** (`.txt`/`.srt`/`.md`), and **AI Chats**
(`AI/**`). Each section is one `section_toggle` row (`▾/▸`, count) that Enter or a
click collapses; `expanded` persists in memory. Non-search views cap each section at
`class_preview_limit` (default `5`, open items prioritized in task sections) and append
a selectable `load_more` row (`Show N more`) that expands by `class_page_size` (`10`).
In **★ Due Soon**, an interactive toolbar supports time windows (`7d`/`14d`/`30d`, `W`),
views (`By Type` separated vs `Timeline` horizon bands, `V`), `due_preview_limit` (`15`)
pagination, and a toggleable **AI Study Planner** (`P`) in Pane 3. `_is_selectable` excludes plain
headers/spacers/section empties/empty hints, so `_selected_middle_item` can land on
a section header or `load_more` row. `_reset_course_state` deliberately starts on the first real file,
not a header. Generated `-summary.md` files and `AI/summaries/` (plus legacy `.ai/`)
are never listed. Folder tree: root items first, then `▸/▾` folders by depth; `folder_state`
defaults open.

### Telescope scope ladder (`_telescope_scopes`)
Narrow → wide `[file, course, vault]`; the start follows the focused pane:

| Pane | Default scope |
| :--- | :--- |
| 0 (courses / Due Soon) | Whole Vault |
| 1 (items) | This Course |
| 2 (preview) | Current File |

`Tab` cycles the scope; `Ctrl-G` toggles files↔grep. **The prompt is a real text field**:
printable keys always type, so the only open bindings are `Enter` (current `open_mode`),
`Ctrl-O` (here) and `Ctrl-V` (float) — a stray `o`/`v` in a query can never launch a file.
The scope label sits on the prompt row (`> query▏ · This Course`) so "what I type" and
"where it searches" read as one control; the hit count is the footer's right cell.
The preview strips YAML frontmatter and shows a few lines of context around grep hits.

### Data

`CourseStore` gets browser paths from [vault/layout.py](../study_desk/vault/layout.py)
and reads task and Canvas UID maps from [storage/todos.py](../study_desk/storage/todos.py).
The browser walks nested notes, transcripts and exports. Vault Ask indexes the
top level of the course's supported folders.
[storage/chats.py](../study_desk/storage/chats.py) owns chat persistence and delegates
Markdown export to [vault/exports.py](../study_desk/vault/exports.py). `create_dated_note` writes clean stems (`title:` quoted via
`ui.yaml_str`), `rename_note` moves folders and rewrites `title:`/H1,
`migrate_note_titles --apply` renames legacy `YYYY-MM-DD-*` and rewrites wikilinks.

### Home, Settings & Upload (inside `course`)

* **Home** (`draw_home`, `_home_rows`, `_dispatch_home_row`) paints the ASCII
  dashboard, five actions, and top-3 courses from `_top_courses()` (nearest open
  due date, then open count). Enter activates the selected row; `H` returns from
  the Hub. `main()` sets `show_home = not args.course or args.home`.
* **Settings** (`_open_settings` → `ui.settings_loop`) saves through
  `_apply_settings`: theme/open-mode update live, a changed `vault_dir`/`todos_db`
  rebuilds `CourseStore`, and `ui.sync_config_env` mirrors `config.env`. OS hooks
  resolve through `_apply_os_hooks`; when `windowing` is off, tile/float degrade to
  `$EDITOR`/Obsidian and long-running tools run inline; when `reminders` is off,
  `canvas-sync --no-reminders` is used; SketchyBar triggers are skipped.
* **Upload/Import** (`_run_upload_import`) is shared by Home `u` and Hub `u`:
  file picker → target course → document type → optional AI summary.
  `lecture` calls `lecturedl transcribe <file> --course C --transcript-dir <Course>/Transcripts`; `syllabus` calls
  `canvas-sync --import-syllabus`; `reference` copies into `Files/`; `note` copies
  into `Notes/` (YAML `course`/`title`/`type` added). Text imports can queue
  `vault-ask --course C --summarize-file <path>` in the background.

### AI summaries & read-only locks

* `summary_path_for` is `<Course>/AI/summaries/<stem>-summary.md`; legacy
  `.ai/summaries/<stem>-summary.md` and `Notes/<stem>-summary.md` are still read via
  [vault/summaries.py](../study_desk/vault/summaries.py).
* The preview banner is a **virtual overlay** drawn by
  `ui.render_summary_banner` above the Markdown: green border, first 4 non-empty
  lines, `e` toggles full/collapsed, `Y` opens the summary in Obsidian. The source
  file is never modified.
* Only `Notes/` and `AI/` course files are editable. `_readonly_guard` blocks
  editor opens for Docs/Assignments/Exams/Transcripts and any non-writable file;
  `_show_readonly` opens Obsidian instead, and `!` force-edits once. Imported
  syllabi and lecturedl transcripts are `chmod 444` at write time.

## 6. Vault AI (`study_desk/chat/`)

**State:** `pane` (`0` history, `1` conversation, `2` context), `show_left`,
`show_right`, `active_session_id`, `composer_text/composer_cursor/composing`,
`prompt_history/hist_idx`, `auto_follow`, `web_enabled`, `thinking_mode`,
`focused_file`, streaming thread + `queue`.

### Composer (persistent, bottom of the conversation pane)
- Drawn on **every** frame (`Ask` box, 3 rows at `h-5..h-3`); the canvas shrinks by 3.
- `i` / `a` / `Enter` focuses it; text is **not** sent until `Enter`.
- `Enter` sends (slash commands included), `Esc` closes but keeps the buffer,
  `↑`/`↓` recall history, `Ctrl-A/E/U/W`, `←/→`, `Home/End`, `Del` edit.
- Submitted text goes to `_handle_submitted_text` (slash commands: `/help /clear
  /unload /think /export /append /sum /file /web /course /model`), else inference.

### Keys

| Keys | Action |
| :--- | :--- |
| `i` `a` / `Enter` | focus / send-or-open composer |
| `Enter` on history | load that chat |
| `Enter` on context | open the focused source in `open_mode` |
| `↑` `↓` / Home / End, `Ctrl-D/U/F/B` | scroll per pane (printable letters type) |
| `h` `l` `Tab` / `1` `2` `3` | cycle / focus panes |
| `b` `v` | toggle history / context (persisted) |
| `d` | delete chat → **confirm sheet, default No** |
| `X` | clear messages → confirm sheet |
| `n` `p` `r` | new / pin / rename chat |
| `f` `S` `o` `V` `O` | focus file / summarize / open here / float / Obsidian |
| `e` `A` `y` | export to `<Course>/AI/` / append reply to doc / copy reply |
| `w` `t` `c` `m` `u` `Q` `E` `T` | web, thinking, course, model, unload, quizzes, theme |

In narrow terminals, `views.pane_bounds` drops the context pane below 92 columns
(below 68 when history is hidden). The composer stays visible.

`stream.py` starts one background turn with a snapshot of its session and context.
The UI thread drains the queue, records the reply in the originating session, and
restores blocking input when the turn ends.

## 7. Verification recipes

```bash
./tests/run-tests.sh                  # 110 checks incl. TUI invariants
python3 -B tests/tui_probe.py         # helpers only (stub_curses/RecordingScreen/Scene)
course --migrate-note-titles          # dry run of legacy note renames
```

Real-terminal smoke test (the suite cannot see color/geometry):

```bash
tmux -L smoke new-session -d -s c -x 140 -y 38 \
  "STUDY_DESK_NO_PROBE=1 XDG_STATE_HOME=/tmp/s course --vault-dir /tmp/v --db-path /tmp/t.db"
tmux -L smoke send-keys -t c " "; tmux -L smoke capture-pane -p -t c
tmux -L smoke capture-pane -p -e -t c   # add -e to inspect SGR colors
```

## 8. Gotchas (each one has bitten us)

1. **Esc must not swallow typing.** `read_key` only consumes a sequence after `ESC [`
   or `ESC O`; anything else is pushed back with `unget_wch`. Without this, keys typed
   while a search subprocess runs are lost.
2. **`run()` has no `h`/`w`.** Compute `h, w = self.stdscr.getmaxyx()` at the top of
   each run-loop iteration; nav/paging math uses them.
3. **Full-width `draw_box`** may write the last column; it is safe because the sheet's
   bottom row is `h-3`, never `h-1`.
4. **Never repaint above a sheet.** Fill only the sheet's own rows; `draw_bg()` runs
   **once per sheet** (and after a resize), never per keypress (a base-colored band was
   the old "floating card" bug).
5. **A sheet with a text prompt must not bind printable letters.** Telescope types every
   printable key into the query; open actions live on `Enter`/`Ctrl-O`/`Ctrl-V`. Binding
   `o` there opened the selected file on the first keystroke of a query.
6. **One refresh per frame.** `draw()` itself refreshes, so a sheet loop that calls
   `self.draw()` every iteration paints the page (sheet gone) and then the sheet again —
   the "Telescope flashes on each letter" bug. Paint the backdrop on the first frame and
   on resize only.
7. **`special("status")` is reversed on the terminal theme** so the bar never
   disappears into an unknown terminal background.
8. `STUDY_DESK_HEADLESS=1` fakes document opens (`[headless] …`) and disables the
   course backend probe; `STUDY_DESK_NO_PROBE=1` disables the vault-ai probe too.
9. Never call `aerospace focus --window-id` from a launcher (0.21.3 crash #1311);
   window creation lives in `scripts/open-doc.sh` only.
10. `open_document()` is non-blocking (`Popen`); never wait on `open-doc.sh`.
11. **Never `tmux kill-server`** in a smoke test — it kills the user's `quick` session.
12. **Printable letters type; vim motions are gated.** `VimNav.feed` handles only
    arrows/Home/End/Page and `Ctrl-D/U/F/B` (always safe in text fields). `j/k/g/G/h/l`
    navigation lives in `VimNav.feed_vim`, which the main loops call **only when no
    Telescope/prompt/composer is focused**, so those letters still type in every field.
13. **Summaries live in a dedicated folder, sources are immutable.** Write only to
    `<Course>/AI/summaries/`, never into `Notes/` or the source document; read the
    legacy `.ai/summaries/` and `Notes/` paths for old caches.
14. **Sanitize `$TERM` before `curses.wrapper` and avoid `EAW=W` emojis.** macOS
    system ncurses 6.0 has a `repeat_char` (`rep`) bug that casts repeated
    non-ASCII code points to 8-bit `char` when `$TERM` (such as `xterm-ghostty`)
    advertises `rep`, corrupting block art, horizontal rules, and bottom sheets.
    Call `ui.sanitize_curses_term()` before `curses.wrapper()` (switches to
    `xterm-256color`), and keep all TUI glyphs single-width (`EAW != W/F`, e.g.
    `◆` instead of `⚡`) so rows never overflow pane dividers.

## 9. Change recipes

- **New key**: add to the app's `ACTION_GROUPS` / `WHICH_KEY_GROUPS`, `_hint_items()` /
  `HINT_ACTIONS`, the `run()` dispatch, and the key table above. Inside a sheet that owns
  a text prompt, bind only non-printable keys (`Enter`, `Ctrl-X`, `Tab`).
- **New theme**: `THEME_SPECS` + `THEME_NAMES` + `THEME_LABELS`; update the pair-count
  assertion in `tests/run-tests.sh` (`>= 38`, derived from `PAIR_IDS`).
- **New modal**: build it with `draw_sheet` / `sheet_footer`; never a centered box.
- **New pref**: `_normalize_prefs` + `load_ui_prefs` + (if boolean panes) `PANE_PREFS`,
  add it to `SETTINGS_FIELDS` if it belongs in Settings, then document it in §3.
- **New settings field**: add `(key, label, kind)` to `SETTINGS_FIELDS`, a branch in
  `setting_display`/`apply_auto_detect`, and (if it has an env override) a
  `CONFIG_ENV_KEYS` entry. Never reset sibling fields in auto-detect.
- **New section**: extend `build_middle_rows` with another `_append_section(...)`;
  add the key to `expanded` defaults and the section tests.
- **New pane**: extend `_visible_panes`/`_layout` and guard every `bounds[...]` access;
  add a geometry test for narrow widths.
