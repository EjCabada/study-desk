# Study Desk

This checkout owns five commands and the shared curses kit. The launchers in `~/dotfiles` exec `$STUDY_DESK_REPO/bin/<tool>` (default `~/Developer/study-desk`) with the original arguments. Start with the symbol below and use `rg -n` to find its callers.

## Find the entry point

| Task | Start here | Relevant symbols or sections |
| --- | --- | --- |
| Install, checkout vs wheel | [pyproject.toml](pyproject.toml), [study_desk/entrypoints.py](study_desk/entrypoints.py), [install.sh](install.sh) | `[project.scripts]`, `_tool_path` for Bash, package CLI modules for Python, wheel `_vendor/{bin,share}`, prefs init, `--skip-link` |
| Course files, tasks, links, renames | [store.py](study_desk/course/store.py), [notes.py](study_desk/course/notes.py) | `CourseStore.reload`, `ensure_task_row`, `link_note_and_assignment`, `migrate_note_titles` |
| Home, Hub, Due Soon, planner | [rows.py](study_desk/course/rows.py), [planner.py](study_desk/course/planner.py), [home.py](study_desk/course/home.py), [views.py](study_desk/course/views.py) | `build_middle_rows`, `build_due_soon_rows`, `StudyPlanner`, `draw_home`, `pane_layout`, `draw` |
| Search and sibling launches | [search.py](study_desk/course/search.py), [telescope.py](study_desk/course/telescope.py), [imports.py](study_desk/course/imports.py), [commands.py](study_desk/course/commands.py) | `grep_files`, `open_telescope`, `_run_upload_import`, `_run_cmd_inline` |
| Course actions, event loop and CLI | [actions.py](study_desk/course/actions.py), [controller.py](study_desk/course/controller.py), [cli.py](study_desk/course/cli.py) | `_open_path`, `ACTION_GROUPS`, `_dispatch_palette_action`, `CourseTUI.run`, `main` |
| Chat CLI, loop and rendering | [cli.py](study_desk/chat/cli.py), [controller.py](study_desk/chat/controller.py), [views.py](study_desk/chat/views.py) | `main`, `VaultAITUI.run`, `pane_bounds`, `draw_composer`, `mouse_target` |
| Chat commands, prompt history and streaming | [actions.py](study_desk/chat/actions.py), [composer.py](study_desk/chat/composer.py), [stream.py](study_desk/chat/stream.py) | `WHICH_KEY_GROUPS`, `_handle_submitted_text`, `_edit_composer`, `_start_inference`, `_drain_stream_queue` |
| Retrieval, prompts, backends, quizzes | [ask](study_desk/ask), [ask/cli.py](study_desk/ask/cli.py) | `VaultIndex`, `EmbeddingCache`, `build_rag_messages`, `run_map_reduce`, `create_session`, `read_cached_summary`, `run_quiz_session`, `main` |
| Canvas feed, API, syllabus, archive, tasks | [canvas](study_desk/canvas), [launcher](bin/canvas-sync) | `parse_ics_events`, `sync_canvas_api_enrichment`, `write_vault_files`, `import_syllabus`, `archive_course`, `run_sync`, `upsert_todos` |
| Lecture media and transcripts | [bin/lecturedl](bin/lecturedl) (Bash) | `print_help`, argument parsing, `run_encode_step`, `run_whisper_step`, `write_formatted_txt`, auto-summary |
| Paths, environment and preferences | [config](study_desk/config), [tool lookup](study_desk/integrations/tools.py) | `load_env_config`, `ui_pref_paths`, `load_ui_prefs`, `save_ui_prefs`, `sync_config_env`, `load_study_ui`, `gui_env` |
| SQLite repositories | [storage](study_desk/storage) | `todos.load_task_maps`, `todos.sync_task`, `load_course_progress`, `ChatStore`, `EmbeddingCache` |
| Vault text, layout and summaries | [vault](study_desk/vault) | `parse_frontmatter`, `append_under_section`, `atomic_write`, `index_course_files`, `read_cached_summary`, `write_cached_summary` |
| Shared styling, terminal, Markdown, widgets and Settings | [ui](study_desk/ui), [study_ui.py facade](share/study-tui/study_ui.py) | `pair_spec`, `markdown_rows`, `read_key`, `VimNav`, `draw_sheet`, `settings_loop`, `load_ui_prefs` |
| Document launches and desktop notifications | [documents.py](study_desk/integrations/documents.py), [desktop.py](study_desk/integrations/desktop.py) | `open_document`, `open_command`, `editor_argv`, `notify_bar_and_reminders`, `trigger_todo_updated` |

Read [TUI architecture](docs/TUI_ARCHITECTURE.md) before UI changes. See the [package map and PR plan](docs/REFACTORING_ROADMAP.md) for source ranges, test locations and known gaps. The [handoff](docs/STUDY_DESK_AI_HANDOFF.md) gives historical context. Check counts, paths and bindings against current code and tests.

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
