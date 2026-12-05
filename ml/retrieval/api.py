"""HTTP API of the retrieval service (FastAPI).

Run from the repository root:   uvicorn ml.retrieval.api:app --port 8003
Contract consumed by the backend (backend/schemas/retrieval.py):   POST /retrieve
The extra fields of the response (rank, chunk_id, doc_id, title, section, page...) are for the
RAG module: they carry the information needed to cite sources.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal, Optional, Union

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .service import MAX_TOP_K, RetrievalService


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000, examples=["How can I return my headphones?"])
    top_k: int = Field(3, ge=1, le=MAX_TOP_K)
    language: Literal["auto", "fr", "en"] = "auto"
    mode: Optional[Literal["hybrid", "dense", "bm25"]] = None  # default: the service's default mode
    filters: Optional[dict[str, Union[str, list[str]]]] = Field(
        None, examples=[{"doc_type": ["faq", "policy"]}])


class SourceDocument(BaseModel):
    doc_name: str
    snippet: str
    score: float
    rank: int
    chunk_id: str
    doc_id: str
    title: str
    section: Optional[str] = None
    page: Optional[int] = None
    language: str
    doc_type: str


class RetrieveResponse(BaseModel):
    query: str
    mode: str
    language_used: str
    latency_ms: float
    results: list[SourceDocument]


def create_app(service: Optional[RetrievalService] = None) -> FastAPI:
    """`service` can be injected (tests); otherwise it is loaded once, when the server starts."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = service if service is not None else RetrievalService.load()
        yield

    app = FastAPI(title="SupportAI - Retrieval", version="1.0.0", lifespan=lifespan)

    @app.get("/health")
    def health(request: Request):
        return request.app.state.service.health()

    @app.post("/retrieve", response_model=RetrieveResponse)
    def retrieve(req: RetrieveRequest, request: Request):
        try:
            return request.app.state.service.retrieve(
                req.query, top_k=req.top_k, language=req.language, mode=req.mode, filters=req.filters)
        except ValueError as exc:  # for example an unknown filter field
            raise HTTPException(status_code=422, detail=str(exc))

    return app


app = create_app()
