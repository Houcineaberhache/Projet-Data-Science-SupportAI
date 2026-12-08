
"""The retrieval service: loads everything once, answers retrieval requests, indexes uploads.

Kept free of any web framework, so it can be tested without a server. api.py wraps it in HTTP.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

from .config import (
    DEFAULT_MODE,
    EMBEDDING_MODEL,
    HYBRID_DENSE_WEIGHT,
    RRF_K,
    UPLOADS_PATH,
)

MODES = ("hybrid", "dense", "bm25")
MAX_TOP_K = 20
ALLOWED_FILTERS = ("doc_type", "category", "doc_id", "format")
BM25_HALF_SCORE = 8.0


def scale_score(
    raw: float,
    maximum: Optional[float] = None,
) -> float:
    """Normalize a raw retrieval score between 0 and 1.

    Hybrid: divide by the theoretical maximum RRF score.
    Dense: divide by the maximum cosine similarity (1.0).
    BM25: apply raw / (raw + 8).

    This score is for display only, not a probability of relevance.
    """
    value = (
        raw / maximum
        if maximum
        else (
            raw / (raw + BM25_HALF_SCORE)
            if raw > 0
            else 0.0
        )
    )

    return max(0.0, min(1.0, value))


def clean_filters(
    filters: Optional[dict[str, Any]],
) -> Optional[dict[str, list[str]]]:
    """Validate metadata filters and convert values to lists of strings."""
    if not filters:
        return None

    cleaned: dict[str, list[str]] = {}

    for field, value in filters.items():

        if field not in ALLOWED_FILTERS:
            raise ValueError(
                f"unknown filter {field!r}; "
                f"allowed filters: {', '.join(ALLOWED_FILTERS)}"
            )

        values = (
            [value]
            if isinstance(value, str)
            else list(value)
        )

        if not values or not all(
            isinstance(v, str) and v for v in values
        ):
            raise ValueError(
                f"filter {field!r} needs one or more non-empty strings"
            )

        cleaned[field] = values

    return cleaned


class RetrievalService:

    def __init__(
        self,
        retrievers: dict[str, Any],
        default_mode: str = DEFAULT_MODE,
        info: Optional[dict[str, Any]] = None,
        score_max: Optional[dict[str, float]] = None,
        indexer=None,
        lock: Optional[threading.Lock] = None,
    ) -> None:

        if default_mode not in retrievers:
            raise ValueError(
                f"default mode {default_mode!r} is not available: "
                f"{sorted(retrievers)}"
            )

        self.retrievers = retrievers
        self.default_mode = default_mode
        self.info = info or {}
        self.score_max = score_max or {}
        self.indexer = indexer

        # Retrieval and runtime indexing share the same lock.
        self._lock = (
            lock
            if lock is not None
            else threading.Lock()
        )

    @classmethod
    def load(
        cls,
        default_mode: str = DEFAULT_MODE,
    ) -> "RetrievalService":
        """Build and initialize all retrievers once at startup."""

        from .bm25_retriever import BM25Retriever
        from .data_loader import load_chunks
        from .dense_retriever import DenseRetriever
        from .embedding_models import CANDIDATES, embed_chunks
        from .hybrid_retriever import HybridRetriever
        from .uploads import RuntimeIndexer, UploadStore

        # Load the original knowledge base.
        chunks, report = load_chunks()

        spec = CANDIDATES[EMBEDDING_MODEL]

        # Load persisted runtime uploads.
        store = UploadStore(
            UPLOADS_PATH,
            spec["name"],
        )

        # BM25 searches both original and uploaded documents.
        bm25 = BM25Retriever(
            chunks + store.chunks()
        )

        # Dense retrieval searches both ChromaDB collections.
        dense = DenseRetriever(
            extra_collection=store.collection
        )

        # Verify that the original vector index matches the corpus.
        if dense.collection.count() != len(chunks):
            raise RuntimeError(
                f"the index holds {dense.collection.count()} vectors "
                f"but the corpus has {len(chunks)} chunks: "
                "rebuild it with python -m ml.retrieval.build_index"
            )

        # Weighted Reciprocal Rank Fusion.
        hybrid = HybridRetriever(
            [dense, bm25],
            weights=[HYBRID_DENSE_WEIGHT, 1.0],
            k=RRF_K,
        )

        lock = threading.Lock()

        # Runtime document indexing.
        indexer = RuntimeIndexer(
            store,
            bm25,
            chunks,
            embed=lambda new_chunks, guard: embed_chunks(
                dense.model,
                dense.spec,
                new_chunks,
                guard=guard,
            ),
            search_lock=lock,
        )

        info = {
            "chunks": len(chunks),
            "chunking": report.chunking,
            "embedding_model": EMBEDDING_MODEL,
        }

        service = cls(
            {
                "hybrid": hybrid,
                "dense": dense,
                "bm25": bm25,
            },
            default_mode,
            info,
            score_max={
                "hybrid": hybrid.max_score,
                "dense": 1.0,
            },
            indexer=indexer,
            lock=lock,
        )

        service.warm_up()

        return service

    def warm_up(self) -> None:
        """Warm up every retrieval mode in French and English."""

        for mode in self.retrievers:

            for query in (
                "comment retourner un produit ?",
                "how to return a product",
            ):
                self.retrieve(
                    query,
                    top_k=1,
                    mode=mode,
                )

    def health(self) -> dict[str, Any]:
        """Return service health and runtime upload statistics."""

        health = {
            "status": "ok",
            "default_mode": self.default_mode,
            "modes": sorted(self.retrievers),
            **self.info,
        }

        if self.indexer is not None:

            documents = self.indexer.documents()

            health["uploads"] = {
                "documents": len(documents),
                "chunks": sum(
                    d["chunks"] for d in documents
                ),
            }

        return health

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        language: str = "auto",
        mode: Optional[str] = None,
        filters: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Retrieve relevant chunks and return normalized scores,
        raw retrieval scores and dense cosine similarities.
        """

        mode = mode or self.default_mode

        # Validate retrieval mode.
        if mode not in self.retrievers:
            raise ValueError(
                f"unknown mode {mode!r}; choose from "
                f"{', '.join(sorted(self.retrievers))}"
            )

        # Validate top_k.
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError(
                f"top_k must be between 1 and {MAX_TOP_K}"
            )

        filters = clean_filters(filters)

        retriever = self.retrievers[mode]

        start = time.perf_counter()

        with self._lock:

            # Resolve query language.
            language_used = retriever.resolve_language(
                query,
                language,
            )

            # Execute retrieval without changing the ranking.
            results = retriever.search(
                query,
                top_k=top_k,
                language=language_used,
                filters=filters,
            )

            similarities: dict[str, float] = {}

            # Dense mode already returns cosine similarity.
            if mode == "dense":

                similarities = {
                    result.chunk.chunk_id: result.score
                    for result in results
                }

            # Hybrid and BM25 modes require independent
            # dense similarity calculation.
            else:

                dense = self.retrievers.get("dense")

                if (
                    results
                    and dense is not None
                    and hasattr(dense, "compute_similarities")
                ):

                    similarities = dense.compute_similarities(
                        query,
                        [
                            result.chunk.chunk_id
                            for result in results
                        ],
                    )

        # Measure retrieval and similarity calculation latency.
        latency_ms = 1000.0 * (
            time.perf_counter() - start
        )

        maximum = self.score_max.get(mode)

        hits = []

        # Build the final API response in a single loop.
        for result in results:

            hit = result.to_api_dict()

            # Normalized retrieval score between 0 and 1.
            hit["score"] = round(
                scale_score(result.score, maximum),
                4,
            )

            # Preserve the original retrieval score.
            hit["raw_score"] = round(
                result.score,
                6,
            )

            # Independent dense cosine similarity.
            similarity = similarities.get(
                result.chunk.chunk_id
            )

            hit["similarity"] = (
                round(
                    max(-1.0, min(1.0, float(similarity))),
                    6,
                )
                if similarity is not None
                else None
            )

            hits.append(hit)

        return {
            "query": query,
            "mode": mode,
            "language_used": language_used,
            "latency_ms": round(latency_ms, 1),
            "results": hits,
        }

    # --- Documents uploaded at runtime ----------------------------

    def _indexer(self):

        if self.indexer is None:
            raise RuntimeError(
                "runtime indexing is not available in this service"
            )

        return self.indexer

    def index_document(
        self,
        doc_name: str,
        text: str,
        language: str = "auto",
    ) -> dict[str, Any]:
        """Index or replace an uploaded document."""

        return self._indexer().index(
            doc_name,
            text,
            language,
        )

    def delete_document(
        self,
        doc_name: str,
    ) -> dict[str, Any]:
        """Delete an uploaded document from the retrieval indexes."""

        return self._indexer().delete(doc_name)

    def list_documents(self) -> list[dict[str, Any]]:
        """List all dynamically indexed documents."""

        return self._indexer().documents()
