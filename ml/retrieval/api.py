"""HTTP API of the retrieval service (FastAPI).

Run from the repository root:   uvicorn ml.retrieval.api:app --port 8003
Contract consumed by the backend (backend/schemas/retrieval.py):   POST /retrieve
The extra fields of the response (rank, chunk_id, doc_id, title, section, page, raw_score...) are for
the RAG module and the admin dashboard.

Documents uploaded at run time:   POST /index, GET /index, DELETE /index/{doc_name}
If RETRIEVAL_ADMIN_KEY is set, these three routes need the header X-Admin-Key.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal, Optional, Union

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .config import ADMIN_KEY
from .service import MAX_TOP_K, RetrievalService
from .uploads import MAX_NAME_CHARS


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
    raw_score: float
    similarity: Optional[float] = Field(
        default=None,
        ge=-1.0,
        le=1.0
    )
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


class IndexRequest(BaseModel):
    doc_name: str = Field(..., min_length=1, max_length=MAX_NAME_CHARS, examples=["garantie_2027.pdf"])
    text: str = Field(..., min_length=1)
    language: Literal["auto", "fr", "en"] = "auto"


class IndexResponse(BaseModel):
    doc_name: str
    chunks_added: int
    chunks_replaced: int
    replaced: bool
    language: str


class DeleteResponse(BaseModel):
    doc_name: str
    chunks_removed: int


class DocumentInfo(BaseModel):
    doc_name: str
    language: str
    chunks: int


def create_app(service: Optional[RetrievalService] = None, admin_key: Optional[str] = None) -> FastAPI:
    """`service` can be injected (tests); otherwise it is loaded once, when the server starts."""
    key = ADMIN_KEY if admin_key is None else admin_key

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = service if service is not None else RetrievalService.load()
        yield

    app = FastAPI(title="SupportAI - Retrieval", version="1.1.0", lifespan=lifespan)

    def require_admin(x_admin_key: Optional[str] = Header(None)) -> None:
        if key and x_admin_key != key:
            raise HTTPException(status_code=401, detail="missing or wrong X-Admin-Key header")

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

    @app.post("/index", response_model=IndexResponse, dependencies=[Depends(require_admin)])
    def index_document(req: IndexRequest, request: Request):
        try:
            return request.app.state.service.index_document(req.doc_name, req.text, req.language)
        except ValueError as exc:  # empty or too long text, unsupported language
            raise HTTPException(status_code=422, detail=str(exc))
        except RuntimeError as exc:  # runtime indexing not available
            raise HTTPException(status_code=501, detail=str(exc))

    @app.get("/index", response_model=list[DocumentInfo], dependencies=[Depends(require_admin)])
    def list_documents(request: Request):
        try:
            return request.app.state.service.list_documents()
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc))

    @app.delete("/index/{doc_name:path}", response_model=DeleteResponse, dependencies=[Depends(require_admin)])
    def delete_document(doc_name: str, request: Request):
        try:
            return request.app.state.service.delete_document(doc_name)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"no uploaded document named {doc_name!r}")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc))

    return app


app = create_app()
