# Study Desk

This checkout owns five commands and the shared curses kit. The launchers in `~/dotfiles` exec `$STUDY_DESK_REPO/bin/<tool>` (default `~/Developer/study-desk`) with the original arguments. Start with the symbol below and use `rg -n` to find its callers.

## Find the entry point

| Task | Start here | Relevant symbols or sections |
| --- | --- | --- |
| Install, checkout vs wheel | [pyproject.toml](pyproject.toml), [study_desk/entrypoints.py](study_desk/entrypoints.py), [install.sh](install.sh) | `[project.scripts]`, `_tool_path`, `_load`, wheel `_vendor/{bin,share}`, prefs init, `--skip-link` |
| Course files, tasks, links, renames | [bin/course](bin/course) | `CourseStore.reload`, `ensure_task_row`, `link_note_and_assignment`, `migrate_note_titles` |
| Home, Hub, Due Soon, planner | [bin/course](bin/course) | `build_middle_rows`, `build_due_soon_rows`, `CourseTUI.draw_home`, `_layout`, `_ensure_study_plan`, `draw` |
| Search, import, open, key dispatch | [bin/course](bin/course) | `_open_telescope`, `_run_upload_import`, `_open_path`, `ACTION_GROUPS`, `_dispatch_palette_action`, `run` |
| Chat persistence, composer, streaming | [bin/vault-ai](bin/vault-ai) | `ChatStore`, `VaultAITUI._draw_composer`, `_handle_submitted_text`, `_start_inference`, `_drain_stream_queue`, `WHICH_KEY_GROUPS`, `run` |
| Retrieval, prompts, backends, quizzes | [bin/vault-ask](bin/vault-ask) | `VaultIndex`, `EmbeddingCache`, `build_rag_messages`, `run_map_reduce`, `create_session`, `read_cached_summary`, `run_quiz_session`, `main` |
| Canvas feed, API, syllabus, archive, tasks | [bin/canvas-sync](bin/canvas-sync) | `parse_ics_events`, `sync_canvas_api_enrichment`, `write_vault_files`, `import_syllabus`, `archive_course`, `upsert_todos` |
| Lecture media and transcripts | [bin/lecturedl](bin/lecturedl) (Bash) | `print_help`, argument parsing, `run_encode_step`, `run_whisper_step`, `write_formatted_txt`, auto-summary |
| Shared styling, widgets, settings, openers | [study_ui.py](share/study-tui/study_ui.py) | `pair_spec`, `markdown_rows`, `read_key`, `VimNav`, `draw_sheet`, `settings_loop`, `load_ui_prefs`, `open_document`, `open_command` |

Read [TUI architecture](docs/TUI_ARCHITECTURE.md) before UI changes. See the [package map and PR plan](docs/REFACTORING_ROADMAP.md) for source ranges, test locations and known gaps. The [short](docs/AI_HANDOFF_SUMMARY.md) and [long](docs/STUDY_DESK_AI_HANDOFF.md) handoffs give historical context. Check counts, paths and bindings against current code and tests.

## Working rules

- Keep Python 3.9+ and stdlib curses. Keep MLX optional. Block on input at idle (`timeout(-1)`), refresh course data on focus or actions, and use timeouts only for active work such as Telescope debounce or streaming. Keep inference off the UI thread, prewarming opt-in and curses calls on the UI thread.
- Use the shared role/surface pairs and full-width bottom sheets ending at `h-3`. Draw the backdrop once and on resize. Preserve Esc pushback and printable text in prompts. Keep hints, Which-Key, dispatch, docs and tests in sync.
- Preserve executable names, flags, output, exit codes and both launch layouts. Resolve tools relative to the checkout or wheel, independent of the working directory. Include `~/.local/bin` and `/opt/homebrew/bin` for GUI children. Keep Bash compatible with macOS.
- Preserve `~/.local/share/todo-tui/todos.db` compatibility with dotfiles `todo`. Keep Canvas UIDs, task tags, completion and Reminder IDs intact across syncs. Keep `~/.local/share/vault-ai/chats.db` separate. Preserve WAL, transaction boundaries and per-message sources.
- Merge preferences into `~/.local/state/study-desk/ui.json` respecting `XDG_STATE_HOME` and legacy `course-hub` migration. `dot-theme` detects the shared kit by path and writes the `theme` key. Preserve other settings and unrelated keys in `~/.config/canvas-sync/config.env` (0600). Never print or commit tokens.
- Keep the `~/vault/Classes/<Course>/` layout. Preserve user notes, wikilinks and read-only guards. Write course summaries under `AI/summaries/<stem>-summary.md`, check SHA-256 and retain legacy reads. Use temporary fixtures for sync, archive and migration tests.
- Route tiled/floating windows through `ui.open_document` or `ui.open_command` and the optional `~/dotfiles/scripts/open-doc.sh` bridge. Keep launches non-blocking, retain inline/Obsidian fallbacks and never call `aerospace focus --window-id`.

## Verify

1. Run `./tests/run-tests.sh` from this checkout. It has no tag filter. Check failures **and skips**. It sets temporary XDG state, headless mode and no warmup. It also audits dotfiles when present (`DOTFILES_DIR` overrides the path).
2. Add regressions to the relevant block in [the runner](tests/run-tests.sh). It imports [tui_probe.py](tests/tui_probe.py) for `stub_curses`, `RecordingScreen` and `Scene.make_vault`. Running the probe alone executes no tests. For hidden tracebacks use the [diagnostic recipe](docs/REFACTORING_ROADMAP.md#verification).
3. For packaging changes, exercise all five `--help` paths from outside the checkout against both direct scripts and an isolated wheel. The runner checks declarations only. For cross-repo changes also run `(cd ~/dotfiles && ./tests/run-tests.sh --with-study-desk meta)` with `STUDY_DESK_REPO` pointing here. Use the dotfiles `theme` suite for palette changes.
