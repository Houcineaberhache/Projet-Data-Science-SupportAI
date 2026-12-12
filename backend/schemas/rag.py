
"""Pydantic models for the RAG generation service contract."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from schemas.retrieval import SourceDocument


class RAGRequest(BaseModel):
    """Request sent to the RAG generation service."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)

    # None means the RAG service performs retrieval itself.
    # A non-empty list means the caller supplies pre-retrieved context.
    context_documents: list[SourceDocument] | None = None


class RAGResponse(BaseModel):
    """Response returned by the RAG generation service."""

    model_config = ConfigDict(extra="forbid")

    # Main response
    answer: str
    is_abstained: bool = False
    sources: list[SourceDocument] = Field(default_factory=list)

    # RAG execution metadata
    mode: str | None = None
    prompt_version: str | None = None
    retrieval_mode: str | None = None
    language_used: str | None = None

    # Retrieval statistics
    retrieved_count: int | None = None
    filtered_out_count: int | None = None
    min_similarity_threshold: float | None = None
    max_similarity: float | None = None

    # Context statistics
    context_chars: int | None = None
    context_truncated: bool | None = None

    # Citations and model information
    cited_doc_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None
    used_fallback: bool | None = None
    fallback_reason: str | None = None
    claim_attributions: list[dict[str, Any]] = Field(default_factory=list)

    # Latency statistics
    retrieval_latency_ms: float | None = None
    generation_latency_ms: float | None = None
    latency_ms: float | None = None

    # Token statistics
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
