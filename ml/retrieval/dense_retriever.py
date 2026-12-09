"""Dense (vector similarity) retriever on top of the ChromaDB index.

Same interface as BM25Retriever: search(query, top_k, language, filters) returns
a list of SearchResult, best first. The score is the cosine similarity
(1 = same direction). Cosine scores of e5 models are compressed in a narrow
range, so compare ranks, not absolute values.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional
import numpy as np
from .config import CHROMA_PATH, DEFAULT_LANGUAGE, EMBEDDING_MODEL, LANGUAGES
from .embedding_models import CANDIDATES, encode_queries, load_model
from .language import detect_language
from .results import SearchResult
from .vector_store import open_collection, query_collection


class DenseRetriever:
    def __init__(
        self,
        model_key: str = EMBEDDING_MODEL,
        path: Path = CHROMA_PATH,
        model=None,
        spec: Optional[dict[str, str]] = None,
        collection=None,
        warmup: bool = True,
        extra_collection=None,
    ) -> None:
        """Open the index and load the model ONCE, at start-up (never per request).

        `model`, `spec` and `collection` can be injected, which is how the tests
        run without downloading anything.
        """
        self.spec = spec or CANDIDATES[model_key]
        # open the index first: a missing or mismatched index fails fast, before the slow model load
        self.collection = collection if collection is not None else open_collection(self.spec["name"], path)
        self.extra_collection = extra_collection  # documents uploaded at run time (same embedding space)
        self.model = model if model is not None else load_model(model_key)[0]
        if warmup:
            encode_queries(self.model, self.spec, ["warm-up"])  # the first call is always slower

    def resolve_language(self, query: str, language: str = "auto") -> str:
        if language == "auto":
            return detect_language(query, DEFAULT_LANGUAGE)
        if language not in LANGUAGES:
            raise ValueError(f"language must be 'auto', 'fr' or 'en', got {language!r}")
        return language
    def compute_similarities(
        self,
        query: str,
        chunk_ids: list[str],
    ) -> dict[str, float]:

        if not chunk_ids:
            return {}

        query_vector = np.asarray(
            encode_queries(self.model, self.spec, [query])[0]
        )

        similarities = {}

        for collection in (
            self.collection,
            self.extra_collection
        ):
            if collection is None:
                continue

            stored = collection.get(
                ids=chunk_ids,
                include=["embeddings"]
            )

            for chunk_id, embedding in zip(
                stored["ids"],
                stored["embeddings"]
            ):
                vector = np.asarray(embedding)

                denominator = (
                    np.linalg.norm(query_vector)
                    * np.linalg.norm(vector)
                )

                if denominator > 0:
                    similarity = np.dot(
                        query_vector, vector
                    ) / denominator

                    similarities[chunk_id] = float(
                        np.clip(similarity, -1.0, 1.0)
                    )

        return similarities
    def search(
        self,
        query: str,
        top_k: int = 5,
        language: str = "auto",
        filters: Optional[dict[str, Any]] = None,
    ) -> list[SearchResult]:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        lang = self.resolve_language(query, language)
        if not query.strip():
            return []

        query_embedding = encode_queries(self.model, self.spec, [query])[0]
        hits = query_collection(self.collection, query_embedding, top_k=top_k,
                                language=lang, filters=filters)
        if self.extra_collection is not None and self.extra_collection.count() > 0:
            hits += query_collection(self.extra_collection, query_embedding, top_k=top_k,
                                     language=lang, filters=filters)
            hits = sorted(hits, key=lambda hit: -hit[1])[:top_k]  # cosine scores are comparable
        return [SearchResult(rank=rank, score=similarity, chunk=chunk)
                for rank, (chunk, similarity) in enumerate(hits, start=1)]
