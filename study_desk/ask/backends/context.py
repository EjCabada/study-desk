"""Context budget calculation shared by inference and prompts."""

from __future__ import annotations

from typing import Dict, Sequence


def compute_optimal_num_ctx(
    messages: Sequence[Dict[str, str]],
    min_ctx: int = 2048,
    max_ctx: int = 32768,
) -> int:
    """Estimate token usage and snap num_ctx to the smallest bucket to save RAM/KV cache."""
    words = sum(len((m.get("content") or "").split()) for m in messages)
    est = int(words * 1.45) + 1024
    for bucket in (2048, 4096, 8192, 16384, 32768):
        if bucket >= max(min_ctx, est):
            return min(bucket, max_ctx)
    return max_ctx
