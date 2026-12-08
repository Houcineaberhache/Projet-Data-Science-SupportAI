
"""FastAPI basic generation service (No-RAG zero-context mode).

Run from repository root:
    uvicorn ml.rag.api.main:app --host 0.0.0.0 --port 8003

This service generates answers without document retrieval or RAG context.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from typing import Literal, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ml.rag.config import resolve_provider_config
from ml.rag.llm_client import (
    GenerationSettings,
    LLMClientError,
    OpenAICompatibleLLMClient,
)
from ml.rag.prompts import (
    NO_RAG_PROMPT_VERSION,
    build_no_rag_messages,
)

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# Abstention detection
# -------------------------------------------------------------------

def detect_abstention(answer: str) -> bool:
    """Detect explicit abstention phrases in English or French."""

    markers = [
        "i don't have access",
        "i do not have access",
        "i cannot confirm",
        "i can't confirm",
        "i cannot verify",
        "i can't verify",
        "i don't have enough information",
        "i do not have enough information",
        "i am unable to confirm",
        "i'm unable to confirm",
        "i am unable to verify",
        "i'm unable to verify",
        "i don't know",
        "i do not know",
        "je n'ai pas accès",
        "je n'ai pas acces",
        "je ne peux pas confirmer",
        "je ne peux pas vérifier",
        "je ne peux pas verifier",
        "je ne dispose pas d'informations",
        "je ne dispose pas d'information",
        "je ne dispose pas des informations",
        "ne contiennent pas d'information",
        "ne contiennent pas d’information",
        "don't contain information",
        "do not contain information",
        "je ne dispose pas des",
        "je n'ai pas suffisamment d'informations",
        "je n'ai pas assez d'informations",
        "je ne suis pas en mesure de confirmer",
        "je ne sais pas",
    ]

    normalized = (
        answer.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u02bc", "'")
        .casefold()
    )
    normalized = re.sub(r"\s+", " ", normalized)

    return any(marker in normalized for marker in markers)


# -------------------------------------------------------------------
# Application lifecycle
# -------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize and close the LLM client with the application."""

    client = OpenAICompatibleLLMClient()
    app.state.llm_client = client

    logger.info("SupportAI No-RAG generation service started.")

    try:
        yield
    finally:
        client.close()
        logger.info("SupportAI No-RAG generation service stopped.")


app = FastAPI(
    title="SupportAI - Basic Generation Service (No-RAG)",
    description=(
        "Zero-context LLM generation service without document retrieval."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


# -------------------------------------------------------------------
# Pydantic schemas
# -------------------------------------------------------------------

class SourceDocument(BaseModel):
    """Compatible with backend/schemas/retrieval.py::SourceDocument."""

    doc_name: str
    snippet: str
    score: float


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
        description="Optional context documents from backend contract (ignored in no-RAG mode).",
    )

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        """Reject questions containing only whitespace."""

        value = value.strip()

        if not value:
            raise ValueError("Question cannot be empty.")

        return value


class GenerateResponse(BaseModel):
    """Output schema compatible with the existing backend response."""

    answer: str

    is_abstained: bool = False

    sources: list[SourceDocument] = Field(
        default_factory=list
    )

    mode: Literal["no_rag"] = "no_rag"

    prompt_version: str = NO_RAG_PROMPT_VERSION

    model_used: str

    used_fallback: bool = False

    latency_ms: float


# -------------------------------------------------------------------
# Dependencies
# -------------------------------------------------------------------

def get_llm_client(
    request: Request,
) -> OpenAICompatibleLLMClient:
    """Retrieve the application-scoped LLM client."""

    client = getattr(
        request.app.state,
        "llm_client",
        None,
    )

    if client is None:
        raise HTTPException(
            status_code=503,
            detail="LLM service is not initialized.",
        )

    return client


# -------------------------------------------------------------------
# Health endpoint
# -------------------------------------------------------------------

@app.get("/health")
def health() -> dict[str, object]:
    """Return service and provider configuration status."""

    provider = resolve_provider_config()
    settings = GenerationSettings()

    return {
        "status": "ok",
        "mode": "no_rag",
        "provider": provider.provider,
        "api_key_configured": bool(provider.api_key),
        "primary_model": settings.primary_model,
        "fallback_model": settings.fallback_model,
        "prompt_version": NO_RAG_PROMPT_VERSION,
    }


# -------------------------------------------------------------------
# Generation endpoint
# -------------------------------------------------------------------

@app.post(
    "/generate",
    response_model=GenerateResponse,
)
def generate(
    req: GenerateRequest,
    client: OpenAICompatibleLLMClient = Depends(
        get_llm_client
    ),
) -> GenerateResponse:
    """Generate an answer without RAG or retrieved documents."""

    messages = build_no_rag_messages(req.question)

    try:
        result = client.generate(messages)
        is_abstained = detect_abstention(result.answer)

        logger.info(
            "Abstention detection: %s",
            is_abstained,
        )

    except LLMClientError as exc:
        logger.error(
            "LLM generation failed: %s",
            type(exc).__name__,
        )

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
