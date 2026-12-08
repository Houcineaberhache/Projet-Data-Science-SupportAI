"""The retrieval service: loads everything once, answers retrieval requests, indexes uploads.

Kept free of any web framework, so it can be tested without a server. api.py wraps it in HTTP.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

from .config import (
    DEFAULT_MODE, EMBEDDING_MODEL, HYBRID_DENSE_WEIGHT, RRF_K, UPLOADS_PATH,
)

MODES = ("hybrid", "dense", "bm25")
MAX_TOP_K = 20  # same limit as backend/schemas/retrieval.py
ALLOWED_FILTERS = ("doc_type", "category", "doc_id", "format")
BM25_HALF_SCORE = 8.0  # raw BM25 score that is shown as 0.5 (display scaling only, see scale_score)


def scale_score(raw: float, maximum: Optional[float] = None) -> float:
    """A raw score as a number between 0 and 1, for display.

    With a known maximum (hybrid: a chunk ranked first by every retriever; dense: cosine = 1) the raw
    score is divided by it. BM25 has no maximum, so it is squashed with raw / (raw + 8).
    This is NOT a probability: it says how strongly the retrievers rank a chunk, not how likely it
    is to contain the answer.
    """
    value = raw / maximum if maximum else (raw / (raw + BM25_HALF_SCORE) if raw > 0 else 0.0)
    return max(0.0, min(1.0, value))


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
                 info: Optional[dict[str, Any]] = None, score_max: Optional[dict[str, float]] = None,
                 indexer=None, lock: Optional[threading.Lock] = None) -> None:
        if default_mode not in retrievers:
            raise ValueError(f"default mode {default_mode!r} is not available: {sorted(retrievers)}")
        self.retrievers = retrievers
        self.default_mode = default_mode
        self.info = info or {}
        self.score_max = score_max or {}
        self.indexer = indexer  # RuntimeIndexer, or None when runtime indexing is not available
        # one search at a time: simple and safe, a search takes about 200 ms. The indexer shares this lock.
        self._lock = lock if lock is not None else threading.Lock()

    @classmethod
    def load(cls, default_mode: str = DEFAULT_MODE) -> "RetrievalService":
        """Build the retrievers. Slow (model load): called once, at start-up."""
        from .bm25_retriever import BM25Retriever
        from .data_loader import load_chunks
        from .dense_retriever import DenseRetriever
        from .embedding_models import CANDIDATES, embed_chunks
        from .hybrid_retriever import HybridRetriever
        from .uploads import RuntimeIndexer, UploadStore

        chunks, report = load_chunks()
        spec = CANDIDATES[EMBEDDING_MODEL]
        store = UploadStore(UPLOADS_PATH, spec["name"])
        bm25 = BM25Retriever(chunks + store.chunks())
        dense = DenseRetriever(extra_collection=store.collection)
        if dense.collection.count() != len(chunks):
            raise RuntimeError(
                f"the index holds {dense.collection.count()} vectors but the corpus has {len(chunks)} "
                "chunks: rebuild it with python -m ml.retrieval.build_index"
            )
        hybrid = HybridRetriever([dense, bm25], weights=[HYBRID_DENSE_WEIGHT, 1.0], k=RRF_K)

        lock = threading.Lock()
        indexer = RuntimeIndexer(
            store, bm25, chunks,
            embed=lambda new_chunks, guard: embed_chunks(dense.model, dense.spec, new_chunks, guard=guard),
            search_lock=lock,
        )
        info = {"chunks": len(chunks), "chunking": report.chunking, "embedding_model": EMBEDDING_MODEL}
        service = cls({"hybrid": hybrid, "dense": dense, "bm25": bm25}, default_mode, info,
                      score_max={"hybrid": hybrid.max_score, "dense": 1.0}, indexer=indexer, lock=lock)
        service.warm_up()
        return service

    def warm_up(self) -> None:
        """Run one French and one English search per mode, so the language detector, the vector
        index and the model are all loaded before the first real request."""
        for mode in self.retrievers:
            for query in ("comment retourner un produit ?", "how to return a product"):
                self.retrieve(query, top_k=1, mode=mode)

    def health(self) -> dict[str, Any]:
        health = {"status": "ok", "default_mode": self.default_mode, "modes": sorted(self.retrievers), **self.info}
        if self.indexer is not None:
            documents = self.indexer.documents()
            health["uploads"] = {"documents": len(documents), "chunks": sum(d["chunks"] for d in documents)}
        return health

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

        maximum = self.score_max.get(mode)
        hits = []
        for result in results:
            hit = result.to_api_dict()
            hit["score"] = round(scale_score(result.score, maximum), 4)  # 0 to 1, for display
            hit["raw_score"] = round(result.score, 6)                   # what the retriever computed
            hits.append(hit)
        return {
            "query": query,
            "mode": mode,
            "language_used": language_used,
            "latency_ms": round(latency_ms, 1),
            "results": hits,
        }

    # --- documents uploaded at run time ---------------------------------------------------------

    def _indexer(self):
        if self.indexer is None:
            raise RuntimeError("runtime indexing is not available in this service")
        return self.indexer

    def index_document(self, doc_name: str, text: str, language: str = "auto") -> dict[str, Any]:
        return self._indexer().index(doc_name, text, language)

    def delete_document(self, doc_name: str) -> dict[str, Any]:
        return self._indexer().delete(doc_name)

    def list_documents(self) -> list[dict[str, Any]]:
        return self._indexer().documents()
