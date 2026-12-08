"""Search result object shared by every retriever (BM25, dense, hybrid)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import Chunk


@dataclass(frozen=True)
class SearchResult:
    rank: int      # 1 = best
    score: float   # scale depends on the retriever: compare ranks, not scores
    chunk: Chunk

    def to_api_dict(self) -> dict[str, Any]:
        """Shape used by the /retrieve response (see docs/retrieval_schema.md)."""
        c = self.chunk
        return {
            "doc_name": c.title if c.doc_type == "upload" else f"{c.doc_id} \u00b7 {c.title}",
            "snippet": c.text,
            "score": round(self.score, 4),
            "rank": self.rank,
            "chunk_id": c.chunk_id,
            "doc_id": c.doc_id,
            "title": c.title,
            "section": c.section,
            "page": c.page,
            "language": c.language,
            "doc_type": c.doc_type,
        }
