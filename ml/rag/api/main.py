
"""FastAPI generation service supporting No-RAG baseline (/generate) and end-to-end RAG (/rag).

Run from repository root:
    uvicorn ml.rag.api.main:app --host 0.0.0.0 --port 8004
"""

from __future__ import annotations

import logging
import math
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ml.rag.citation_abstention import detect_abstention
from ml.rag.completeness_checker import CompletenessChecker
from ml.rag.config import (
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_RAG_MAX_TOKENS,
    DEFAULT_RETRIEVAL_TOP_K,
    resolve_provider_config,
    resolve_retrieval_service_url,
)
from ml.rag.llm_client import (
    GenerationSettings,
    LLMClientError,
    OpenAICompatibleLLMClient,
)
from ml.rag.pipeline import (
    RAGPipeline,
    RAGPipelineResponse,
)
from ml.rag.prompts import (
    NO_RAG_PROMPT_VERSION,
    RAG_PROMPT_VERSION,
    build_no_rag_messages,
)
from ml.rag.retriever_client import (
    BaseRetriever,
    HttpRetrieverClient,
    RetrievalLanguage,
    RetrievalMode,
    RetrievedDocument,
    RetrieverClientError,
)

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# Application lifecycle
# -------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize and close application-scoped LLM and retriever clients."""
    llm_client: OpenAICompatibleLLMClient | None = None
    retriever_client: HttpRetrieverClient | None = None

    try:
        llm_client = OpenAICompatibleLLMClient()
        retriever_client = HttpRetrieverClient()

        app.state.llm_client = llm_client
        app.state.retriever_client = retriever_client

        logger.info(
            "SupportAI RAG generation service started (retrieval=%s).",
            retriever_client.service_url,
        )
        yield

    finally:
        if retriever_client is not None:
            try:
                retriever_client.close()
            except Exception:
                logger.exception("Failed to close retrieval client.")

        if llm_client is not None:
            try:
                llm_client.close()
            except Exception:
                logger.exception("Failed to close LLM client.")

        logger.info("SupportAI RAG generation service stopped.")


app = FastAPI(
    title="SupportAI - RAG & LLM Generation Service",
    description=(
        "End-to-end RAG generation service (/rag) and "
        "No-RAG zero-context baseline (/generate)."
    ),
    version="0.2.0",
    lifespan=lifespan,
)


# -------------------------------------------------------------------
# Pydantic schemas
# -------------------------------------------------------------------

class SourceDocument(BaseModel):
    """Compatible with backend/schemas/retrieval.py::SourceDocument."""

    model_config = ConfigDict(extra="forbid")

    doc_name: str
    snippet: str
    score: float


def _validate_non_empty_question(value: str) -> str:
    """Strip surrounding whitespace and reject an empty question."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Question cannot be empty.")
    return cleaned


class GenerateRequest(BaseModel):
    """Input schema for zero-context generation."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="User question without retrieved document context.",
    )
    context_documents: list[SourceDocument] = Field(
        default_factory=list,
        description=(
            "Optional context documents from backend contract "
            "(ignored in no-RAG mode)."
        ),
    )

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        return _validate_non_empty_question(value)


class GenerateResponse(BaseModel):
    """Output schema compatible with the existing backend response."""

    answer: str
    is_abstained: bool = False
    sources: list[SourceDocument] = Field(default_factory=list)
    mode: Literal["no_rag"] = "no_rag"
    prompt_version: str = NO_RAG_PROMPT_VERSION
    model_used: str
    used_fallback: bool = False
    latency_ms: float


class RAGGenerateRequest(BaseModel):
    """Input schema for end-to-end RAG retrieval + context + generation."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Customer question to answer using retrieved NovaShop evidence.",
    )
    top_k: int = Field(
        default=DEFAULT_RETRIEVAL_TOP_K,
        ge=1,
        le=20,
        description="Number of chunks to retrieve when context_documents is not supplied.",
    )
    language: RetrievalLanguage = Field(
        default="auto",
        description="Query language override ('auto', 'fr', or 'en').",
    )
    retrieval_mode: RetrievalMode | None = Field(
        default=None,
        description="Optional retrieval mode ('hybrid', 'dense', or 'bm25').",
    )
    filters: dict[str, str | list[str]] | None = Field(
        default=None,
        description="Optional metadata filters forwarded to the retrieval service.",
    )
    prompt_version: str | None = Field(
        default=None,
        description=f"Grounded RAG prompt version (default: {RAG_PROMPT_VERSION}).",
    )
    min_similarity: float | None = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        description=(
            "Optional cosine similarity threshold override. "
            "Omit to use the configured default (RAG_MIN_SIMILARITY, 0.80); "
            "pass null to disable filtering for this request."
        ),
    )
    context_documents: list[RetrievedDocument] | None = Field(
        default=None,
        description=(
            "Optional pre-retrieved documents (e.g., from backend/MCP). "
            "When omitted, the service queries the retrieval service automatically."
        ),
    )

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        return _validate_non_empty_question(value)

    @field_validator("min_similarity", mode="before")
    @classmethod
    def validate_min_similarity(cls, value: object) -> object:
        """Reject booleans and non-finite values before numeric coercion."""
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("min_similarity cannot be a boolean.")
        if not isinstance(value, (int, float)):
            raise ValueError("min_similarity must be a number.")
        if not math.isfinite(value):
            raise ValueError("min_similarity must be finite.")
        return value


# -------------------------------------------------------------------
# Dependencies
# -------------------------------------------------------------------

def get_llm_client(request: Request) -> OpenAICompatibleLLMClient:
    """Retrieve the application-scoped LLM client."""
    client = getattr(request.app.state, "llm_client", None)
    if client is None:
        raise HTTPException(
            status_code=503,
            detail="LLM service is not initialized.",
        )
    return client


def get_retriever_client(request: Request) -> BaseRetriever:
    """Retrieve the application-scoped retriever client."""
    retriever = getattr(request.app.state, "retriever_client", None)
    if retriever is None:
        raise HTTPException(
            status_code=503,
            detail="Retrieval client is not initialized.",
        )
    return retriever


# -------------------------------------------------------------------
# Health endpoint
# -------------------------------------------------------------------

@app.get("/health")
def health() -> dict[str, object]:
    """Return process health and non-secret provider/retrieval configuration."""
    provider = resolve_provider_config()
    settings = GenerationSettings()

    return {
        "status": "ok",
        "mode": "rag",
        "modes": ["no_rag", "rag"],
        "provider": provider.provider,
        "api_key_configured": bool(provider.api_key),
        "primary_model": settings.primary_model,
        "fallback_model": settings.fallback_model,
        "prompt_version": NO_RAG_PROMPT_VERSION,
        "rag_prompt_version": RAG_PROMPT_VERSION,
        "retrieval_service_url": resolve_retrieval_service_url(),
        "retrieval_top_k": DEFAULT_RETRIEVAL_TOP_K,
        "min_similarity_threshold": DEFAULT_MIN_SIMILARITY,
    }


# -------------------------------------------------------------------
# No-RAG generation endpoint
# -------------------------------------------------------------------

@app.post("/generate", response_model=GenerateResponse)
def generate(
    req: GenerateRequest,
    client: OpenAICompatibleLLMClient = Depends(get_llm_client),
) -> GenerateResponse:
    """Generate an answer without RAG or retrieved documents."""
    messages = build_no_rag_messages(req.question)

    try:
        result = client.generate(messages)
        is_abstained = detect_abstention(result.answer)
        logger.info("Abstention detection (no_rag): %s", is_abstained)

    except LLMClientError as exc:
        logger.error("LLM generation failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="The generation service is temporarily unavailable.",
        ) from exc

    return GenerateResponse(
        answer=result.answer,
        is_abstained=is_abstained,
        sources=[],
        mode="no_rag",
        prompt_version=NO_RAG_PROMPT_VERSION,
        model_used=result.model_used,
        used_fallback=result.used_fallback,
        latency_ms=result.latency_ms,
    )


# -------------------------------------------------------------------
# End-to-end RAG generation endpoint
# -------------------------------------------------------------------

@app.post("/rag", response_model=RAGPipelineResponse)
def rag_generate(
    req: RAGGenerateRequest,
    client: OpenAICompatibleLLMClient = Depends(get_llm_client),
    retriever: BaseRetriever = Depends(get_retriever_client),
) -> RAGPipelineResponse:
    """Retrieve evidence, assemble grounded context, generate and verify an answer."""

    # The same application-scoped LLM client is reused.
    # The completeness checker makes an additional LLM call after generation.
    generation_settings=GenerationSettings(
        max_tokens=DEFAULT_RAG_MAX_TOKENS,
    )
    completeness_checker = CompletenessChecker(
        llm_client=client,
        generation_settings=generation_settings,
    )


    pipeline = RAGPipeline(
        retriever=retriever,
        llm_client=client,
        completeness_checker=completeness_checker,
    )

    run_kwargs: dict[str, object] = {}

    # Distinguish omitted from explicitly supplied null.
    if "min_similarity" in req.model_fields_set:
        run_kwargs["min_similarity"] = req.min_similarity

    try:
        response = pipeline.run(
            req.question,
            top_k=req.top_k,
            language=req.language,
            retrieval_mode=req.retrieval_mode,
            filters=req.filters,
            prompt_version=req.prompt_version,
            context_documents=req.context_documents,
            generation_settings=generation_settings,
            **run_kwargs,  # type: ignore[arg-type]
        )

        logger.info(
            (
                "RAG response generated: abstained=%s sources=%d "
                "claims_attributed=%d retrieved=%d filtered_out=%d model=%s"
            ),
            response.is_abstained,
            len(response.sources),
            len(response.claim_attributions),
            response.retrieved_count,
            response.filtered_out_count,
            response.model_used,
        )

        return response

    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    except RetrieverClientError as exc:
        logger.error("Retrieval call failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="The retrieval service is temporarily unavailable.",
        ) from exc

    except LLMClientError as exc:
        logger.error("LLM generation failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="The generation service is temporarily unavailable.",
        ) from exc
