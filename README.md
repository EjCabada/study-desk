# study-desk

Local-first **study** toolchain for macOS: a Canvas → Obsidian sync, a lecture
downloader/transcriber, and a zero-daemon RAG + active-recall quiz CLI with a
pair of terminal UIs (`course` navigator, `vault-ai` chat workspace).

## Install

```bash
# Option A — install the CLI tools into an isolated tool environment
uv tool install .        # or: pipx install .

# Option B — run straight from this checkout
./install.sh             # brew deps + MLX venv + Whisper model + ui.json init
```

`./install.sh` supports `--dry-run` and is idempotent.

## Tools

| Command       | What it does                                                        |
| :------------ | :------------------------------------------------------------------ |
| `course`      | Study Desk TUI — browse `~/vault/Classes/` + todos.db, preview Markdown |
| `vault-ai`    | Persistent three-pane RAG chat workspace (`~/.local/share/vault-ai/chats.db`) |
| `vault-ask`   | RAG / quiz CLI + importable engine (BM25+RRF, MLX or Ollama backend) |
| `canvas-sync` | Canvas `.ics`/API → Markdown + `todos.db` sync                       |
| `lecturedl`   | ffmpeg + whisper.cpp lecture download/transcribe pipeline (bash)     |

## State & config

- Preferences: `~/.local/state/study-desk/ui.json` (legacy
  `~/.local/state/course-hub/ui.json` and `~/.config/course-hub/ui.json` are
  migrated automatically on first run).
- Canvas/AI settings: `~/.config/canvas-sync/config.env` (chmod 600).
- Whisper model: `~/.local/share/whisper/ggml-large-v3-turbo.bin`.
- MLX venv (Apple Silicon): `~/.local/share/study-desk/venv/`.

## Tests

```bash
./tests/run-tests.sh
```
