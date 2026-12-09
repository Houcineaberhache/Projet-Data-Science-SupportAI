"""Client for the external RAG generation service with a safe local fallback."""

from __future__ import annotations

import json
import logging
import math
import os
import urllib.error
import urllib.request
from typing import Any

from pydantic import ValidationError

from schemas.rag import RAGRequest, RAGResponse
from schemas.retrieval import SourceDocument

logger = logging.getLogger(__name__)


def _read_timeout_seconds() -> float:
    """Read a finite, positive timeout from the environment."""
    raw = os.getenv("RAG_TIMEOUT_SECONDS", "90.0")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("RAG_TIMEOUT_SECONDS must be a number.") from exc

    if not math.isfinite(value) or value <= 0:
        raise ValueError("RAG_TIMEOUT_SECONDS must be a finite positive number.")

    return value


TIMEOUT_SECONDS = _read_timeout_seconds()


def _fallback_generate(
    question: str,
    context_documents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a safe abstention when the external RAG service is unavailable.

    The fallback deliberately does not invent policy details or claim that
    supplied documents support an answer without running grounded generation.
    """
    del question, context_documents  # Kept in the signature for caller compatibility.

    return {
        "answer": "I could not generate a reliable answer from the available documents.",
        "is_abstained": True,
        "sources": [],
    }


def generate_rag_answer(
    question: str,
    context_documents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate an answer via the external RAG service or safely abstain.

    If context documents are provided, they are forwarded to the RAG service.
    If no documents are provided, ``None`` is sent so the RAG service can
    perform retrieval itself.
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a non-empty string.")

    if context_documents is not None and not isinstance(context_documents, list):
        raise ValueError("context_documents must be a list or None.")

    service_url = os.getenv("RAG_SERVICE_URL", "").strip()
    if not service_url:
        logger.warning("RAG_SERVICE_URL is not configured; returning abstention.")
        return _fallback_generate(question, context_documents)

    try:
        sources_models: list[SourceDocument] | None = None
        if context_documents:
            sources_models = [
                SourceDocument.model_validate(document)
                for document in context_documents
            ]

        # An empty list must mean "no pre-retrieved context". The RAG service
        # interprets None as a request to retrieve documents automatically.
        req_obj = RAGRequest(
            question=question.strip(),
            context_documents=sources_models,
        )
        data = json.dumps(req_obj.model_dump(exclude_none=True)).encode("utf-8")

        request = urllib.request.Request(
            service_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw_body = response.read().decode("utf-8")

        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError("RAG service response must be a JSON object.")

        parsed = RAGResponse.model_validate(payload)
        return parsed.model_dump()

    except urllib.error.HTTPError as exc:
        logger.warning(
            "RAG service returned HTTP error (%s); returning abstention.",
            exc.code,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.warning(
            "RAG service request failed (%s); returning abstention.",
            type(exc).__name__,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        logger.warning(
            "RAG service response or request was invalid (%s); returning abstention.",
            type(exc).__name__,
        )

    return _fallback_generate(question, context_documents)
