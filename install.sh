#!/usr/bin/env bash
# study-desk standalone installer (macOS).
#
#   ./install.sh             install missing deps + MLX venv + Whisper + ui.json
#   ./install.sh --dry-run   describe what would happen without changing anything
#   ./install.sh --skip-brew skip the Homebrew ffmpeg/whisper-cpp/uv install
#                            (the dotfiles Brewfile already owns these)
#   ./install.sh --skip-link skip symlinking the CLIs into ~/.local/bin
#                            (the dotfiles stow package provides the wrappers)
#
# Idempotent: each step checks for what it needs before acting. Exits non-zero
# when a step it attempted actually failed (Whisper download, MLX venv build,
# required brew install), so the caller can retry only the missing pieces.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0
SKIP_BREW=0
SKIP_LINK=0
failed=0

WHISPER_DIR="$HOME/.local/share/whisper"
WHISPER_MODEL="$WHISPER_DIR/ggml-large-v3-turbo.bin"
WHISPER_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin"
WHISPER_MIN_BYTES=104857600
MLX_VENV="$HOME/.local/share/study-desk/venv"
LEGACY_MLX_VENV="$HOME/.local/share/study-tui-venv"
UI_PREFS="$HOME/.local/state/study-desk/ui.json"
ARCH="$(uname -m 2>/dev/null || echo unknown)"

log()  { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
ok()   { printf '    [done] %s\n' "$*"; }
note() { printf '    [note] %s\n' "$*"; }
warn() { printf '    [warn] %s\n' "$*" >&2; }

for arg in "$@"; do
  case "$arg" in
    --dry-run|--check) DRY_RUN=1 ;;
    --skip-brew)       SKIP_BREW=1 ;;
    --skip-link)       SKIP_LINK=1 ;;
    -h|--help) echo "Usage: ./install.sh [--dry-run] [--skip-brew] [--skip-link]"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

if [[ "$OSTYPE" != "darwin"* ]]; then
  echo "study-desk install.sh targets macOS." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# 1. Homebrew CLI dependencies (unprivileged; Homebrew itself must exist)
# ---------------------------------------------------------------------------
step "Checking Homebrew CLI dependencies (ffmpeg, whisper-cpp, uv)"
if (( SKIP_BREW )); then
  note "Skipping Homebrew deps (--skip-brew): the caller's Brewfile owns ffmpeg/whisper-cpp/uv."
elif ! command -v brew >/dev/null 2>&1; then
  note "Homebrew not found — skipping ffmpeg/whisper-cpp/uv install."
  note "Install Homebrew (https://brew.sh), then re-run this script."
else
  eval "$(brew shellenv)" 2>/dev/null || true
  for formula in ffmpeg whisper-cpp uv; do
    if command -v "$formula" >/dev/null 2>&1; then
      ok "$formula already installed"
    elif (( DRY_RUN )); then
      note "[dry-run] would run: brew install $formula"
    else
      log "    Installing $formula via Homebrew..."
      if ! brew install "$formula"; then
        if [[ "$formula" == "uv" ]]; then
          warn "$formula install failed (optional; the python3 -m venv fallback will be used)"
        else
          warn "$formula install failed (required for lecturedl transcription)"
          failed=1
        fi
      fi
    fi
  done
  # whisper-cpp formula exposes `whisper-cli`; also accept the legacy name.
  if command -v whisper-cli >/dev/null 2>&1 || command -v whisper-cpp >/dev/null 2>&1; then
    ok "whisper-cli available"
  elif (( ! DRY_RUN )); then
    warn "whisper-cli not found — lecturedl transcription needs whisper-cpp."
  fi
fi

# ---------------------------------------------------------------------------
# 2. PEP-668-safe mlx-lm venv on Apple Silicon
# ---------------------------------------------------------------------------
step "Setting up isolated MLX runtime venv (Apple Silicon)"
if [[ "$ARCH" != "arm64" ]]; then
  note "Not Apple Silicon (arch=$ARCH) — skipping mlx-lm venv; Ollama fallback still works."
elif [[ -x "$MLX_VENV/bin/mlx_lm.server" ]]; then
  ok "MLX venv already present: $MLX_VENV/bin/mlx_lm.server"
elif [[ -x "$LEGACY_MLX_VENV/bin/mlx_lm.server" ]]; then
  MLX_VENV="$LEGACY_MLX_VENV"
  note "Using legacy MLX venv: $MLX_VENV (delete it after re-running this installer to migrate)"
elif (( DRY_RUN )); then
  note "[dry-run] would create $MLX_VENV and install mlx-lm (uv venv + uv pip install mlx-lm)"
else
  mkdir -p "$(dirname "$MLX_VENV")"
  if command -v uv >/dev/null 2>&1; then
    uv venv "$MLX_VENV" || true
    if [[ -d "$MLX_VENV" ]]; then
      uv pip install --python "$MLX_VENV/bin/python" --upgrade mlx-lm || true
    fi
  elif command -v python3 >/dev/null 2>&1; then
    python3 -m venv "$MLX_VENV" || true
    if [[ -x "$MLX_VENV/bin/pip" ]]; then
      "$MLX_VENV/bin/pip" install -q --upgrade mlx-lm || true
    fi
  else
    warn "No uv/python3 available to build the MLX venv."
  fi
  if [[ -x "$MLX_VENV/bin/mlx_lm.server" ]]; then
    ok "MLX venv ready: $MLX_VENV/bin/mlx_lm.server"
  else
    warn "MLX venv could not be built (vault-ai will fall back to Ollama)."
    failed=1
  fi
fi

# ---------------------------------------------------------------------------
# 3. Whisper model
# ---------------------------------------------------------------------------
step "Checking Whisper model"
model_bytes=0
if [[ -f "$WHISPER_MODEL" ]]; then
  model_bytes="$(stat -f%z "$WHISPER_MODEL" 2>/dev/null || wc -c < "$WHISPER_MODEL" 2>/dev/null || echo 0)"
  model_bytes="${model_bytes#"${model_bytes%%[![:space:]]*}"}"
  model_bytes="${model_bytes%"${model_bytes##*[![:space:]]}"}"
  [[ "$model_bytes" =~ ^[0-9]+$ ]] || model_bytes=0
fi
if (( model_bytes > WHISPER_MIN_BYTES )); then
  ok "Whisper model verified: $WHISPER_MODEL ($model_bytes bytes)"
elif (( DRY_RUN )); then
  note "[dry-run] would download $WHISPER_MODEL from $WHISPER_URL"
else
  mkdir -p "$WHISPER_DIR"
  rm -f "${WHISPER_MODEL}.tmp"
  if curl -fL --progress-bar -o "${WHISPER_MODEL}.tmp" "$WHISPER_URL"; then
    dl_bytes="$(stat -f%z "${WHISPER_MODEL}.tmp" 2>/dev/null || wc -c < "${WHISPER_MODEL}.tmp" 2>/dev/null || echo 0)"
    dl_bytes="${dl_bytes#"${dl_bytes%%[![:space:]]*}"}"
    dl_bytes="${dl_bytes%"${dl_bytes##*[![:space:]]}"}"
    [[ "$dl_bytes" =~ ^[0-9]+$ ]] || dl_bytes=0
    if (( dl_bytes > WHISPER_MIN_BYTES )); then
      mv -f "${WHISPER_MODEL}.tmp" "$WHISPER_MODEL"
      ok "Whisper model installed: $WHISPER_MODEL ($dl_bytes bytes)"
    else
      rm -f "${WHISPER_MODEL}.tmp"
      warn "Downloaded Whisper model too small ($dl_bytes bytes); removed."
      failed=1
    fi
  else
    rm -f "${WHISPER_MODEL}.tmp"
    warn "Failed to download Whisper model (check your connection)."
    failed=1
  fi
fi

# ---------------------------------------------------------------------------
# 4. Initialize ~/.local/state/study-desk/ui.json with auto-detected paths
# ---------------------------------------------------------------------------
step "Initializing $UI_PREFS"
STUDY_UI="$REPO_DIR/share/study-tui/study_ui.py"
if [[ ! -f "$STUDY_UI" ]]; then
  warn "study_ui.py not found at $STUDY_UI; skipping ui.json init."
elif (( DRY_RUN )); then
  note "[dry-run] would write $UI_PREFS (auto-detected vault_dir/todos_db/model/os hooks)"
  if [[ -f "$UI_PREFS" ]]; then
    ok "ui.json already exists: $UI_PREFS"
  fi
else
  python3 - "$STUDY_UI" <<'PY'
import importlib.machinery, importlib.util, sys, os

ui_path = sys.argv[1]
loader = importlib.machinery.SourceFileLoader("study_ui", ui_path)
spec = importlib.util.spec_from_loader("study_ui", loader)
ui = importlib.util.module_from_spec(spec)
sys.modules["study_ui"] = ui
loader.exec_module(ui)

# load_ui_prefs() also performs the one-time legacy migration from
# ~/.local/state/course-hub/ui.json and ~/.config/course-hub/ui.json.
prefs = ui.load_ui_prefs()

# Auto-detect machine-agnostic paths without disturbing an existing choice.
if not prefs.get("vault_dir") or prefs["vault_dir"] == ui.DEFAULT_VAULT_DIR:
    prefs["vault_dir"] = ui.detect_vault_dir()
if not prefs.get("todos_db") or prefs["todos_db"] == ui.DEFAULT_TODOS_DB:
    prefs["todos_db"] = ui.detect_todos_db()
if not prefs.get("ai_model"):
    models = ui.detect_ai_models()
    if models:
        prefs["ai_model"] = models[0]["value"]

# OS hooks: leave 'auto' when the tool is present, force 'off' when absent so
# the TUIs degrade gracefully (inline/editor/Obsidian fallbacks) with no noise.
hooks = ui.detect_os_hooks()
for key in ui.OS_HOOK_KEYS:
    prefs.setdefault(key, "auto")
    if not hooks.get(key, False):
        prefs[key] = "off"

ui.save_ui_prefs(prefs)
ui.sync_config_env(prefs)
print(f"    ui.json initialized: {ui.DEFAULT_UI_PREFS_PATH}")
print("    config.env synced: ~/.config/canvas-sync/config.env")
PY
fi

# ---------------------------------------------------------------------------
# 5. Make the CLI tools available on PATH (symlink into ~/.local/bin)
# ---------------------------------------------------------------------------
step "Linking study-desk CLI tools into ~/.local/bin"
if (( SKIP_LINK )); then
  note "Skipping ~/.local/bin links (--skip-link): the dotfiles stow package provides the wrappers."
else
  mkdir -p "$HOME/.local/bin"
  for tool in course vault-ai vault-ask canvas-sync lecturedl; do
    src="$REPO_DIR/bin/$tool"
    dst="$HOME/.local/bin/$tool"
    [[ -e "$src" ]] || { warn "missing $src"; continue; }
    if [[ -L "$dst" && "$(readlink "$dst")" = "$src" ]]; then
      ok "$tool already linked"
    elif [[ -e "$dst" || -L "$dst" ]]; then
      note "$tool already exists at $dst (left untouched)"
    elif (( DRY_RUN )); then
      note "[dry-run] would symlink $dst -> $src"
    else
      ln -s "$src" "$dst"
      ok "linked $tool -> $src"
    fi
  done
fi

# ---------------------------------------------------------------------------
# 6. Runtime dependency audit (every external command the tools may call)
# ---------------------------------------------------------------------------
step "Auditing runtime dependencies (required vs optional fallbacks)"
audit_missing=0
audit_optional=0
have_cmd() { command -v "$1" >/dev/null 2>&1; }
check_dep() {
  local cmd="$1" label="$2" kind="${3:-optional}" explicit="${4:-}"
  if [[ -n "$explicit" && -x "$explicit" ]]; then
    ok "$label: $explicit"
  elif have_cmd "$cmd"; then
    ok "$label: $(command -v "$cmd")"
  elif [[ "$kind" == "required" ]]; then
    warn "$label missing ($cmd) — install it before using that feature"
    audit_missing=$((audit_missing + 1))
  else
    note "$label missing ($cmd) — optional; the TUI falls back gracefully"
    audit_optional=$((audit_optional + 1))
  fi
}

if have_cmd python3 && python3 -c 'import sqlite3' >/dev/null 2>&1; then
  ok "python3 + sqlite3 module: $(command -v python3)"
else
  warn "python3/sqlite3 module missing — study-desk requires Python >= 3.9"
  audit_missing=$((audit_missing + 1))
fi
check_dep ffmpeg "ffmpeg (lecturedl media)" required
check_dep ffprobe "ffprobe (lecturedl media)" required
if have_cmd whisper-cli || have_cmd whisper-cpp; then
  ok "whisper-cli/whisper-cpp: $(command -v whisper-cli 2>/dev/null || command -v whisper-cpp)"
else
  warn "whisper-cli missing — lecturedl transcription needs whisper-cpp"
  audit_missing=$((audit_missing + 1))
fi
check_dep uv "uv (MLX venv builder; python3 -m venv fallback)" optional
check_dep curl "curl (Whisper model download)" optional
check_dep mlx_lm.server "mlx_lm.server (native MLX backend)" optional "$MLX_VENV/bin/mlx_lm.server"
check_dep ollama "ollama (fallback backend / embeddings)" optional
check_dep rg "ripgrep (Telescope grep; Python scan fallback)" optional
check_dep jq "jq (optional JSON helper)" optional
check_dep sqlite3 "sqlite3 CLI (todos.db tooling)" optional
check_dep fzf "fzf (lecturedl pickers)" optional
check_dep canvas-sync "canvas-sync" optional "$HOME/.local/bin/canvas-sync"
check_dep course "course" optional "$HOME/.local/bin/course"
check_dep vault-ai "vault-ai" optional "$HOME/.local/bin/vault-ai"
check_dep vault-ask "vault-ask" optional "$HOME/.local/bin/vault-ask"
check_dep lecturedl "lecturedl" optional "$HOME/.local/bin/lecturedl"
check_dep reminders-bridge "reminders-bridge (Reminders hook)" optional
check_dep sketchybar "sketchybar (Study Mode bar)" optional
check_dep aerospace "aerospace (window tiling)" optional
check_dep todo "todo (todos.db integration)" optional
if [[ -x "$HOME/dotfiles/scripts/open-doc.sh" || -x "$HOME/.local/bin/open-doc" ]]; then
  ok "open-doc.sh (Ghostty document opener)"
else
  note "open-doc.sh missing — document open falls back to Obsidian"
  audit_optional=$((audit_optional + 1))
fi
note "Audit: $audit_missing required gap(s), $audit_optional optional gap(s)."

step "Done."
if [[ "$ARCH" = "arm64" ]]; then
  note "MLX model auto-downloads on first ask: mlx-community/Qwen3.5-4B-4bit"
  note "Optional Ollama fallback:  ollama pull qwen2.5:7b"
fi
if [[ -f "$UI_PREFS" ]]; then
  note "Preferences: $UI_PREFS"
fi

if (( failed )); then
  echo ""
  echo "study-desk setup finished with errors (see the [warn] lines above)."
  echo "Re-run this script to retry only the missing pieces."
  exit 1
fi
exit 0
