"""Configuration and defaults for the RAG / LLM generation module."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional in minimal environments
    load_dotenv = None

# ml/rag/config.py -> repository root is two levels up
ROOT = Path(__file__).resolve().parents[2]

if load_dotenv is not None:
    load_dotenv(ROOT / ".env", override=False)

DEFAULT_DEV_QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "dev_set.jsonl"
DEFAULT_TEST_QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "test_set.jsonl"
EXPERIMENTS_DIR = ROOT / "experiments" / "rag"

PRIMARY_MODEL = os.getenv("LLM_PRIMARY_MODEL", "openai/gpt-oss-20b")
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-oss-120b")

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class ProviderConfig:
    """Resolved OpenAI-compatible provider configuration (never serialized with secrets)."""

    provider: str
    base_url: str
    api_key: str


def resolve_provider_config(
    base_url: str | None = None,
    api_key: str | None = None,
) -> ProviderConfig:
    """Resolve API base URL and key from explicit arguments or environment variables."""
    explicit_url = (base_url or os.getenv("LLM_BASE_URL", "")).strip().rstrip("/")
    llm_key = (api_key or os.getenv("LLM_API_KEY", "")).strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()

    if llm_key:
        resolved_key = llm_key
        if explicit_url:
            provider = _infer_provider_name(explicit_url)
            resolved_url = explicit_url
        elif groq_key == llm_key:
            provider, resolved_url = "groq", GROQ_BASE_URL
        elif openrouter_key == llm_key:
            provider, resolved_url = "openrouter", OPENROUTER_BASE_URL
        else:
            provider, resolved_url = "groq", GROQ_BASE_URL
        return ProviderConfig(provider=provider, base_url=resolved_url, api_key=resolved_key)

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
        resolved_url = explicit_url or GROQ_BASE_URL
        return ProviderConfig(
            provider=_infer_provider_name(resolved_url),
            base_url=resolved_url,
            api_key=openai_key,
        )

    resolved_url = explicit_url or GROQ_BASE_URL
    return ProviderConfig(
        provider=_infer_provider_name(resolved_url),
        base_url=resolved_url,
        api_key="",
    )


def _infer_provider_name(base_url: str) -> str:
    lowered = base_url.lower()
    if "groq.com" in lowered:
        return "groq"
    if "openrouter.ai" in lowered:
        return "openrouter"
    if "localhost" in lowered or "127.0.0.1" in lowered:
        return "local"
    return "openai_compatible"
