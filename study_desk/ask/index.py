"""Build and query an index over the study vault."""

from __future__ import annotations

import os
from collections import Counter
from typing import List, Optional, Sequence, Tuple, TYPE_CHECKING

from study_desk.ask.files import Chunk, FileRecord, parse_markdown, parse_txt_transcript
from study_desk.ask.retrieval import _pack_chunks, retrieve, retrieve_hybrid, select_quiz_chunks
from study_desk.config.paths import DEFAULT_CONCEPTS_DIR, DEFAULT_VAULT_DIR
from study_desk.storage.embeddings import EmbeddingCache
from study_desk.vault import layout

if TYPE_CHECKING:
    from study_desk.ask.backends.ollama import OllamaSession


class VaultIndex:
    def __init__(
        self,
        vault_dir: str = DEFAULT_VAULT_DIR,
        concepts_dir: str = DEFAULT_CONCEPTS_DIR,
        course: Optional[str] = None,
        include_concepts: bool = False,
    ) -> None:
        self.vault_dir = os.path.expanduser(vault_dir)
        self.concepts_dir = os.path.expanduser(concepts_dir)
        self.requested_course = course
        self.resolved_course: Optional[str] = None
        self.include_concepts = include_concepts

        self.files: List[FileRecord] = []
        self.chunks: List[Chunk] = []
        self.df: Counter = Counter()
        self.avg_len: float = 1.0

    list_courses = staticmethod(layout.list_courses)

    @classmethod
    def resolve_course(cls, vault_dir: str, requested: str) -> Optional[str]:
        req = (requested or "").strip().lower()
        for c in cls.list_courses(vault_dir):
            if c.lower() == req:
                return c
        return None

    def build(self) -> None:
        self.files = []
        self.chunks = []
        self.df = Counter()

        discovered: List[Tuple[str, str, str, str]] = []  # (course, category, abs_path, rel_path)
        vault_root = layout.vault_root_for(self.vault_dir)

        if self.requested_course:
            resolved = self.resolve_course(self.vault_dir, self.requested_course)
            if not resolved:
                avail = self.list_courses(self.vault_dir)
                avail_str = ", ".join(avail) if avail else "(none)"
                raise ValueError(
                    f"Course '{self.requested_course}' not found in {self.vault_dir}. "
                    f"Available courses: {avail_str}"
                )
            self.resolved_course = resolved
            target_courses = [resolved]
        else:
            self.resolved_course = None
            target_courses = self.list_courses(self.vault_dir)

        for cname in target_courses:
            for category, path in layout.index_course_files(os.path.join(self.vault_dir, cname)):
                discovered.append((cname, category, path, os.path.relpath(path, vault_root)))

        for cname, category, path in layout.index_vault_files(
            vault_root, self.concepts_dir,
            include_concepts=not self.requested_course or self.include_concepts,
            include_global=not self.requested_course,
        ):
            discovered.append((cname, category, path, os.path.relpath(path, vault_root)))

        for course_name, category, fpath, rel_path in discovered:
            self._ingest_file(course_name, category, fpath, rel_path)

        total_len = sum(len(c.tokens) for c in self.chunks)
        self.avg_len = (total_len / len(self.chunks)) if self.chunks else 1.0
        for c in self.chunks:
            for tok in set(c.tokens):
                self.df[tok] += 1

    def _ingest_file(self, course: str, category: str, fpath: str, rel_path: str) -> None:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
            mtime = os.path.getmtime(fpath)
        except OSError:
            return

        if not raw.strip():
            return

        if fpath.lower().endswith(".txt"):
            new_chunks, title, preview = self._parse_txt_transcript(
                raw, course, category, fpath, rel_path, mtime
            )
        else:
            new_chunks, title, preview = self._parse_markdown(
                raw, course, category, fpath, rel_path, mtime
            )

        self.chunks.extend(new_chunks)
        self.files.append(
            FileRecord(
                course=course,
                category=category,
                file_path=fpath,
                rel_path=rel_path,
                title=title,
                mtime=mtime,
                chunk_count=len(new_chunks),
                preview=preview,
            )
        )

    def _parse_txt_transcript(
        self,
        raw: str,
        course: str,
        category: str,
        fpath: str,
        rel_path: str,
        mtime: float,
        chunk_id_offset: Optional[int] = None,
    ) -> Tuple[List[Chunk], str, str]:
        offset = len(self.chunks) if chunk_id_offset is None else chunk_id_offset
        return parse_txt_transcript(raw, course, category, fpath, rel_path, mtime, offset)

    def _parse_markdown(
        self,
        raw: str,
        course: str,
        category: str,
        fpath: str,
        rel_path: str,
        mtime: float,
        chunk_id_offset: Optional[int] = None,
    ) -> Tuple[List[Chunk], str, str]:
        offset = len(self.chunks) if chunk_id_offset is None else chunk_id_offset
        return parse_markdown(raw, course, category, fpath, rel_path, mtime, offset)

    def retrieve(
        self,
        query: str,
        top_k: int = 6,
        max_chars: int = 6500,
        chunks_override: Optional[Sequence[Chunk]] = None,
    ) -> List[Tuple[float, Chunk]]:
        return retrieve(self, query, top_k, max_chars, chunks_override)

    def retrieve_hybrid(
        self,
        query: str,
        session: Optional["OllamaSession"],
        embed_model: str,
        cache_path: str,
        top_k: int = 6,
        max_chars: int = 6500,
        chunks_override: Optional[Sequence[Chunk]] = None,
    ) -> List[Tuple[float, Chunk]]:
        return retrieve_hybrid(
            self, query, session, embed_model, cache_path, top_k, max_chars, chunks_override,
            cache_factory=EmbeddingCache,
        )

    _pack_chunks = staticmethod(_pack_chunks)

    def select_quiz_chunks(
        self,
        num_questions: int,
        topic: str = "",
        completed_slugs: Optional[Sequence[str]] = None,
    ) -> List[Chunk]:
        return select_quiz_chunks(self, num_questions, topic, completed_slugs)
