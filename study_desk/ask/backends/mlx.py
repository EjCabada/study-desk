"""MLX process lifecycle and SSE transport."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from study_desk.ask.backends.stream import _ThinkStreamFilter, strip_think_blocks
from study_desk.ask.runtime import (
    _gui_env,
    _probe_http_json,
    _stop_pid,
    clear_warm_state,
    DEFAULT_KEEP_ALIVE,
    DEFAULT_MLX_CACHE_BYTES,
    DEFAULT_MLX_MODEL,
    DEFAULT_MLX_PORT,
    is_hf_model_cached,
    MLX_LOG_PATH,
    normalize_ollama_host,
    read_warm_state,
    resolve_mlx_server_bin,
    touch_warm_state,
)


class MLXSession:
    """On-demand native Apple Silicon MLX backend via mlx_lm.server (OpenAI SSE API)."""

    backend_name = "mlx"

    def __init__(
        self,
        model: str = DEFAULT_MLX_MODEL,
        port: int = DEFAULT_MLX_PORT,
        cache_bytes: int = DEFAULT_MLX_CACHE_BYTES,
        keep_alive: str = DEFAULT_KEEP_ALIVE,
        server_bin: Optional[str] = None,
    ) -> None:
        self.model = model or DEFAULT_MLX_MODEL
        self.port = int(port or DEFAULT_MLX_PORT)
        self.cache_bytes = int(cache_bytes if cache_bytes is not None else DEFAULT_MLX_CACHE_BYTES)
        self.keep_alive = keep_alive
        self.server_bin = server_bin or resolve_mlx_server_bin()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._owned_proc: Optional[subprocess.Popen] = None
        self._ollama_tags_cache: Optional[List[str]] = None

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 3.0,
    ) -> Dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self._opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw) if raw.strip() else {}
        return obj if isinstance(obj, dict) else {}

    def _served_models(self, timeout: float = 0.5) -> Optional[List[str]]:
        try:
            obj = self._request_json("GET", "/v1/models", timeout=timeout)
        except Exception:
            return None
        items = obj.get("data")
        if isinstance(items, list):
            return [str(m.get("id") or m.get("root") or "") for m in items if isinstance(m, dict)]
        return []

    def is_alive(self) -> bool:
        return self._served_models(timeout=0.4) is not None

    def __enter__(self) -> "MLXSession":
        served = self._served_models(timeout=0.4)
        if served is not None:
            if not served or self.model in served:
                touch_warm_state(backend="mlx", model=self.model, port=self.port, downloading=False)
                return self
            # A warm server is running a different model; replace if we own/tracked it.
            st = read_warm_state()
            if st.get("backend") == "mlx" and st.get("port") == self.port and st.get("pid"):
                _stop_pid(st.get("pid"))
                clear_warm_state()
            else:
                # Re-use already running custom server endpoint if user started one manually
                return self

        if not self.server_bin:
            raise RuntimeError(
                "mlx_lm.server not found. Run `./install.sh --only study-tools` or set VAULT_ASK_BACKEND=ollama."
            )

        cached = is_hf_model_cached(self.model)
        touch_warm_state(
            backend="mlx",
            model=self.model,
            port=self.port,
            downloading=not cached,
        )
        cmd = [
            self.server_bin,
            "--model",
            self.model,
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--prompt-cache-bytes",
            str(self.cache_bytes),
        ]
        log_fh = None
        try:
            log_fh = open(MLX_LOG_PATH, "a+b")
        except OSError:
            log_fh = None

        try:
            self._owned_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log_fh if log_fh is not None else subprocess.DEVNULL,
                env=_gui_env(self.keep_alive),
                start_new_session=True,
            )
        finally:
            if log_fh is not None:
                try:
                    log_fh.close()
                except Exception:
                    pass

        default_timeout = 30.0 if cached else 300.0
        try:
            startup_timeout = float(os.environ.get("VAULT_ASK_MLX_STARTUP_TIMEOUT", str(default_timeout)))
        except ValueError:
            startup_timeout = default_timeout

        deadline = time.monotonic() + max(5.0, startup_timeout)
        while time.monotonic() < deadline:
            if self.is_alive():
                touch_warm_state(
                    backend="mlx",
                    model=self.model,
                    port=self.port,
                    pid=self._owned_proc.pid if self._owned_proc else None,
                    downloading=False,
                )
                return self
            if self._owned_proc.poll() is not None:
                for _ in range(4):
                    time.sleep(0.2)
                    if self.is_alive():
                        self._owned_proc = None
                        touch_warm_state(backend="mlx", model=self.model, port=self.port, downloading=False)
                        return self
                break
            time.sleep(0.25)

        err_tail = ""
        try:
            if os.path.isfile(MLX_LOG_PATH):
                with open(MLX_LOG_PATH, "r", encoding="utf-8", errors="replace") as lf:
                    lines = [ln.strip() for ln in lf.read().splitlines() if ln.strip()]
                    if lines:
                        err_tail = lines[-1]
        except OSError:
            pass
        self.close()
        clear_warm_state()
        detail = f" ({err_tail})" if err_tail else ""
        raise RuntimeError(
            f"Timed out waiting for temporary `mlx_lm.server` on {self.base_url}{detail}."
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
            st = read_warm_state()
            if st.get("pid") == proc.pid:
                clear_warm_state()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def has_model(self, model: str) -> bool:
        return bool(model)

    def ensure_model(self, model: str) -> bool:
        return bool(model or self.model)

    def _probe_ollama_tags(self) -> List[str]:
        if self._ollama_tags_cache is not None:
            return self._ollama_tags_cache
        ollama_url = normalize_ollama_host(os.environ.get("OLLAMA_HOST")) + "/api/tags"
        obj = _probe_http_json(ollama_url, timeout=0.15)
        if obj is None:
            self._ollama_tags_cache = []
            return []
        models = obj.get("models") or []
        self._ollama_tags_cache = [str(m.get("name", "")) for m in models if m.get("name")]
        return self._ollama_tags_cache

    def supports_embeddings(self, embed_model: str) -> bool:
        """Use Ollama embeddings ONLY if Ollama is already running (never spawn serve)."""
        if not embed_model:
            return False
        installed = self._probe_ollama_tags()
        if not installed:
            return False
        cands = {embed_model}
        if ":" not in embed_model:
            cands.add(f"{embed_model}:latest")
        return any(m in cands for m in installed)

    def embed_text(self, text: str, model: str, timeout: float = 5.0) -> Optional[List[float]]:
        if not self.supports_embeddings(model):
            return None
        url = normalize_ollama_host(os.environ.get("OLLAMA_HOST")) + "/api/embeddings"
        payload = {"model": model, "prompt": text, "keep_alive": self.keep_alive}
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

    def unload_model(self, model: str) -> None:
        touch_warm_state(backend="mlx", model=model or self.model, port=self.port, downloading=False)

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
        use_model = model or self.model
        allow_think = False if enable_thinking is None else bool(enable_thinking)
        payload: Dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": int(num_predict) if num_predict is not None else 2048,
            "chat_template_kwargs": {"enable_thinking": allow_think},
        }
        url = self.base_url + "/v1/chat/completions"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        tfilter = _ThinkStreamFilter(allow_thinking=allow_think)
        chunks_out: List[str] = []
        try:
            with self._opener.open(req, timeout=180) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "application/json" in ctype and "event-stream" not in ctype:
                    obj = json.loads(resp.read().decode("utf-8", errors="replace"))
                    choices = obj.get("choices") or []
                    if choices:
                        msg_txt = ((choices[0].get("message") or {}).get("content")) or ""
                        filtered = tfilter.feed(msg_txt) + tfilter.flush()
                        if filtered:
                            chunks_out.append(filtered)
                            if on_token is not None:
                                on_token(filtered)
                            elif print_tokens:
                                sys.stdout.write(filtered)
                                sys.stdout.flush()
                else:
                    for raw_line in resp:
                        if stop_check is not None and stop_check():
                            break
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if not line:
                            continue
                        if line == "[DONE]":
                            break
                        try:
                            obj = json.loads(line)
                        except ValueError:
                            continue
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        c0 = choices[0] or {}
                        delta = c0.get("delta") or {}
                        tok = delta.get("content")
                        if tok is None:
                            tok = (c0.get("message") or {}).get("content") or c0.get("text") or ""
                        if tok:
                            filtered = tfilter.feed(str(tok))
                            if filtered:
                                chunks_out.append(filtered)
                                if on_token is not None:
                                    on_token(filtered)
                                elif print_tokens:
                                    sys.stdout.write(filtered)
                                    sys.stdout.flush()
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
            raise RuntimeError(f"MLX HTTP {exc.code}: {err_body}") from exc
        if print_tokens and on_token is None:
            sys.stdout.write("\n")
            sys.stdout.flush()
        touch_warm_state(backend="mlx", model=use_model, port=self.port, downloading=False)
        out_txt = "".join(chunks_out).strip()
        if not allow_think:
            out_txt = strip_think_blocks(out_txt)
        return out_txt
