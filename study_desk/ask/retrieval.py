"""BM25 ranking, embedding fusion, and quiz source selection."""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from typing import Callable, Dict, List, Optional, Sequence, Tuple, TYPE_CHECKING

from study_desk.ask.files import Chunk, tokenize
from study_desk.storage.embeddings import EmbeddingCache

if TYPE_CHECKING:
    from study_desk.ask.backends.ollama import OllamaSession
    from study_desk.ask.index import VaultIndex


SYLLABUS_QUERY_TERMS = frozenset({
    "syllabus", "grade", "grades", "grading", "policy", "policies", "exam",
    "exams", "midterm", "final", "schedule", "office", "professor", "instructor",
    "late", "attendance", "participation", "points", "weight", "weights",
})


def retrieve(
    index: VaultIndex,
    query: str,
    top_k: int = 6,
    max_chars: int = 6500,
    chunks_override: Optional[Sequence[Chunk]] = None,
) -> List[Tuple[float, Chunk]]:
    pool = list(chunks_override) if chunks_override is not None else index.chunks
    if not pool:
        return []

    q_tokens = tokenize(query, drop_stopwords=True)
    if not q_tokens:
        q_tokens = tokenize(query, drop_stopwords=False)
    if not q_tokens:
        return []

    unique_q = list(dict.fromkeys(q_tokens))
    q_norm = re.sub(r"\s+", " ", (query or "").strip().lower())
    is_syllabus_q = any(t in SYLLABUS_QUERY_TERMS for t in unique_q)

    if chunks_override is not None:
        local_df: Counter = Counter()
        for c in pool:
            for tok in set(c.tokens):
                local_df[tok] += 1
        df_map = local_df
        avg_dl = (sum(len(c.tokens) for c in pool) / len(pool)) or 1.0
    else:
        df_map = index.df
        avg_dl = index.avg_len or 1.0

    n_docs = len(pool)
    k1 = 1.5
    b = 0.75

    idf_map: Dict[str, float] = {}
    for t in unique_q:
        df_t = df_map.get(t, 0)
        idf_map[t] = math.log(1.0 + (n_docs - df_t + 0.5) / (df_t + 0.5))

    scored: List[Tuple[float, Chunk]] = []
    for ch in pool:
        dl = len(ch.tokens)
        bm25 = 0.0
        meta_boost = 0.0
        for t in unique_q:
            idf = idf_map[t]
            tf = ch.tf.get(t, 0)
            if tf > 0:
                denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
                bm25 += idf * (tf * (k1 + 1.0)) / denom
            if t in ch.meta_tokens:
                meta_boost += 2.5 * idf

        total = bm25 + meta_boost
        if total <= 0.0:
            continue

        if len(unique_q) >= 2 and q_norm:
            if q_norm in ch.text.lower() or q_norm in ch.heading.lower():
                total += 3.0

        if ch.category == "index":
            total *= 0.35
        elif ch.category == "syllabus" and is_syllabus_q:
            total *= 1.25

        scored.append((total, ch))

    scored.sort(key=lambda x: (-x[0], -x[1].mtime, x[1].start_line))
    return _pack_chunks(scored, top_k, max_chars, overhead=32)


def retrieve_hybrid(
    index: VaultIndex,
    query: str,
    session: Optional["OllamaSession"],
    embed_model: str,
    cache_path: str,
    top_k: int = 6,
    max_chars: int = 6500,
    chunks_override: Optional[Sequence[Chunk]] = None,
    *,
    cache_factory: Callable[[str], EmbeddingCache],
) -> List[Tuple[float, Chunk]]:
    """Combine BM25 ranking and local embedding similarity via Reciprocal Rank Fusion (RRF)."""
    pool = list(chunks_override) if chunks_override is not None else index.chunks
    if not pool:
        return []

    bm25_candidates = index.retrieve(
        query,
        top_k=max(top_k * 3, 18),
        max_chars=max(max_chars * 4, 24000),
        chunks_override=chunks_override,
    )
    if session is None or not embed_model or not session.supports_embeddings(embed_model):
        return index._pack_chunks(bm25_candidates, top_k=top_k, max_chars=max_chars)

    q_vec = session.embed_text(query, model=embed_model)
    if not q_vec:
        return index._pack_chunks(bm25_candidates, top_k=top_k, max_chars=max_chars)

    cache = cache_factory(cache_path)
    try:
        vec_scored: List[Tuple[float, Chunk]] = []
        by_file: Dict[str, List[Chunk]] = {}
        for ch in pool:
            by_file.setdefault(ch.file_path, []).append(ch)

        if len(by_file) > 20 and bm25_candidates:
            cand_files = set()
            for _, ch in bm25_candidates:
                cand_files.add(ch.file_path)
                if len(cand_files) >= 15:
                    break
            target_files = {fp: by_file[fp] for fp in by_file if fp in cand_files}
        else:
            target_files = by_file

        for fpath, fchunks in target_files.items():
            fhash = cache.file_sha256(fpath)
            cached_vecs = cache.get_file_embeddings(fpath, embed_model, fhash, len(fchunks))
            if cached_vecs is None:
                new_vecs: List[List[float]] = []
                failed = False
                for ch in fchunks:
                    v = session.embed_text(ch.text, model=embed_model)
                    if v is None:
                        failed = True
                        break
                    new_vecs.append(v)
                if failed or len(new_vecs) != len(fchunks):
                    continue
                cache.store_file_embeddings(
                    fpath, embed_model, fhash, [c.text for c in fchunks], new_vecs
                )
                cached_vecs = new_vecs

            for ch, cvec in zip(fchunks, cached_vecs):
                sim = cosine_similarity(q_vec, cvec)
                if sim > 0.0:
                    vec_scored.append((sim, ch))
    finally:
        cache.close()

    if not vec_scored:
        return index._pack_chunks(bm25_candidates, top_k=top_k, max_chars=max_chars)

    vec_scored.sort(key=lambda x: (-x[0], -x[1].mtime, x[1].start_line))
    fused = rrf_fuse(
        [ch for _, ch in bm25_candidates],
        [ch for _, ch in vec_scored[: max(top_k * 3, 18)]],
        k=60,
    )
    return index._pack_chunks(fused, top_k=top_k, max_chars=max_chars)


def _pack_chunks(
    scored: Sequence[Tuple[float, Chunk]],
    top_k: int,
    max_chars: int,
    *,
    overhead: int = 64,
) -> List[Tuple[float, Chunk]]:
    if not scored:
        return []
    unique_files = len({ch.file_path for _, ch in scored})
    per_file_cap = 3 if unique_files > 1 else top_k
    selected: List[Tuple[float, Chunk]] = []
    file_counts: Counter = Counter()
    used_ids = set()
    used_chars = 0

    def try_add(score: float, ch: Chunk, enforce_cap: bool) -> bool:
        nonlocal used_chars
        if ch.chunk_id in used_ids:
            return False
        if enforce_cap and file_counts[ch.file_path] >= per_file_cap:
            return False
        est = len(ch.text) + len(ch.citation) + overhead
        if selected and used_chars + est > max_chars:
            return False
        selected.append((score, ch))
        used_ids.add(ch.chunk_id)
        file_counts[ch.file_path] += 1
        used_chars += est
        return True

    for sc, ch in scored:
        if len(selected) >= top_k:
            break
        try_add(sc, ch, enforce_cap=True)
    if len(selected) < top_k:
        for sc, ch in scored:
            if len(selected) >= top_k:
                break
            try_add(sc, ch, enforce_cap=False)
    return selected


def select_quiz_chunks(
    index: VaultIndex,
    num_questions: int,
    topic: str = "",
    completed_slugs: Optional[Sequence[str]] = None,
) -> List[Chunk]:
    if not index.chunks:
        return []

    if completed_slugs is not None:
        slug_set = {s.lower() for s in completed_slugs if s}
        covered_chunks = [
            ch for ch in index.chunks
            if (
                ch.category in ("note", "transcript", "concept")
                or (
                    ch.category == "assignment"
                    and os.path.splitext(os.path.basename(ch.file_path))[0].lower() in slug_set
                )
            )
            and len(ch.tokens) >= 5
        ]
        if not covered_chunks:
            return []
        if topic.strip():
            hits = index.retrieve(
                topic.strip(),
                top_k=max(num_questions * 2, 8),
                max_chars=24000,
                chunks_override=covered_chunks,
            )
            if hits:
                return [ch for _, ch in hits][:num_questions]
        by_file: Dict[str, List[Chunk]] = {}
        file_mtime: Dict[str, float] = {}
        for ch in covered_chunks:
            by_file.setdefault(ch.file_path, []).append(ch)
            file_mtime[ch.file_path] = max(file_mtime.get(ch.file_path, 0.0), ch.mtime)
        ordered_files = sorted(by_file.keys(), key=lambda fp: (-file_mtime[fp], fp))
        picked: List[Chunk] = []
        round_idx = 0
        while len(picked) < num_questions:
            progressed = False
            for fp in ordered_files:
                lst = by_file[fp]
                if round_idx < len(lst):
                    picked.append(lst[round_idx])
                    progressed = True
                    if len(picked) >= num_questions:
                        break
            if not progressed:
                break
            round_idx += 1
        return picked

    if topic.strip():
        hits = index.retrieve(topic.strip(), top_k=max(num_questions * 2, 8), max_chars=24000)
        if hits:
            # Prioritize notes/transcripts among topic hits while keeping diversity
            preferred = [
                ch for _, ch in hits
                if ch.category in ("note", "transcript", "concept")
            ]
            others = [
                ch for _, ch in hits
                if ch.category not in ("note", "transcript", "concept")
            ]
            ordered = preferred + others
            return ordered[:num_questions]

    # Prioritize recent Notes/ and Transcripts/ sorted by mtime desc
    study_chunks = [
        ch for ch in index.chunks
        if ch.category in ("note", "transcript") and len(ch.tokens) >= 5
    ]
    if not study_chunks:
        study_chunks = [
            ch for ch in index.chunks
            if ch.category in ("note", "transcript", "concept", "syllabus", "assignment", "doc")
            and len(ch.tokens) >= 5
        ]
    if not study_chunks:
        study_chunks = [ch for ch in index.chunks if ch.category != "index"] or list(index.chunks)

    # Group by file sorted by newest mtime first, then round-robin across files
    by_file: Dict[str, List[Chunk]] = {}
    file_mtime: Dict[str, float] = {}
    for ch in study_chunks:
        by_file.setdefault(ch.file_path, []).append(ch)
        file_mtime[ch.file_path] = max(file_mtime.get(ch.file_path, 0.0), ch.mtime)

    ordered_files = sorted(by_file.keys(), key=lambda fp: (-file_mtime[fp], fp))
    picked: List[Chunk] = []
    round_idx = 0
    while len(picked) < num_questions:
        progressed = False
        for fp in ordered_files:
            lst = by_file[fp]
            if round_idx < len(lst):
                picked.append(lst[round_idx])
                progressed = True
                if len(picked) >= num_questions:
                    break
        if not progressed:
            break
        round_idx += 1
    return picked


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    denom = math.sqrt(na) * math.sqrt(nb)
    return (dot / denom) if denom > 0.0 else 0.0


def rrf_fuse(
    bm25_chunks: Sequence[Chunk],
    vec_chunks: Sequence[Chunk],
    k: int = 60,
) -> List[Tuple[float, Chunk]]:
    """Reciprocal Rank Fusion: 1/(k + rank_bm25) + 1/(k + rank_vec)."""
    scores: Dict[int, float] = {}
    by_id: Dict[int, Chunk] = {}
    for rank, ch in enumerate(bm25_chunks, 1):
        by_id[ch.chunk_id] = ch
        scores[ch.chunk_id] = scores.get(ch.chunk_id, 0.0) + 1.0 / (k + rank)
    for rank, ch in enumerate(vec_chunks, 1):
        by_id[ch.chunk_id] = ch
        scores[ch.chunk_id] = scores.get(ch.chunk_id, 0.0) + 1.0 / (k + rank)
    fused = [(sc, by_id[cid]) for cid, sc in scores.items()]
    fused.sort(key=lambda x: (-x[0], -x[1].mtime, x[1].start_line))
    return fused


def select_even_chunks(chunks: Sequence[Chunk], count: int) -> List[Chunk]:
    """Sample up to `count` chunks evenly across the full span of a file."""
    n = len(chunks)
    if n == 0 or count <= 0:
        return []
    if n <= count:
        return list(chunks)
    if count == 1:
        return [chunks[n // 2]]
    picked: List[Chunk] = []
    seen = set()
    for i in range(count):
        idx = int(round(i * (n - 1) / (count - 1)))
        if idx not in seen:
            seen.add(idx)
            picked.append(chunks[idx])
    return picked
