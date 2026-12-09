
"""Pydantic models for the Retrieval and RAG source document contracts."""

from pydantic import BaseModel, ConfigDict, Field


class SourceDocument(BaseModel):
    """Retrieved document snippet with source metadata and relevance scores."""

    model_config = ConfigDict(extra="forbid")

    # Core fields
    doc_name: str
    snippet: str
    score: float

    # Retrieval and citation metadata
    raw_score: float | None = None
    similarity: float | None = None
    rank: int | None = None
    chunk_id: str | None = None
    doc_id: str | None = None
    title: str | None = None
    section: str | None = None
    page: int | None = None
    language: str | None = None
    doc_type: str | None = None
    citation_label: str | None = None


class RetrievalRequest(BaseModel):
    """Request sent to the Retrieval service."""

    query: str
    top_k: int = Field(default=3, ge=1, le=20)


class RetrievalResponse(BaseModel):
    """Response returned by the Retrieval service."""

    query: str
    results: list[SourceDocument] = Field(default_factory=list)
