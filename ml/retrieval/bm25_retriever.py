"""BM25 lexical retriever (baseline).

One BM25 index per language, so that word statistics (IDF) are computed inside
a single language and French and English chunks never compete with each other.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

import numpy as np
from rank_bm25 import BM25Okapi

from .config import BM25_B, BM25_K1, DEFAULT_LANGUAGE, LANGUAGES
from .language import detect_language
from .models import Chunk
from .preprocessing import tokenize
from .results import SearchResult


def _matches(chunk: Chunk, filters: dict[str, Any]) -> bool:
    for field, allowed in filters.items():
        allowed_values = [allowed] if isinstance(allowed, str) else list(allowed)
        if getattr(chunk, field, None) not in allowed_values:
            return False
    return True


class BM25Retriever:
    def __init__(
        self,
        chunks: Iterable[Chunk],
        stem: bool = True,
        use_title: bool = True,
        k1: float = BM25_K1,
        b: float = BM25_B,
    ) -> None:
        self.stem = stem
        self.use_title = use_title
        self.k1, self.b = k1, b
        self._chunks: dict[str, list[Chunk]] = {}
        self._index: dict[str, BM25Okapi] = {}
        self.rebuild(chunks)

    def rebuild(self, chunks: Iterable[Chunk]) -> None:
        """Index these chunks instead of the current ones (BM25 cannot be updated in place)."""
        new_chunks: dict[str, list[Chunk]] = {}
        new_index: dict[str, BM25Okapi] = {}
        chunks = list(chunks)
        for lang in LANGUAGES:
            lang_chunks = [c for c in chunks if c.language == lang]
            if not lang_chunks:
                continue
            tokenized = [self._chunk_tokens(c) for c in lang_chunks]
            new_chunks[lang] = lang_chunks
            new_index[lang] = BM25Okapi(tokenized, k1=self.k1, b=self.b)
        self._chunks, self._index = new_chunks, new_index  # swapped at once: a search never sees half an index

    def _chunk_tokens(self, chunk: Chunk) -> list[str]:
        parts = [chunk.text]
        if self.use_title:
            parts = [chunk.title, chunk.section or "", chunk.text]
        return tokenize(" ".join(parts), chunk.language, stem=self.stem)

    def resolve_language(self, query: str, language: str = "auto") -> str:
        if language == "auto":
            return detect_language(query, DEFAULT_LANGUAGE)
        if language not in LANGUAGES:
            raise ValueError(f"language must be 'auto', 'fr' or 'en', got {language!r}")
        return language

    def search(
        self,
        query: str,
        top_k: int = 5,
        language: str = "auto",
        filters: Optional[dict[str, Any]] = None,
    ) -> list[SearchResult]:
        lang = self.resolve_language(query, language)
        if lang not in self._index:
            return []

        query_tokens = tokenize(query, lang, stem=self.stem)
        if not query_tokens:
            return []

        scores = self._index[lang].get_scores(query_tokens)
        results: list[SearchResult] = []
        for idx in np.argsort(scores)[::-1]:
            score = float(scores[idx])
            if score <= 0:  # no word in common with the query
                break
            chunk = self._chunks[lang][idx]
            if filters and not _matches(chunk, filters):
                continue
            results.append(SearchResult(rank=len(results) + 1, score=score, chunk=chunk))
            if len(results) == top_k:
                break
        return results
