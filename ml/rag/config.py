"""Configuration and defaults for the RAG / LLM generation module."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional in minimal environments
    load_dotenv = None


# ml/rag/config.py -> repository root is two levels up.
ROOT = Path(__file__).resolve().parents[2]

if load_dotenv is not None:
    load_dotenv(ROOT / ".env", override=False)


DEFAULT_DEV_QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "dev_set.jsonl"
DEFAULT_TEST_QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "test_set.jsonl"
EXPERIMENTS_DIR = ROOT / "experiments" / "rag"


def _read_int_env(name: str, default: int, *, minimum: int = 1) -> int:
    """Read and validate a positive integer environment variable."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}.")
    return value


def _read_float_env(
    name: str,
    default: float,
    *,
    minimum_exclusive: float = 0.0,
) -> float:
    """Read and validate a finite positive float environment variable."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number.") from exc
    if not math.isfinite(value) or value <= minimum_exclusive:
        raise ValueError(
            f"{name} must be a finite number greater than {minimum_exclusive}."
        )
    return value


PRIMARY_MODEL = os.getenv("LLM_PRIMARY_MODEL", "openai/gpt-oss-20b").strip()
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-oss-120b").strip()

if not PRIMARY_MODEL:
    raise ValueError("LLM_PRIMARY_MODEL cannot be empty.")

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENAI_BASE_URL = "https://api.openai.com/v1"

DEFAULT_RETRIEVAL_SERVICE_URL = (
    os.getenv("RETRIEVAL_SERVICE_URL", "").strip()
    or "http://127.0.0.1:8003/retrieve"
)
DEFAULT_RETRIEVAL_TOP_K = _read_int_env("RAG_TOP_K", 3)
DEFAULT_RETRIEVAL_TIMEOUT_SECONDS = _read_float_env(
    "RETRIEVAL_TIMEOUT_SECONDS", 10.0
)
DEFAULT_MAX_CONTEXT_CHUNKS = _read_int_env("RAG_MAX_CONTEXT_CHUNKS", 5)
DEFAULT_MAX_CONTEXT_CHARS = _read_int_env("RAG_MAX_CONTEXT_CHARS", 6000)
DEFAULT_RAG_MAX_TOKENS = _read_int_env("RAG_MAX_TOKENS", 1024)

EXPERIMENTAL_MIN_SIMILARITY = 0.80


def resolve_min_similarity(value: float | str | None = None) -> float | None:
    """Resolve the experimental dense cosine similarity threshold.

    Returns ``None`` when explicitly disabled via ``"none"``, ``"off"``, or
    ``"disabled"``. When unset or empty, defaults to ``0.80``.
    """
    if value is None:
        raw = os.getenv("RAG_MIN_SIMILARITY")
        if raw is None or not raw.strip():
            return EXPERIMENTAL_MIN_SIMILARITY
        text = raw.strip()
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return EXPERIMENTAL_MIN_SIMILARITY
    else:
        if isinstance(value, bool):
            raise ValueError("min_similarity cannot be a boolean.")
        try:
            threshold = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("min_similarity must be a number.") from exc
        if not math.isfinite(threshold) or not -1.0 <= threshold <= 1.0:
            raise ValueError(
                "min_similarity must be finite and between -1.0 and 1.0."
            )
        return threshold

    if text.lower() in {"none", "off", "disabled"}:
        return None

    try:
        threshold = float(text)
    except ValueError as exc:
        raise ValueError(
            "RAG_MIN_SIMILARITY must be a number or one of: none, off, disabled."
        ) from exc

    if not math.isfinite(threshold) or not -1.0 <= threshold <= 1.0:
        raise ValueError(
            "RAG_MIN_SIMILARITY must be finite and between -1.0 and 1.0."
        )
    return threshold


DEFAULT_MIN_SIMILARITY: float | None = resolve_min_similarity()


def resolve_retrieval_service_url(service_url: str | None = None) -> str:
    """Resolve the retrieval endpoint URL from an explicit value or environment."""
    if service_url is not None and not isinstance(service_url, str):
        raise ValueError("Retrieval service URL must be a string.")

    raw = (
        service_url
        if service_url is not None
        else os.getenv("RETRIEVAL_SERVICE_URL", "")
    )
    resolved = raw.strip()
    return resolved or DEFAULT_RETRIEVAL_SERVICE_URL


@dataclass(frozen=True)
class ProviderConfig:
    """Resolved OpenAI-compatible provider configuration.

    The API key is excluded from repr output to reduce accidental secret leaks.
    """

    provider: str
    base_url: str
    api_key: str = field(repr=False)


def _infer_provider_name(base_url: str) -> str:
    """Infer a provider label from the URL host, not arbitrary URL substrings."""
    try:
        parsed = urlsplit(base_url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        host = ""

    if host == "groq.com" or host.endswith(".groq.com"):
        return "groq"
    if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        return "openrouter"
    if host in {"localhost", "127.0.0.1", "::1"}:
        return "local"
    return "openai_compatible"


def resolve_provider_config(
    base_url: str | None = None,
    api_key: str | None = None,
) -> ProviderConfig:
    """Resolve API base URL and key from explicit arguments or environment.

    Provider selection priority:
    1. LLM_API_KEY: uses LLM_BASE_URL when provided.
       Without LLM_BASE_URL, defaults to Groq.
    2. GROQ_API_KEY: uses Groq unless LLM_BASE_URL overrides it.
    3. OPENROUTER_API_KEY: uses OpenRouter unless LLM_BASE_URL overrides it.
    4. OPENAI_API_KEY: uses OpenAI unless LLM_BASE_URL overrides it.

    When multiple provider keys are configured, the priority above applies.
    """
    if base_url is not None and not isinstance(base_url, str):
        raise ValueError("LLM base URL must be a string.")
    if api_key is not None and not isinstance(api_key, str):
        raise ValueError("LLM API key must be a string.")

    explicit_url = (
        base_url if base_url is not None else os.getenv("LLM_BASE_URL", "")
    ).strip().rstrip("/")
    llm_key = (api_key if api_key is not None else os.getenv("LLM_API_KEY", "")).strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()

    if llm_key:
        if explicit_url:
            resolved_url = explicit_url
            provider = _infer_provider_name(resolved_url)
        elif llm_key == groq_key and groq_key:
            provider, resolved_url = "groq", GROQ_BASE_URL
        elif llm_key == openrouter_key and openrouter_key:
            provider, resolved_url = "openrouter", OPENROUTER_BASE_URL
        else:
            # LLM_API_KEY is provider-agnostic; Groq is the documented default.
            provider, resolved_url = "groq", GROQ_BASE_URL

        return ProviderConfig(
            provider=provider,
            base_url=resolved_url,
            api_key=llm_key,
        )

    if groq_key:
        resolved_url = explicit_url or GROQ_BASE_URL
        return ProviderConfig(
            provider=_infer_provider_name(resolved_url),
            base_url=resolved_url,
            api_key=groq_key,
        )

    if openrouter_key:
        resolved_url = explicit_url or OPENROUTER_BASE_URL
        return ProviderConfig(
            provider=_infer_provider_name(resolved_url),
            base_url=resolved_url,
            api_key=openrouter_key,
        )

    if openai_key:
        resolved_url = explicit_url or OPENAI_BASE_URL
        return ProviderConfig(
            provider=_infer_provider_name(resolved_url),
            base_url=resolved_url,
            api_key=openai_key,
        )

    # No API key configured: preserve the configured URL but do not invent a key.
    resolved_url = explicit_url or GROQ_BASE_URL
    return ProviderConfig(
        provider=_infer_provider_name(resolved_url),
        base_url=resolved_url,
        api_key="",
    )
