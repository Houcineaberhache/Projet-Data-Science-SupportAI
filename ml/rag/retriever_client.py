
"""HTTP and in-process retriever client for connecting ml/rag to ml/retrieval."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from .config import (
    DEFAULT_RETRIEVAL_TIMEOUT_SECONDS,
    DEFAULT_RETRIEVAL_TOP_K,
    resolve_retrieval_service_url,
)

logger = logging.getLogger(__name__)

RetrievalMode = Literal["hybrid", "dense", "bm25"]
RetrievalLanguage = Literal["auto", "fr", "en"]

MAX_TOP_K = 20
MAX_QUERY_LENGTH = 1000


class RetrieverClientError(RuntimeError):
    """Raised when retrieval fails or returns an invalid payload."""


class RetrievedDocument(BaseModel):
    """Document returned by the retrieval service."""

    model_config = ConfigDict(extra="ignore")

    doc_name: str = Field(..., min_length=1)
    snippet: str = Field(..., min_length=1)
    score: float
    raw_score: float | None = None
    similarity: float | None = Field(default=None, ge=-1.0, le=1.0)
    rank: int | None = None
    chunk_id: str | None = None
    doc_id: str | None = None
    title: str | None = None
    section: str | None = None
    page: int | None = None
    language: str | None = None
    doc_type: str | None = None
    citation_label: str | None = None

    @field_validator("doc_name", "snippet")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty.")
        return cleaned


class RetrievalResult(BaseModel):
    """Structured output returned by a retriever call."""

    model_config = ConfigDict(extra="ignore")

    query: str
    mode: RetrievalMode = "hybrid"
    language_used: RetrievalLanguage = "auto"
    latency_ms: float = Field(default=0.0, ge=0.0)
    results: list[RetrievedDocument] = Field(default_factory=list)


@runtime_checkable
class BaseRetriever(Protocol):
    """Protocol implemented by HTTP and in-process retrievers."""

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
    ) -> RetrievalResult:
        """Retrieve relevant documents for a customer query."""


def _validate_retrieval_arguments(
    query: str,
    top_k: int,
    language: RetrievalLanguage,
    mode: RetrievalMode | None,
) -> str:
    """Validate and normalize common retrieval arguments."""

    if not isinstance(query, str):
        raise ValueError("Retrieval query must be a string.")

    cleaned_query = query.strip()

    if not cleaned_query:
        raise ValueError("Retrieval query cannot be empty.")

    if not isinstance(top_k, int) or isinstance(top_k, bool):
        raise ValueError("top_k must be an integer.")

    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(
            f"top_k must be between 1 and {MAX_TOP_K}."
        )

    if language not in ("auto", "fr", "en"):
        raise ValueError("language must be 'auto', 'fr' or 'en'.")

    if mode is not None and mode not in ("hybrid", "dense", "bm25"):
        raise ValueError("mode must be 'hybrid', 'dense' or 'bm25'.")

    if len(cleaned_query) > MAX_QUERY_LENGTH:
        raise ValueError(
            f"Retrieval query cannot exceed {MAX_QUERY_LENGTH} characters."
        )

    return cleaned_query



def _validate_filters(
    filters: Mapping[str, str | list[str]] | None,
) -> dict[str, str | list[str]] | None:
    """Validate and copy retrieval filters before sending them to the service."""

    if filters is None:
        return None

    if not isinstance(filters, Mapping):
        raise ValueError("filters must be a mapping.")

    normalized: dict[str, str | list[str]] = {}
    for key, value in filters.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Filter names must be non-empty strings.")

        if isinstance(value, str):
            normalized[key] = value
        elif isinstance(value, list) and all(
            isinstance(item, str) for item in value
        ):
            normalized[key] = value
        else:
            raise ValueError(
                "Filter values must be strings or lists of strings."
            )

    return normalized


def normalize_retrieve_url(url: str) -> str:
    """Ensure the retrieval URL targets the /retrieve endpoint."""

    if not isinstance(url, str):
        raise RetrieverClientError(
            "Retrieval service URL must be a string."
        )

    cleaned = url.strip().rstrip("/")

    if not cleaned:
        raise RetrieverClientError(
            "Retrieval service URL cannot be empty."
        )

    parsed = urlparse(cleaned)

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise RetrieverClientError(
            "Retrieval service URL must be a valid HTTP or HTTPS URL."
        )

    if parsed.path in ("", "/"):
        parsed = parsed._replace(path="/retrieve")
        return urlunparse(parsed)

    return cleaned


def _health_url_from_retrieve_url(retrieve_url: str) -> str:
    """Derive the /health URL from a retrieval endpoint URL."""

    parsed = urlparse(retrieve_url)
    path = parsed.path.rstrip("/")

    if path.endswith("/retrieve"):
        base_path = path[: -len("/retrieve")]
    else:
        base_path = path

    health_path = f"{base_path}/health" if base_path else "/health"

    return urlunparse(parsed._replace(path=health_path))


def coerce_retrieved_documents(
    documents: Sequence[RetrievedDocument | Mapping[str, Any] | Any],
) -> list[RetrievedDocument]:
    """Normalize dictionaries and model objects into RetrievedDocument instances."""

    if isinstance(documents, (str, bytes)) or not isinstance(documents, Sequence):
        raise RetrieverClientError(
            "Retrieved documents must be provided as a sequence."
        )

    normalized: list[RetrievedDocument] = []

    for doc in documents:
        if isinstance(doc, RetrievedDocument):
            normalized.append(doc)
            continue

        try:
            if isinstance(doc, Mapping):
                normalized.append(RetrievedDocument.model_validate(doc))
            elif hasattr(doc, "model_dump") and callable(doc.model_dump):
                normalized.append(
                    RetrievedDocument.model_validate(doc.model_dump())
                )
            else:
                normalized.append(
                    RetrievedDocument(
                        doc_name=getattr(doc, "doc_name"),
                        snippet=getattr(doc, "snippet"),
                        score=getattr(doc, "score"),
                        raw_score=getattr(doc, "raw_score", None),
                        similarity=getattr(doc, "similarity", None),
                        rank=getattr(doc, "rank", None),
                        chunk_id=getattr(doc, "chunk_id", None),
                        doc_id=getattr(doc, "doc_id", None),
                        title=getattr(doc, "title", None),
                        section=getattr(doc, "section", None),
                        page=getattr(doc, "page", None),
                        language=getattr(doc, "language", None),
                        doc_type=getattr(doc, "doc_type", None),
                        citation_label=getattr(doc, "citation_label", None),
                    )
                )
        except (ValidationError, AttributeError, TypeError, ValueError) as exc:
            raise RetrieverClientError(
                "Could not normalize a retrieved document."
            ) from exc

    return normalized


class HttpRetrieverClient:
    """HTTP client calling ml/retrieval/api.py (POST /retrieve)."""

    def __init__(
        self,
        service_url: str | None = None,
        timeout_seconds: float = DEFAULT_RETRIEVAL_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        if (
            not isinstance(timeout_seconds, (int, float))
            or isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError(
                "timeout_seconds must be a finite positive number."
            )
        resolved = resolve_retrieval_service_url(service_url)

        self.service_url = normalize_retrieve_url(resolved)
        self.timeout_seconds = timeout_seconds

        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout_seconds
        )

    def close(self) -> None:
        """Close the HTTP client only when owned by this instance."""

        if self._owns_client:
            self._client.close()

    def __enter__(self) -> HttpRetrieverClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def health(self) -> dict[str, Any]:
        """Query GET /health on the retrieval service."""

        url = _health_url_from_retrieve_url(self.service_url)

        try:
            response = self._client.get(
                url,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()

        except httpx.HTTPStatusError as exc:
            raise RetrieverClientError(
                f"Retrieval health check returned HTTP "
                f"{exc.response.status_code}."
            ) from exc

        except httpx.TimeoutException as exc:
            raise RetrieverClientError(
                "Retrieval health check timed out."
            ) from exc

        except httpx.HTTPError as exc:
            raise RetrieverClientError(
                f"Retrieval health check network error: "
                f"{type(exc).__name__}."
            ) from exc

        except ValueError as exc:
            raise RetrieverClientError(
                "Invalid JSON returned by retrieval /health."
            ) from exc

        if not isinstance(data, dict):
            raise RetrieverClientError(
                "Unexpected payload from retrieval /health."
            )

        return data

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
    ) -> RetrievalResult:
        """Retrieve ranked documents from the retrieval service."""

        cleaned_query = _validate_retrieval_arguments(
            query,
            top_k,
            language,
            mode,
        )

        payload: dict[str, Any] = {
            "query": cleaned_query,
            "top_k": top_k,
            "language": language,
        }

        if mode is not None:
            payload["mode"] = mode

        normalized_filters = _validate_filters(filters)
        if normalized_filters is not None:
            payload["filters"] = normalized_filters

        start = time.perf_counter()

        try:
            response = self._client.post(
                self.service_url,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=self.timeout_seconds,
            )

            response.raise_for_status()
            data = response.json()

        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Retrieval service returned HTTP %s.",
                exc.response.status_code,
            )
            raise RetrieverClientError(
                f"Retrieval service returned HTTP "
                f"{exc.response.status_code}."
            ) from exc

        except httpx.TimeoutException as exc:
            raise RetrieverClientError(
                "Retrieval service request timed out."
            ) from exc

        except httpx.HTTPError as exc:
            raise RetrieverClientError(
                f"Retrieval service network error: "
                f"{type(exc).__name__}."
            ) from exc

        except ValueError as exc:
            raise RetrieverClientError(
                "Invalid JSON returned by retrieval service."
            ) from exc

        if not isinstance(data, dict):
            raise RetrieverClientError(
                "Invalid response format: expected a JSON object."
            )

        if not isinstance(data.get("results"), list):
            raise RetrieverClientError(
                "Invalid response format: 'results' must be a list."
            )

        try:
            parsed = RetrievalResult.model_validate(data)

        except ValidationError as exc:
            logger.warning(
                "Retrieval service returned an invalid payload (%s).",
                type(exc).__name__,
            )
            raise RetrieverClientError(
                "Malformed retrieval response payload."
            ) from exc

        measured_ms = round(
            (time.perf_counter() - start) * 1000.0,
            2,
        )

        if parsed.latency_ms <= 0:
            parsed.latency_ms = measured_ms

        return parsed


class LocalRetrieverAdapter:
    """In-process adapter wrapping ml.retrieval.service.RetrievalService."""

    def __init__(self, service: Any) -> None:
        if service is None or not callable(
            getattr(service, "retrieve", None)
        ):
            raise ValueError(
                "service must expose a callable retrieve() method."
            )

        self._service = service

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
    ) -> RetrievalResult:
        """Execute retrieval directly through RetrievalService."""

        cleaned_query = _validate_retrieval_arguments(
            query,
            top_k,
            language,
            mode,
        )

        normalized_filters = _validate_filters(filters)

        start = time.perf_counter()

        try:
            raw = self._service.retrieve(
                cleaned_query,
                top_k=top_k,
                language=language,
                mode=mode,
                filters=normalized_filters,
            )

        except (ValueError, TypeError):
            raise

        except Exception as exc:
            logger.exception("In-process retrieval failed.")
            raise RetrieverClientError(
                "In-process retrieval service failed."
            ) from exc

        if not isinstance(raw, Mapping):
            raise RetrieverClientError(
                "Invalid local retrieval response: expected a mapping."
            )

        try:
            parsed = RetrievalResult.model_validate(raw)

        except ValidationError as exc:
            logger.warning(
                "Local retrieval returned an invalid payload (%s).",
                type(exc).__name__,
            )
            raise RetrieverClientError(
                "Malformed local retrieval response."
            ) from exc

        if parsed.latency_ms <= 0:
            parsed.latency_ms = round(
                (time.perf_counter() - start) * 1000.0,
                2,
            )

        return parsed
