
"""OpenAI-compatible LLM client with primary/fallback model routing.

Supports OpenAI-compatible chat completion APIs such as Groq and OpenRouter.
Designed for reproducible baseline experiments without RAG.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from pydantic import BaseModel, Field, ConfigDict

from .config import (
    FALLBACK_MODEL,
    PRIMARY_MODEL,
    ProviderConfig,
    resolve_provider_config,
)

logger = logging.getLogger(__name__)


class LLMClientError(RuntimeError):
    """Raised when an LLM completion call fails or returns an invalid payload."""


class GenerationSettings(BaseModel):
    """Generation hyperparameters and model routing configuration."""

    model_config = ConfigDict(extra="forbid")

    primary_model: str = Field(default=PRIMARY_MODEL, min_length=1)
    fallback_model: str = Field(default=FALLBACK_MODEL)

    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    top_p: float = Field(default=1.0, gt=0.0, le=1.0)
    max_tokens: int = Field(default=512, ge=1, le=8192)

    seed: int | None = Field(default=42)
    timeout_seconds: float = Field(default=30.0, gt=0.0)


class GenerationResult(BaseModel):
    """Structured output and telemetry from a generation call."""

    answer: str

    model_used: str
    primary_model: str
    fallback_model: str

    used_fallback: bool = False
    fallback_reason: str | None = None

    latency_ms: float

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None

    response_id: str | None = None
    finish_reason: str | None = None


class OpenAICompatibleLLMClient:
    """Client for OpenAI-compatible chat completion APIs."""

    def __init__(
        self,
        provider_config: ProviderConfig | None = None,
        settings: GenerationSettings | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.provider_config = (
            provider_config or resolve_provider_config()
        )

        self.settings = settings or GenerationSettings()

        self._owns_client = http_client is None

        self._client = http_client or httpx.Client(
            timeout=self.settings.timeout_seconds
        )

    def close(self) -> None:
        """Close the HTTP client only when owned by this instance."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OpenAICompatibleLLMClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _validate_messages(
        messages: list[dict[str, str]],
    ) -> None:
        """Validate chat messages before sending them to the API."""

        if not isinstance(messages, list) or not messages:
            raise LLMClientError(
                "Messages must be a non-empty list."
            )

        allowed_roles = {
            "system",
            "user",
            "assistant",
            "developer",
            "tool",
        }

        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise LLMClientError(
                    f"Message {index} must be a dictionary."
                )

            role = message.get("role")
            content = message.get("content")

            if role not in allowed_roles:
                raise LLMClientError(
                    f"Invalid role in message {index}: {role!r}"
                )

            if not isinstance(content, str):
                raise LLMClientError(
                    f"Message {index} content must be a string."
                )

            if not content.strip():
                raise LLMClientError(
                    f"Message {index} content cannot be empty."
                )

    def _call_model(
        self,
        model: str,
        messages: list[dict[str, str]],
        settings: GenerationSettings,
    ) -> dict[str, Any]:
        """Execute a single completion request."""

        if not self.provider_config.api_key:
            raise LLMClientError(
                "Missing LLM API key. Set GROQ_API_KEY, "
                "OPENROUTER_API_KEY, or LLM_API_KEY."
            )

        base_url = self.provider_config.base_url.rstrip("/")
        url = f"{base_url}/chat/completions"

        headers = {
            "Authorization": (
                f"Bearer {self.provider_config.api_key}"
            ),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": settings.temperature,
            "top_p": settings.top_p,
            "max_tokens": settings.max_tokens,
        }

        if settings.seed is not None:
            payload["seed"] = settings.seed

        try:
            response = self._client.post(
                url,
                headers=headers,
                json=payload,
                timeout=settings.timeout_seconds,
            )

            response.raise_for_status()
            data = response.json()

        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code

            # Avoid exposing potentially sensitive provider response bodies.
            raise LLMClientError(
                f"HTTP {status_code} returned for model {model}."
            ) from exc

        except httpx.TimeoutException as exc:
            raise LLMClientError(
                f"Timeout while requesting model {model}."
            ) from exc

        except httpx.HTTPError as exc:
            raise LLMClientError(
                f"Network request failed for model {model}: "
                f"{type(exc).__name__}"
            ) from exc

        except ValueError as exc:
            raise LLMClientError(
                f"Invalid JSON response from model {model}."
            ) from exc

        if not isinstance(data, dict):
            raise LLMClientError(
                f"Invalid API response format from model {model}."
            )

        choices = data.get("choices")

        if not isinstance(choices, list) or not choices:
            raise LLMClientError(
                f"Empty choices returned for model {model}."
            )

        choice = choices[0]

        if not isinstance(choice, dict):
            raise LLMClientError(
                f"Invalid choice format returned by model {model}."
            )

        message = choice.get("message")

        if not isinstance(message, dict):
            raise LLMClientError(
                f"Missing message in response from model {model}."
            )

        content = message.get("content")

        if not isinstance(content, str) or not content.strip():
            raise LLMClientError(
                f"Empty or invalid answer content from model {model}."
            )

        return data

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings | None = None,
    ) -> GenerationResult:
        """Generate a completion using primary model with automatic fallback."""

        cfg = settings or self.settings

        self._validate_messages(messages)

        start = time.perf_counter()

        used_fallback = False
        fallback_reason: str | None = None

        model_used = cfg.primary_model

        try:
            raw = self._call_model(
                cfg.primary_model,
                messages,
                cfg,
            )

        except LLMClientError as primary_exc:

            # Do not retry the same model.
            if (
                not cfg.fallback_model
                or cfg.fallback_model == cfg.primary_model
            ):
                raise

            used_fallback = True
            fallback_reason = str(primary_exc)
            model_used = cfg.fallback_model

            logger.warning(
                "Primary model %s failed (%s). "
                "Switching to fallback model %s.",
                cfg.primary_model,
                fallback_reason,
                cfg.fallback_model,
            )

            try:
                raw = self._call_model(
                    cfg.fallback_model,
                    messages,
                    cfg,
                )

            except LLMClientError as fallback_exc:
                raise LLMClientError(
                    f"Primary model ({cfg.primary_model}) failed: "
                    f"{primary_exc}. "
                    f"Fallback model ({cfg.fallback_model}) failed: "
                    f"{fallback_exc}."
                ) from fallback_exc

        latency_ms = round(
            (time.perf_counter() - start) * 1000,
            2,
        )

        choice = raw["choices"][0]
        message = choice["message"]

        usage = raw.get("usage") or {}

        if not isinstance(usage, dict):
            usage = {}

        answer = message["content"].strip()

        return GenerationResult(
            answer=answer,
            model_used=model_used,
            primary_model=cfg.primary_model,
            fallback_model=cfg.fallback_model,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason,
            latency_ms=latency_ms,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
            response_id=raw.get("id"),
            finish_reason=choice.get("finish_reason"),
        )
