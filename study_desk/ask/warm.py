"""Detached prewarm watcher and idle shutdown."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

from study_desk.ask.backends.mlx import MLXSession
from study_desk.ask.backends.ollama import OllamaSession
from study_desk.ask.runtime import (
    _gui_env,
    backend_status,
    clear_warm_state,
    DEFAULT_IDLE_TIMEOUT,
    read_warm_state,
    touch_warm_state,
)


def run_warm_daemon(rt: Dict[str, Any], idle_timeout: int = DEFAULT_IDLE_TIMEOUT) -> int:
    """Internal background watcher that keeps backend warm and reaps after idle_timeout seconds."""
    idle_sec = max(15, int(idle_timeout))
    if rt.get("backend") != "mlx":
        # Prime Ollama briefly with matching keep_alive and exit cleanly.
        try:
            with OllamaSession(keep_alive=f"{max(1, idle_sec // 60)}m") as sess:
                if sess.has_model(rt["model"]):
                    payload = {"model": rt["model"], "messages": [], "keep_alive": f"{max(1, idle_sec // 60)}m"}
                    sess._request_json("POST", "/api/chat", payload=payload, timeout=10.0)
        except Exception:
            return 1
        return 0

    try:
        with MLXSession(
            model=rt["model"],
            port=int(rt["mlx_port"]),
            cache_bytes=int(rt["mlx_cache_bytes"]),
            keep_alive=rt["keep_alive"],
            server_bin=rt.get("mlx_server_bin"),
        ) as sess:
            proc_pid = sess._owned_proc.pid if sess._owned_proc is not None else None
            touch_warm_state(
                backend="mlx",
                model=rt["model"],
                port=int(rt["mlx_port"]),
                pid=proc_pid,
                downloading=False,
            )
            if proc_pid is None:
                return 0
            while True:
                time.sleep(10)
                if sess._owned_proc is None or sess._owned_proc.poll() is not None:
                    break
                st = read_warm_state()
                last_used = float(st.get("last_used") or 0.0)
                if last_used and (time.time() - last_used > idle_sec):
                    break
    except Exception:
        clear_warm_state()
        return 1
    clear_warm_state()
    return 0


def trigger_warm_background(
    rt: Dict[str, Any],
    config_path: str,
    idle_timeout: int = DEFAULT_IDLE_TIMEOUT,
    *,
    launch_target: Path,
) -> int:
    """Spawn detached warm watcher if backend isn't already warm; returns immediately."""
    st = backend_status(backend=rt["backend"], model=rt["model"])
    if st.get("warm"):
        touch_warm_state(backend=rt["backend"], model=rt["model"], port=int(rt["mlx_port"]), downloading=False)
        return 0
    cmd = [
        sys.executable,
        str(launch_target),
        "--warm-daemon",
        "--idle-timeout",
        str(max(15, int(idle_timeout))),
        "--config",
        config_path,
        "--backend",
        rt["backend"],
        "--model",
        rt["model"],
    ]
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_gui_env(rt["keep_alive"]),
            start_new_session=True,
        )
    except OSError:
        return 1
    return 0
