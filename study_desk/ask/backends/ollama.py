"""Ollama process lifecycle, embeddings, and NDJSON transport."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from study_desk.ask.backends.context import compute_optimal_num_ctx
from study_desk.ask.backends.stream import _ThinkStreamFilter, strip_think_blocks
from study_desk.ask.display import C_RED, C_RESET, C_YELLOW
from study_desk.ask.runtime import _gui_env, DEFAULT_KEEP_ALIVE, normalize_ollama_host


class OllamaSession:
    """Zero-daemon Ollama manager: reuses live server or spawns temporary serve & exits cleanly."""

    def __init__(self, keep_alive: str = DEFAULT_KEEP_ALIVE) -> None:
        self.keep_alive = keep_alive
        self.base_url = normalize_ollama_host(os.environ.get("OLLAMA_HOST"))
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._owned_proc: Optional[subprocess.Popen] = None
        self._models_cache: Optional[List[str]] = None

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 5.0,
    ) -> Dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self._opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def is_alive(self) -> bool:
        try:
            self._request_json("GET", "/api/tags", timeout=2.0)
            return True
        except Exception:
            return False

    def __enter__(self) -> "OllamaSession":
        if self.is_alive():
            return self

        env = _gui_env(self.keep_alive)
        # Ensure child `ollama serve` binds explicit host:port matching self.base_url
        parsed = urllib.parse.urlsplit(self.base_url)
        env["OLLAMA_HOST"] = f"{parsed.hostname}:{parsed.port}"
        ollama_bin = shutil.which("ollama", path=env["PATH"])
        if not ollama_bin:
            raise RuntimeError(
                "ollama is not installed or not on PATH. Install with `brew install ollama`, "
                "or run `vault-ask --search-only` for offline search."
            )

        err_tmp = tempfile.TemporaryFile(mode="w+b")
        try:
            self._owned_proc = subprocess.Popen(
                [ollama_bin, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=err_tmp,
                env=env,
                start_new_session=True,
            )
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if self.is_alive():
                    return self
                if self._owned_proc.poll() is not None:
                    # Another `ollama serve` may have just bound the port concurrently
                    for _ in range(3):
                        time.sleep(0.3)
                        if self.is_alive():
                            self._owned_proc = None
                            return self
                    break
                time.sleep(0.25)

            err_tail = ""
            try:
                err_tmp.seek(0)
                raw_err = err_tmp.read().decode("utf-8", errors="replace")
                lines = [ln.strip() for ln in raw_err.splitlines() if ln.strip()]
                if lines:
                    err_tail = lines[-1]
            except Exception:
                pass
        finally:
            try:
                err_tmp.close()
            except Exception:
                pass

        self.close()
        detail = f" ({err_tail})" if err_tail else ""
        raise RuntimeError(
            "Timed out waiting for temporary `ollama serve` on "
            f"{self.base_url}{detail}. Run `ollama serve` or use `--search-only`."
        )

    def close(self) -> None:
        if self._owned_proc is not None:
            proc = self._owned_proc
            self._owned_proc = None
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def list_models(self, refresh: bool = False) -> List[str]:
        if self._models_cache is not None and not refresh:
            return self._models_cache
        data = self._request_json("GET", "/api/tags", timeout=3.0)
        models = data.get("models") or []
        self._models_cache = [str(m.get("name", "")) for m in models if m.get("name")]
        return self._models_cache

    def has_model(self, model: str) -> bool:
        try:
            installed = self.list_models()
        except Exception:
            return False
        candidates = {model}
        if ":" not in model:
            candidates.add(f"{model}:latest")
        return any(m in candidates for m in installed)

    def supports_embeddings(self, embed_model: str) -> bool:
        return bool(embed_model and self.has_model(embed_model))

    def embed_text(self, text: str, model: str, timeout: float = 10.0) -> Optional[List[float]]:
        payload = {
            "model": model,
            "prompt": text,
            "keep_alive": self.keep_alive,
        }
        url = self.base_url + "/api/embeddings"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            vec = obj.get("embedding")
            if isinstance(vec, list) and vec:
                return [float(x) for x in vec]
        except Exception:
            return None
        return None

    def ensure_model(self, model: str) -> bool:
        if self.has_model(model):
            return True

        print(f"{C_YELLOW}Ollama model not installed locally:{C_RESET} {model}", file=sys.stderr)
        if sys.stdin.isatty() and sys.stdout.isatty():
            try:
                ans = input(f"Pull '{model}' now via `ollama pull {model}`? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = ""
            if ans in ("y", "yes"):
                env = _gui_env(self.keep_alive)
                parsed = urllib.parse.urlsplit(self.base_url)
                env["OLLAMA_HOST"] = f"{parsed.hostname}:{parsed.port}"
                ollama_bin = shutil.which("ollama", path=env["PATH"]) or "ollama"
                rc = subprocess.run([ollama_bin, "pull", model], env=env).returncode
                if rc == 0:
                    self._models_cache = None
                    return True
                print(f"{C_RED}Error:{C_RESET} `ollama pull {model}` failed.", file=sys.stderr)
                return False

        print(f"Run: ollama pull {model}", file=sys.stderr)
        return False

    def unload_model(self, model: str) -> None:
        """Best-effort immediate VRAM/RAM unload when reusing an external ollama serve."""
        if self._owned_proc is not None or not model:
            return
        payload = {"model": model, "messages": [], "keep_alive": 0}
        url = self.base_url + "/api/chat"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=3.0) as _resp:
                pass
        except Exception:
            pass

    def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: str,
        temperature: float = 0.1,
        print_tokens: bool = True,
        num_ctx: Optional[int] = None,
        num_predict: Optional[int] = None,
        enable_thinking: Optional[bool] = None,
        on_token: Optional[Any] = None,
        stop_check: Optional[Any] = None,
    ) -> str:
        effective_ctx = (
            int(num_ctx)
            if num_ctx is not None
            else compute_optimal_num_ctx(messages, min_ctx=2048, max_ctx=32768)
        )
        options: Dict[str, Any] = {
            "temperature": temperature,
            "top_p": 0.9,
            "repeat_penalty": 1.1,
            "num_ctx": effective_ctx,
        }
        if num_predict is not None:
            options["num_predict"] = int(num_predict)
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": options,
        }
        if enable_thinking is not None:
            payload["think"] = bool(enable_thinking)
        allow_think = True if enable_thinking is None else bool(enable_thinking)
        tfilter = _ThinkStreamFilter(allow_thinking=allow_think)
        url = self.base_url + "/api/chat"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        chunks_out: List[str] = []
        try:
            with self._opener.open(req, timeout=180) as resp:
                for raw_line in resp:
                    if stop_check is not None and stop_check():
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    msg = obj.get("message") or {}
                    tok = msg.get("content", "")
                    if tok:
                        filtered = tfilter.feed(tok)
                        if filtered:
                            chunks_out.append(filtered)
                            if on_token is not None:
                                on_token(filtered)
                            elif print_tokens:
                                sys.stdout.write(filtered)
                                sys.stdout.flush()
                    if obj.get("done"):
                        break
            tail = tfilter.flush()
            if tail:
                chunks_out.append(tail)
                if on_token is not None:
                    on_token(tail)
                elif print_tokens:
                    sys.stdout.write(tail)
                    sys.stdout.flush()
        except KeyboardInterrupt:
            if print_tokens and on_token is None:
                sys.stdout.write("\n[interrupted]\n")
                sys.stdout.flush()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Ollama HTTP {exc.code}: {err_body}") from exc
        if print_tokens and on_token is None:
            sys.stdout.write("\n")
            sys.stdout.flush()
        out_txt = "".join(chunks_out).strip()
        if not allow_think:
            out_txt = strip_think_blocks(out_txt)
        return out_txt
