"""Read config.env without shell expansion, using the caller's parsing policy."""

from __future__ import annotations

import os
from typing import Dict, Mapping, Optional


def load_env_config(
    config_path: str,
    *,
    allow_export: bool = True,
    strip_edge_quotes: bool = False,
    ignore_read_errors: bool = False,
) -> Dict[str, str]:
    cfg: Dict[str, str] = {}
    if not config_path or not os.path.isfile(config_path):
        return cfg
    try:
        with open(config_path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if allow_export and line.startswith("export "):
                    line = line[7:].strip()
                key, sep, value = line.partition("=")
                key, value = key.strip(), value.strip()
                if not sep or not key:
                    continue
                if strip_edge_quotes:
                    value = value.strip("\"'")
                elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                cfg[key] = value
    except OSError:
        if not ignore_read_errors:
            raise
    return cfg


def env_setting(*names: str) -> str:
    """First non-empty value from the process environment, in priority order."""
    return cfg_setting(os.environ, *names)


def cfg_setting(cfg: Optional[Mapping[str, str]], *names: str) -> str:
    """First non-empty value from a config.env dict, in priority order."""
    for name in names:
        value = (cfg or {}).get(name)
        if value:
            return value
    return ""


def env_flag(*names: str) -> bool:
    """True when any named environment variable is exactly '1'."""
    return any(os.environ.get(name) == "1" for name in names)
