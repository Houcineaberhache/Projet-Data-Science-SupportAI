"""The retrieval service: loads everything once, answers retrieval requests.

Kept free of any web framework, so it can be tested without a server. api.py wraps it in HTTP.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

from .config import DEFAULT_MODE, EMBEDDING_MODEL, HYBRID_DENSE_WEIGHT, RRF_K

MODES = ("hybrid", "dense", "bm25")
MAX_TOP_K = 20  # same limit as backend/schemas/retrieval.py
ALLOWED_FILTERS = ("doc_type", "category", "doc_id", "format")


def clean_filters(filters: Optional[dict[str, Any]]) -> Optional[dict[str, list[str]]]:
    """Only a few metadata fields may be filtered; each value becomes a list of strings."""
    if not filters:
        return None
    cleaned: dict[str, list[str]] = {}
    for field, value in filters.items():
        if field not in ALLOWED_FILTERS:
            raise ValueError(f"unknown filter {field!r}; allowed filters: {', '.join(ALLOWED_FILTERS)}")
        values = [value] if isinstance(value, str) else list(value)
        if not values or not all(isinstance(v, str) and v for v in values):
            raise ValueError(f"filter {field!r} needs one or more non-empty strings")
        cleaned[field] = values
    return cleaned


class RetrievalService:
    def __init__(self, retrievers: dict[str, Any], default_mode: str = DEFAULT_MODE,
                 info: Optional[dict[str, Any]] = None) -> None:
        if default_mode not in retrievers:
            raise ValueError(f"default mode {default_mode!r} is not available: {sorted(retrievers)}")
        self.retrievers = retrievers
        self.default_mode = default_mode
        self.info = info or {}
        self._lock = threading.Lock()  # one search at a time: simple and safe, a search takes ~200 ms

    @classmethod
    def load(cls, default_mode: str = DEFAULT_MODE) -> "RetrievalService":
        """Build the three retrievers. Slow (model load): called once, at start-up."""
        from .bm25_retriever import BM25Retriever
        from .data_loader import load_chunks
        from .dense_retriever import DenseRetriever
        from .hybrid_retriever import HybridRetriever

        chunks, report = load_chunks()
        bm25 = BM25Retriever(chunks)
        dense = DenseRetriever()
        if dense.collection.count() != len(chunks):
            raise RuntimeError(
                f"the index holds {dense.collection.count()} vectors but the corpus has {len(chunks)} "
                "chunks: rebuild it with python -m ml.retrieval.build_index"
            )
        hybrid = HybridRetriever([dense, bm25], weights=[HYBRID_DENSE_WEIGHT, 1.0], k=RRF_K)
        info = {"chunks": len(chunks), "chunking": report.chunking, "embedding_model": EMBEDDING_MODEL}
        service = cls({"hybrid": hybrid, "dense": dense, "bm25": bm25}, default_mode, info)
        service.warm_up()
        return service

    def warm_up(self) -> None:
        """Run one French and one English search per mode, so the language detector, the vector
        index and the model are all loaded before the first real request."""
        for mode in self.retrievers:
            for query in ("comment retourner un produit ?", "how to return a product"):
                self.retrieve(query, top_k=1, mode=mode)

    def health(self) -> dict[str, Any]:
        return {"status": "ok", "default_mode": self.default_mode, "modes": sorted(self.retrievers), **self.info}

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        language: str = "auto",
        mode: Optional[str] = None,
        filters: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        mode = mode or self.default_mode
        if mode not in self.retrievers:
            raise ValueError(f"unknown mode {mode!r}; choose from {', '.join(sorted(self.retrievers))}")
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}")
        filters = clean_filters(filters)

        retriever = self.retrievers[mode]
        start = time.perf_counter()
        with self._lock:
            language_used = retriever.resolve_language(query, language)
            results = retriever.search(query, top_k=top_k, language=language_used, filters=filters)
        latency_ms = 1000.0 * (time.perf_counter() - start)
        return {
            "query": query,
            "mode": mode,
            "language_used": language_used,
            "latency_ms": round(latency_ms, 1),
            "results": [r.to_api_dict() for r in results],
        }
