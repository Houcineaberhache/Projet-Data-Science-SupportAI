"""Hybrid retriever: fuses several retrievers with Reciprocal Rank Fusion (RRF).

Each retriever returns its best chunks; a chunk gets weight / (k + rank) from every
list it appears in, and the scores are added. A chunk ranked high by several
retrievers wins. Only RANKS are used: BM25 scores (about 4 to 16) and cosine
scores (about 0.78 to 0.88) cannot be added directly.

Same interface as the other retrievers: search(query, top_k, language, filters).
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from .results import SearchResult


class HybridRetriever:
    def __init__(
        self,
        retrievers: Sequence[Any],
        weights: Optional[Sequence[float]] = None,
        k: int = 60,
        candidates: int = 50,
    ) -> None:
        """`k` = 60 is the usual RRF constant. `candidates` = chunks taken from each retriever."""
        if not retrievers:
            raise ValueError("at least one retriever is needed")
        self.retrievers = list(retrievers)
        self.weights = list(weights) if weights is not None else [1.0] * len(self.retrievers)
        if len(self.weights) != len(self.retrievers):
            raise ValueError("one weight per retriever")
        self.k = k
        self.candidates = candidates

    @property
    def max_score(self) -> float:
        """Raw score of a chunk ranked first by every retriever: the upper bound of the fusion."""
        return sum(self.weights) / (self.k + 1)

    def resolve_language(self, query: str, language: str = "auto") -> str:
        return self.retrievers[0].resolve_language(query, language)

    def search(
        self,
        query: str,
        top_k: int = 5,
        language: str = "auto",
        filters: Optional[dict[str, Any]] = None,
    ) -> list[SearchResult]:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        lang = self.resolve_language(query, language)  # decided once, shared by all retrievers

        scores: dict[str, float] = {}
        chunks = {}
        for weight, retriever in zip(self.weights, self.retrievers):
            for result in retriever.search(query, top_k=self.candidates, language=lang, filters=filters):
                chunk_id = result.chunk.chunk_id
                scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (self.k + result.rank)
                chunks.setdefault(chunk_id, result.chunk)

        best = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:top_k]
        return [SearchResult(rank=rank, score=scores[chunk_id], chunk=chunks[chunk_id])
                for rank, chunk_id in enumerate(best, start=1)]
