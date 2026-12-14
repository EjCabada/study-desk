# Study Desk package map and refactoring roadmap

Keep the checkout runnable without installation and the installed commands usable through `uv tool install .` or `pipx install .`. Move one responsibility at a time behind the existing commands, starting with paths and config. Keep both event loops in place until their data, drawing and command dependencies have independent tests. All package names below are **proposals**. The current package contains only `__init__.py` and `entrypoints.py`.

[Duplication map](#cross-file-duplication-and-package-ownership) · [Dotfiles](#dotfiles-boundary) · [PR sequence](#pr-sequence) · [Verification](#verification)

## Reading the ranges

Ranges are inclusive, one-based, from the **2026-12-13 working tree** based on `92f23df`. The checkout includes local changes to both TUIs, the kit, the runner and [TUI architecture](TUI_ARCHITECTURE.md). Use the symbols to relocate code after each merge, for example `rg -n 'def (_open_telescope|read_key)' bin/course share/study-tui/study_ui.py`. The prefixes below identify the exact inputs even before the changes are committed.

| Source | Lines | SHA-256 prefix |
| --- | ---: | --- |
| [bin/course](../bin/course) | 5236 | `a4833576ec01` |
| [bin/vault-ai](../bin/vault-ai) | 2358 | `d2d1f638631e` |
| [bin/vault-ask](../bin/vault-ask) | 3983 | `430c8af5f736` |
| [bin/canvas-sync](../bin/canvas-sync) | 1556 | `2bc420751258` |
| [bin/lecturedl](../bin/lecturedl) | 1355 | `98de7664051a` |
| [study_ui](../share/study-tui/study_ui.py) | 2860 | `a8c8f6b246f3` |
| [runner](../tests/run-tests.sh) | 1719 | `a8d98fef7388` |
| [probe](../tests/tui_probe.py) | 161 | `9848d37b6527` |

## Cross-file duplication and package ownership

Each destination is relative to `study_desk/`. The table distinguishes identical implementations, variants with different behavior, and code already shared.

| Proposed owner | Current sources | What belongs together |
| --- | --- | --- |
| `config/paths.py`, `config/env.py` | course 38–42, 1722–1740 · vault-ask 42–59, 155–178 · canvas-sync 41–50, 116–136 · vault-ai 39–45, 526–539 · study_ui 47–65, 94–137 | Share defaults and key/value parsing. Vault AI already calls Vault Ask. Canvas and Ask accept `export` and remove paired quotes. Course strips edge quotes and treats `export` differently. Canvas propagates read errors where the others tolerate them. Keep policy at each caller. |
| `config/prefs.py`, `config/detection.py` | study_ui 66–99, 356, 471–859 · course 1655–1660, 1742–1751, 3048–3075 · vault-ai 527–544, 1059–1081 | One prefs implementation already handles legacy migration, normalized merge writes and four Settings keys mirrored to `config.env`. Share save plumbing. Rebuilding a course store and changing a chat model remain separate callbacks. |
| `integrations/tools.py`, temporary UI loader | course 45–107, 117–130 · vault-ai 41–107 · vault-ask 126–133 | The two `_load_study_ui` functions and two GUI environment builders are identical. Share sibling lookup and GUI PATH setup. Only Ask adds `OLLAMA_KEEP_ALIVE`. Keep the `STUDY_DESK_UI_PATH` override and `sys.modules["study_ui"]` reuse. |
| `storage/sqlite.py`, `storage/todos.py` | course 316–333, 362–396, 725–813, 1099–1131 · canvas-sync 1175–1212, 1224–1415 · vault-ask 2953–3034 | Duplicate task/link DDL and connection setup. Share UID and title/tag lookups. Keep separate operations for sync, explicit reopen, move, archive and read-only-first progress. Keep the sync cutoff and statistics in Canvas. |
| `storage/chats.py`, `storage/embeddings.py` | vault-ai 113–348 · vault-ask 1557–1661 | Both use WAL. Chat uses short connections, foreign keys and JSON source lists. Embeddings keep a connection and store model/hash-keyed vectors. Share connection options only. Move Markdown export (vault-ai 350–422) to `vault/exports.py` behind the existing method. |
| `vault/frontmatter.py`, `vault/notes.py`, `vault/files.py` | course 156–172, 986–1035 · study_ui 2757–2860 · canvas-sync 139–180, 212–218 · vault-ask 536–568, 2879–2883 · vault-ai 418–422, 1594–1610 | Reuse delimiter scanning, escaping, section insertion and atomic replacement. Ask needs list metadata and original line offsets. The two scalar writers quote differently. Course detects aliased links and stops at the next H2, while the shared append helper stops at any heading. Canvas skips unchanged writes and preserves user sections. |
| `vault/layout.py`, `vault/summaries.py` | course 109, 133–141, 284–314, 398–723, 4141–4165 · canvas-sync 54, 306–307, 1093–1101 · vault-ask 767–902, 1592–1601, 2797–2883 | Identical exam regex and term label. Share course paths, hash function and cache candidate order. Preserve recursive browsing vs the index's narrower course scan, explicit course roots vs ancestor discovery, and the adjacent-file fallback outside Classes. Course scans 16 header lines for freshness. Ask parses metadata and requires a nonempty body. |
| `ui/theme.py`, `ui/terminal.py`, `ui/widgets.py` | study_ui 139–465, 1089–2279, 2354–2564 · course 1803–1808, 2138–2146, 3013–3046, 4779–4783 · vault-ai 652–657, 710–714, 1015–1057, 2022–2026 | Palette, key decoder, navigation, sheets and bars already have one owner. Identical TUI methods include `_init_curses`, `_open_theme_picker`, `prompt_input`, `_safe_addnstr` and `_hovered_pane`. Share small functions. Leave action tables and the streaming timeout callback in their apps. |
| `ui/markdown.py` | study_ui 865–1083, 2282–2343 · course 1516–1575, 2957–3000, 3650–3659 · vault-ai 428–436, 716–772 | One row/span renderer already serves both apps. Vault AI's wrapper returns rows, while the kit's `render_markdown_lines` paints a screen. Keep both interfaces distinct. Canvas HTML conversion and Ask's line-aware chunking serve different purposes. |
| `integrations/documents.py`, `ui/terminal.py` | study_ui 2570–2751 · course 3795–3828, 4052–4094, 4751–4777 · vault-ai 1779–1846, 1862–1909 | The window bridge is shared. Extract repeated editor argv, focus-reporting suspension, `endwin` and restoration in `finally`. Keep edit permissions, reload and target selection with the caller. |
| `ask/runtime.py`, `ask/turns.py` | vault-ask 181–224, 396–525, 3052–3200, 3673–3797 · vault-ai 659–673, 1143–1324 · course 1777–1801 · study_ui 670–734 | Share non-spawning probe primitives and cache timing, preserving each caller's flags and fallback label. Chat reimplements file scoping, cache checks, map/reduce and source assembly despite importing Ask. Share the turn pipeline with callbacks for progress, tokens and cancellation. Preserve prompt and context differences until tested. |

### Entrypoints and dependency direction

- Both checkout scripts and [console functions](../study_desk/entrypoints.py) should call the same package `main(argv=None)` in `canvas/cli.py`, `ask/cli.py`, `chat/cli.py` or `course/cli.py`. Use lazy imports. Keep core imports free of curses, network requests, database creation and model startup. Views depend on the shared UI. Storage and engines never import views or executables.
- For a direct checkout run, resolve the repo root from the real script path before the first package import. For a vendored sibling executed by a subprocess, use the parent of `study_desk/` on the import path. The parent of `_vendor/bin/` alone cannot resolve the package. Apply the same distinction to direct imports of the kit. Test direct, symlinked and vendored execution from another directory with no `PYTHONPATH`. Pass the actual tool directory through to sibling discovery. Moving `__file__` into a package changes its meaning.
- Keep the script names and wheel layout in [pyproject.toml](../pyproject.toml) 18–30 and the five `study_desk.entrypoints` function names. Keep executable siblings under `_vendor/bin` for subprocesses and the kit under `_vendor/share`. `lecturedl` remains a Bash pipeline invoked by `execv` (entrypoints 64–69). Its config reads at 15–69 and 1298–1313 and its sibling `vault-ask` call at 1315–1337 are external consumers. Its success display still checks `Notes/` at 1328. Preserve canonical writes to `AI/summaries/` and address the display separately.
- Keep `share/study-tui/study_ui.py` as a compatibility module. [install.sh](../install.sh) 166–212 imports it by absolute path. The tests replace its prefs paths and detector functions (runner 97–113, 1248–1256, 1395–1405). Forward current values or inject these dependencies at call time. A copied constant or imported function that only sees its original globals will bypass these overrides.
- Keep the original importable symbols during the transition, including `vault_ask_lib`, `ChatStore`, `CourseStore`, the TUI classes and `import_syllabus`. Move tests to the package as the implementations land. Retain a small set of direct launcher tests. Remove transitional forwarding only after all callers have moved.

### Dotfiles boundary

Checked against `~/dotfiles/AGENTS.md` and `~/dotfiles/docs/RECENT_CHANGES.md`. The five Stow wrappers use `STUDY_DESK_REPO` and `exec "$REPO/bin/$TOOL" "$@"`. Keep the checkout self-contained. `dotbrief --tui` reads [TUI architecture](TUI_ARCHITECTURE.md).

| Consumer in `~/dotfiles` | Contract to test |
| --- | --- |
| `lib/todo_tui/db.py`, SketchyBar, Reminders | `~/.local/share/todo-tui/todos.db` shares `tasks` and `canvas_links` with Study Desk. Leave `focus_state` alone. Preserve `todo done`, `todo sync`, `todo_updated`, `set_intent_task` and opt-outs. |
| `bin/.local/bin/dotbackup` | Preserve both SQLite paths, including `~/.local/share/vault-ai/chats.db`, and the 0600 `~/.config/canvas-sync/config.env`. Use test data only. |
| `lib/theme/adapters.py` 47–62, 850–914, `dotdoctor` | The adapter checks for the kit file, maps a theme name and merges `theme` into `$XDG_STATE_HOME/study-desk/ui.json` (default `~/.local/state/study-desk/ui.json`). Retain 14 names, terminal fallback, 45 pairs including the callout surface, and `STUDY_TUI_THEME` precedence. No file watcher is needed. |
| `scripts/open-doc.sh` 11–13, 43–49 | Preserve `STUDY_DESK_OPEN_DOC`, tile/float, line, title, working directory, `--exec`, and detached `Popen`. Test argument order. The bridge consumes everything after `--exec` as child argv, while study_ui 2729–2733 currently appends `--pause` after it. Treat a correction as a separate behavior change. |

## PR sequence

Run `./tests/run-tests.sh` at every step. **Runner** gives existing test line ranges for that PR. **Add** describes missing evidence to include with the change. Use the probe for the named UI cases and pure temporary fixtures for engine or storage cases. Each row is one PR. Move constants with their consumers, including Ask’s retrieval and prompt constants at 60–111 and terminal-only colors at 113–123. When ranges overlap, move only the remaining responsibility and leave a delegate at the old call site until its consumers migrate.

### 0. Establish a reliable baseline

| PR | Scope and source lines | Runner and checks to add |
| --- | --- | --- |
| 0a. Isolate OS detection | runner 1248–1259, 1369–1390 · study_ui 737–755 · course 4751–4777 | **Runner 1205–1516** depends on local windowing detection. **Add** explicit enabled and disabled cases using `Scene` and `RecordingScreen`. Expect the read-only hint for enabled tile and headless Obsidian fallback for disabled tile. Keep the force-edit check. |
| 0b. Exercise actual commands | entrypoints 21–69 · course 1784–1797 · vault-ai 86–103 · pyproject 18–30 | **Runner 1622–1647** checks names and executable bits only. **Add** the wheel check below. Use an explicit `SourceFileLoader` for extensionless Python during transition, as Vault AI already does. Test Course's optional status lookup separately with a fake backend. |
| 0c. Prepare package imports | runner 27–52, 1274–1277, 1380–1390, 1656–1673 · install.sh 166–212 · course 45–74 · vault-ai 57–83, 106–107 | **Runner 55–114, 824–835, 1527–1698**. **Add** recursive compile/import auditing of `study_desk/**/*.py`, allowing the local package alongside stdlib. Extend the glyph check to moved UI code. Replace the literal chmod source search with the existing file-mode assertion. Test the shared loader, override path and installer-style import outside the repo before introducing package imports. |

### 1. Shared data and storage

| PR | Extraction and source lines | Runner and checks to add |
| --- | --- | --- |
| 1. Paths and env | Move defaults, env parsing, sibling lookup and GUI PATH from `config/paths.py`, `config/env.py` and `integrations/tools.py` in the map. Keep CLI resolution in course 5196–5198, vault-ai 2303–2336, vault-ask 3470–3490 and canvas-sync 1467–1497. | **Runner 55–114** checks naming and fallbacks. **Add** table cases for `export`, quotes, embedded equals, missing files, legacy aliases, PATH and conflicting CLI/env/config values. Ask and Vault AI currently set a nonempty `--db-path` default that can mask overrides. Capture this before changing precedence. |
| 2. Preferences | Extract study_ui 47–99, 356, 471–631, 758–802 into config. Keep path and detector overrides live in the facade. | **Runner 55–114, 1037–1041, 1310–1338, 1504–1515**. **Add** interleaved theme and pane saves, migration order, untouched config comments and secrets using fake values, and 0600 permissions. |
| 3. SQLite and reads | Extract connection policies and common task/link DDL from course 316–333, 729–770 and canvas-sync 1224–1259, 1280–1286. Move course 362–396 and vault-ask 2953–3034 queries to the todo repository. | **Runner 214–230** checks progress and completed slugs. **Add** missing DB, empty schema, pre-existing dotfiles schema, UID and title fallback, and a second writer. Verify reads do not create a missing DB. Preserve 5 s writer and 3 s progress timeouts. |
| 4. Task mutations | Move SQL from course 725–813, 1099–1131 and canvas-sync 1175–1212, 1262–1415. Keep file moves, stats, notifications and explicit completion actions in their services. | **Runner 214–230, 1179–1193** cover downstream consumers only. **Add** two imports of the same UID, changed due date, completed and past events, explicit reopen, move, archive isolation, foreign keys and rollback. Check dry-run with absent and existing DBs. |
| 5. Chat and vector stores | Move vault-ai 113–348 and vault-ask 1557–1661 as separate repositories. Keep the export method delegating to its file writer. | **Runner 185–195, 242–286, 1057–1065** checks invalidation, CRUD, deleted-session guard and confirm. **Add** opening an existing DB, cascade deletion, web/source round trip and independent model keys. |
| 6. Vault text helpers | Extract frontmatter, scalar, link and atomic file operations from the map. Include study_ui 2794–2812 for clean stems and vault-ai 350–422 for chat export. | **Runner 272–285, 770–787, 877–936, 1179–1193**. **Add** quoted punctuation, list metadata, first citation line, nested headings, alias dedupe, unchanged bytes/mtime and filename collisions. |
| 7. Paths and summary cache | Move term, exam, course layout and summary functions from the map. Keep course 2059–2081 as presentation and vault-ask 2886–2950 as orchestration. | **Runner 202–212, 1357–1367, 1411–1434**. **Add** both legacy paths, canonical precedence, custom roots, empty/stale summaries, outside-vault files, source immutability and browser vs index inclusion lists. |

### 2. Shared curses kit and system integrations

| PR | Extraction and source lines | Runner and checks to add |
| --- | --- | --- |
| 8. Palette and terminal | Move study_ui 139–353, 358–465 into theme and terminal modules. Consolidate course 1803–1808 and vault-ai 652–657. Keep one mutable active theme. | **Runner 615–638, 837–850, 1270–1288, 1433–1434**. **Add** `stub_curses` tests for switching and reverting on 8/256 colors, terminal status reversal and fallback. Compare theme names with the dotfiles adapter. |
| 9. Input and drawing | Move study_ui 1089–1456 to terminal, input and drawing helpers, then 865–1083, 2282–2343 to Markdown. Share pane hit testing at course 4779–4783 and vault-ai 2022–2026. | **Runner 283–285, 297–464, 600–613, 845–850, 938–951, 1411–1434**. **Add** `RecordingScreen` cell and attribute comparisons for wrapped citations, mouse bounds, Esc followed by a letter, and restoration of both idle and stream timeouts. |
| 10. Sheets | Move study_ui 1462–1718, 2354–2564 into widgets. Consolidate course 3013–3046 and vault-ai 1025–1057 around app-provided actions and callbacks. | **Runner 297–464, 726–746, 852–874, 953–985, 1144–1159**. **Add** resize and Esc rollback via recorded frames. Check full width, no repaint above the sheet, intact bottom bars and only y/Y confirming deletion. |
| 11. Settings | Move study_ui 637–755, 805–859 to detection/display helpers and 1721–2279 to `ui/settings.py`. Adapt course 3048–3075 and vault-ai 1059–1081. | **Runner 1310–1338, 1504–1515**. **Add** recorded key sequences for cancel, auto-detection of one field, store rebuild vs model switch, no model spawning and unchanged neighboring values. |
| 12. External actions | Extract openers and inline terminal handling from the map. Isolate notifications in `integrations/desktop.py` from canvas-sync 1418–1442 and course 1132–1141, 4410–4489. | **Runner 601–609, 790–795, 1369–1379** covers URI and headless paths. **Add** fake subprocess assertions for bridge argv, no wait, PATH, restore after exceptions, `--no-reminders` and `todo_updated`. A headless open skips the real bridge. |

### 3. Canvas engine, then Vault Ask

| PR | Extraction and source lines | Runner and checks to add |
| --- | --- | --- |
| 13. Canvas parsing | canvas-sync 51–60, 183–209, 221–337, 343–526, 532–671, 785–796 → `canvas/events.py` and `canvas/html.py`. | **Runner 27–52** only compiles this parser. **Add** offline ICS fixtures for folding, escaped strings, time zones, all-day dates, aliases, exams, colliding slugs and HTML conversion. |
| 14. Canvas files and API | canvas-sync 677–779, 799–924, 930–1090 → `canvas/api.py`, `canvas/writer.py`, `canvas/syllabus.py`. | **Runner 1380–1390** checks syllabus mode. **Add** stub REST responses and PDF extraction, preserved My Notes/Linked Notes, stable second sync and no writes in dry-run. Load the output in a probe vault. |
| 15. Canvas command | canvas-sync 62–113, 1104–1218, 1262–1415, 1448–1556 → `canvas/archive.py`, `canvas/sync.py`, `canvas/cli.py`. Switch entrypoints 60–61 and the checkout launcher together. | **Runner 1383–1390, 1622–1647** plus PRs 4, 13–14. **Add** isolated `--init`, `--ics-file`, `--quiet`, `--dry-run`, archive and failure exit tests. Stub bar and todo processes. Verify wheel parity. |
| 16. Index | vault-ask 528–533, 571–1126, 1664–1812 → `ask/index.py` and `ask/files.py`. Keep `VaultIndex` methods callable while moving internals. | **Runner 125–179, 574–596**. **Add** a `Scene.make_vault` file manifest, transcript and Markdown line offsets, explicit focus, and single vs multiple filename matches. |
| 17. Retrieval | vault-ask 1128–1554 → `ask/retrieval.py` and quiz selection. Pass the embedding store and session in. | **Runner 163–195, 225–230**. **Add** deterministic BM25 order, per-file limits, RRF ties, disabled embeddings, cache reuse and completed-only selection without a server. |
| 18. Backend lifecycle | vault-ask 136–152, 181–525, 2438–2538 → `ask/runtime.py` and `ask/warm.py`. Inject the session factory into warmup until the backend classes move in PR 19. | **Runner 471–514, 750–766**. **Add** stub clocks, subprocess and HTTP calls for 60 s label reuse, no-probe flags, opt-in prewarm and owned-PID cleanup. Pass the CLI launch target explicitly for 2514–2526 so the watcher never executes a library file. |
| 19. Transports | vault-ask 1815–2100, 2103–2435 → `ask/backends/ollama.py` and `ask/backends/mlx.py`. Keep stream filtering (227–298) shared and connect the factory from PR 18. | **Runner 489–567** mocks MLX SSE. **Add** Ollama NDJSON, split tags, cancellation, HTTP failure, no implicit embedding server launch and reuse of an already running backend. |
| 20. Answer pipeline | vault-ask 2541–2683, 2698–2704, 2775–2794, 2886–2950, 3037–3200, 3673–3797 → `ask/web.py`, `ask/prompts.py`, `ask/turns.py`. First adapt the CLI only. | **Runner 163–212, 489–567** tests pieces. **Add** fake-session transcripts for cached, focused, web and long-file requests. Compare map order, prompts, sources, context limits and output channels. |
| 21. Ask command | vault-ask 2686–2695, 2707–2772, 3203–3412, 3415–3666, 3798–3983 → `ask/quiz.py`, `ask/repl.py`, `ask/cli.py`. Move entrypoints 56–57. Expose importable Ask functions to chat and the course status probe. | **Runner 125–231, 471–567, 824–835** plus PRs 16–20. **Add** `--search-only`, `--quiz --completed --search-only`, summary flags, `--once`, REPL EOF and exit-code checks. Verify wheel and Bash sibling handoff. |

### 4. Vault AI, then Course

| PR | Extraction and source lines | Runner and checks to add |
| --- | --- | --- |
| 22. Chat views | vault-ai 710–1013, 1361–1384 → `chat/views.py`. Pass pane bounds, rows, sources and composer state explicitly. | **Runner 283–285, 750–795, 1043–1073**. **Add** `RecordingScreen` snapshots at narrow and wide widths for composer visibility, source highlights, scrolling and mouse targets. |
| 23. Chat worker | vault-ai 640–648, 1015–1020, 1089–1359 → `chat/stream.py`, using PR 20's turn pipeline. Keep the worker on a thread and queue draining on the UI thread. | **Runner 447–463, 489–567** checks focus timeout and backend streaming separately. **Add** queued status/sources/token/done/error events, cancel during map and streaming, original session ID after switching/deleting, and `last_timeout` returning from 50 to −1. |
| 24. Chat actions | vault-ai 675–708, 1386–1777, 1812–1909 → `chat/actions.py` and `chat/composer.py` for history, commands, context changes, export and open targets. | **Runner 242–286, 447–451, 770–795, 1057–1071**. **Add** history navigation, unsent text on Esc, slash-command dispatch, turn-only export, source line and quiz argv. |
| 25. Chat controller | vault-ai 442–495, 500–650, 1059–1087, 1911–2286, 2289–2358 → `chat/controller.py` and `chat/cli.py`. Replace the eager script loader at 86–107 and switch entrypoints 52–53. | **Runner 297–464, 1043–1073**. **Add** `--new` vs resume, initial prompt once, delete/clear confirmation, pane persistence, quit cleanup and idle blocking. Run both launch paths. |
| 26. Course store | course 144–268, 274–723, 815–1143 → `course/store.py` and `course/notes.py`, using the storage and vault helpers. Keep focus refresh at 4884–4889. | **Runner 714–729, 887–936, 1179–1193, 1340–1409**. **Add** a second-connection task edit followed by focus-in, nested rename, move and idempotent migration. Test DB-only changes explicitly because 325–333 opens a new connection for each version read. |
| 27. Rows and planner | course 1149–1575, 1942–2056, 2398–2575 → `course/rows.py` and `course/planner.py`. Separate deterministic row/plan construction from the opt-in worker. | **Runner 1340–1367, 1436–1515** checks pagination, windows, timeline and heuristic output. **Add** deterministic dates, empty sections, selection after load-more, stale worker results and zero model calls in headless mode. |
| 28. Home and Hub views | course 1836–1880, 2059–2081, 2149–2359, 2577–3011 → `course/views.py` and `course/home.py`. Keep layout arithmetic and pane visibility testable without curses. | **Runner 993–1007, 1133–1139, 1260–1308, 1411–1434, 1487–1502**. **Add** recorded widths 107/108, short Home, hidden sidebar, zen, read-only and expanded summary cases. |
| 29. Telescope | course 3262–3502, 3504–3764 → `course/search.py` and `course/telescope.py`. Keep results separate from the sheet and jump callback. | **Runner 1009–1030, 1116–1159** uses `RefreshProbe` for flash and typing. **Add** fake grep, resize, scope cycles, queued keys, 120 ms debounce only while input changes and blocking timeout after exit. |
| 30. Course launches | course 3077–3260, 3944–4139, 4167–4489 → `course/imports.py` and `course/commands.py`. Separate argv builders from inline, detached and windowed execution. | **Runner 1369–1409** covers note import and permissions. **Add** stubbed argv for all four sibling tools, `todo`, SketchyBar and the intention hook. Cover failures, disabled hooks, inline restoration and refresh after return. |
| 31. Course actions | course 2083–2136, 2361–2395, 3766–3942, 4491–4610, 4715–4777 → `course/actions.py`. Retain the course-specific edit guard and one-open override. | **Runner 1179–1193, 1302–1308, 1369–1379, 1411–1434**. **Add** recorded activation of folder, section and load-more rows, edit override reset, link retries and missing-file behavior. |
| 32. Course controller | course 1584–1720, 1742–1833, 1882–1940, 3013–3075, 4612–4713, 4779–5174, 5177–5236 → `course/controller.py` and `course/cli.py`. Switch entrypoints 48–49 and retire the extensionless Python loader once unused. | **Runner 987–1035, 1085–1194, 1205–1516**. **Add** identical key and palette outcomes, focus-in vs idle reload counts, mouse and resize, `--home` vs `--course`, non-TTY exit and dry-run migration. Repeat wheel, wrapper and dotfiles checks. |

Keep each move reversible by changing the delegate back. Avoid schema migrations, data rewrites, prompt changes and key changes in move-only PRs. Update [AGENTS.md](../AGENTS.md) and the architecture guide when a symbol changes owner.

## Verification

The normal `./tests/run-tests.sh` run passed 16 checks with zero skips. An isolated HOME with no opener passed 15 and failed runner 1376. Course selects Obsidian at 4763–4769 before the tile guard in that environment. A clean wheel built and installed under Python 3.15.3. All five checkout commands and installed `lecturedl` passed `--help`. The four installed Python commands failed at entrypoints 41–42 because `spec_from_file_location` returned `None` for an extensionless script. These are pre-existing results, independent of the proposed moves.

### Runner and probe

The shell harness sets `XDG_STATE_HOME`, `VAULT_ASK_NO_WARM=1` and `STUDY_DESK_HEADLESS=1` at 21–24. Use `STUDY_DESK_NO_PROBE=1` inside fixtures that must avoid backend probes. The mocked MLX test uses a local HTTP server. Earlier blocks use their own screen doubles (320 and 639). The later blocks import [the probe](../tests/tui_probe.py) at 819, 1096 and 1217.

- `stub_curses` (15–28) records color pairs. `RecordingScreen` (31–104) records cells, key reads and timeouts. Feed keys ending in a deliberate exit and check `row`, `text`, `cp_at`, `reads` and `last_timeout`. The read limit detects runaway loops but cannot measure idle CPU.
- `Scene.make_vault` (107–161) supplies course files, nested notes, a transcript, exports and hidden summaries. Provide separate temporary DB paths. `RefreshProbe` (runner 1116–1122) snapshots each refresh to detect a missing sheet between frames.
- Several here-docs hide stderr. For a traceback, rerun the relevant Python body with the same arguments and exports. This example targets the Home block at this snapshot.

```bash
(
  export XDG_STATE_HOME="$(mktemp -d)/state"
  export VAULT_ASK_NO_WARM=1 STUDY_DESK_HEADLESS=1
  sed -n '1208,1515p' tests/run-tests.sh | python3 -B - "$PWD"
)
```

### Wheel smoke test

Run from the repo root with `uv`. This uses a temporary environment, executes outside the repo and leaves the user's tool installation alone. A nonzero result is expected until PR 0b. Use the same interpreter for both runs and inspect differences before changing flags.

```bash
python3 -B - <<'PY'
from pathlib import Path
import os, subprocess, sys, tempfile

repo = Path.cwd()
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", tmp, str(repo)], cwd=tmp, check=True)
    venv = work / "venv"
    subprocess.run(["uv", "venv", "--python", sys.executable, str(venv)], cwd=tmp, check=True)
    subprocess.run(["uv", "pip", "install", "--python", str(venv / "bin/python"),
                    str(next(work.glob("*.whl")))], cwd=tmp, check=True)
    env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(work / "state"), PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    failures = []
    for tool in ("course", "vault-ai", "vault-ask", "canvas-sync", "lecturedl"):
        runs = [subprocess.run([str(base / "bin" / tool), "--help"], cwd=tmp, env=env,
                               capture_output=True, timeout=15) for base in (repo, venv)]
        if any(r.returncode for r in runs) or runs[0].stdout != runs[1].stdout:
            failures.append(tool)
            print(tool, [(r.returncode, r.stderr.decode(errors="replace")) for r in runs])
    if failures:
        raise SystemExit("Check help output for " + ", ".join(failures))
PY
```

### Integration checks

For changes that cross the repo boundary, run the relevant dotfiles suites from this checkout. The theme suite uses fixtures. Also compare the real adapter's valid names with `THEME_NAMES`. Use a real terminal for final color, resize, idle CPU and focus checks with a scratch vault, no warmup and probes disabled. Never kill a shared tmux server.

```bash
export STUDY_DESK_REPO="$PWD"
(cd ~/dotfiles && ./tests/run-tests.sh --with-study-desk meta)
(cd ~/dotfiles && ./tests/run-tests.sh theme)
```
