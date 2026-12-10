"""OpenAI-compatible LLM client with primary/fallback model routing.

Supports OpenAI-compatible chat completion APIs such as Groq and OpenRouter.
Designed for reproducible baseline experiments without RAG.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    # An empty fallback_model disables fallback routing.
    fallback_model: str = Field(default=FALLBACK_MODEL)

    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    top_p: float = Field(default=1.0, gt=0.0, le=1.0)
    max_tokens: int = Field(default=512, ge=1, le=8192)

    seed: int | None = Field(default=42)
    timeout_seconds: float = Field(default=30.0, gt=0.0)

    @field_validator("primary_model")
    @classmethod
    def validate_primary_model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("primary_model cannot be empty.")
        return value

    @field_validator("fallback_model")
    @classmethod
    def normalize_fallback_model(cls, value: str) -> str:
        return value.strip()

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0:
            raise ValueError("timeout_seconds must be a finite positive number.")
        return value


class GenerationResult(BaseModel):
    """Structured output and telemetry from a generation call."""

    model_config = ConfigDict(extra="forbid")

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
        self.provider_config = provider_config or resolve_provider_config()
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
    def _validate_messages(messages: list[dict[str, str]]) -> None:
        """Validate chat messages before sending them to the API."""
        if not isinstance(messages, list) or not messages:
            raise LLMClientError("Messages must be a non-empty list.")

        allowed_roles = {"system", "user", "assistant", "developer", "tool"}

        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise LLMClientError(f"Message {index} must be a dictionary.")

            role = message.get("role")
            content = message.get("content")

            if not isinstance(role, str) or role not in allowed_roles:
                raise LLMClientError(f"Invalid role in message {index}.")

            if not isinstance(content, str):
                raise LLMClientError(
                    f"Message {index} content must be a string."
                )

            if not content.strip():
                raise LLMClientError(
                    f"Message {index} content cannot be empty."
                )

            # Keep the outgoing schema deliberately small and predictable.
            if set(message) - {"role", "content"}:
                raise LLMClientError(
                    f"Message {index} contains unsupported fields."
                )

    @staticmethod
    def _optional_non_negative_int(
        value: Any,
        field_name: str,
    ) -> int | None:
        """Validate an optional usage counter returned by the provider."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise LLMClientError(
                f"Invalid {field_name} value in provider response."
            )
        return value

    @staticmethod
    def _optional_string(value: Any, field_name: str) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise LLMClientError(
                f"Invalid {field_name} value in provider response."
            )
        return value

    def _call_model(
        self,
        model: str,
        messages: list[dict[str, str]],
        settings: GenerationSettings,
    ) -> dict[str, Any]:
        """Execute and validate one completion request."""
        base_url = self.provider_config.base_url.rstrip("/")
        if not base_url:
            raise LLMClientError("LLM base URL is not configured.")

        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.provider_config.api_key}",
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
            raise LLMClientError(
                f"HTTP {exc.response.status_code} returned for model {model}."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMClientError(
                f"Timeout while requesting model {model}."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMClientError(
                f"Network request failed for model {model} "
                f"({type(exc).__name__})."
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
            raise LLMClientError(f"Empty choices returned for model {model}.")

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

        # Validate optional metadata here so malformed provider payloads do not
        # leak into GenerationResult or fail later with unrelated exceptions.
        usage = data.get("usage")
        if usage is not None and not isinstance(usage, dict):
            raise LLMClientError("Invalid usage object in provider response.")

        if isinstance(usage, dict):
            for field_name in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
            ):
                self._optional_non_negative_int(
                    usage.get(field_name), field_name
                )

        self._optional_string(data.get("id"), "response id")
        self._optional_string(choice.get("finish_reason"), "finish_reason")

        return data

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings | None = None,
    ) -> GenerationResult:
        """Generate with the primary model and use fallback on failure."""
        cfg = settings or self.settings
        self._validate_messages(messages)

        if not isinstance(self.provider_config.api_key, str) or not (
            self.provider_config.api_key.strip()
        ):
            raise LLMClientError(
                "Missing LLM API key. Configure the provider API key."
            )

        if not isinstance(self.provider_config.base_url, str) or not (
            self.provider_config.base_url.strip()
        ):
            raise LLMClientError("LLM base URL is not configured.")

        start = time.perf_counter()
        used_fallback = False
        fallback_reason: str | None = None
        model_used = cfg.primary_model

        try:
            raw = self._call_model(cfg.primary_model, messages, cfg)
        except LLMClientError as primary_exc:
            if (
                not cfg.fallback_model
                or cfg.fallback_model == cfg.primary_model
            ):
                raise

            used_fallback = True
            # The exception text contains only sanitized status/error details.
            fallback_reason = str(primary_exc)
            model_used = cfg.fallback_model

            logger.warning(
                "Primary model %s failed (%s). Switching to fallback model %s.",
                cfg.primary_model,
                type(primary_exc).__name__,
                cfg.fallback_model,
            )

            try:
                raw = self._call_model(cfg.fallback_model, messages, cfg)
            except LLMClientError as fallback_exc:
                raise LLMClientError(
                    f"Primary model ({cfg.primary_model}) failed: "
                    f"{primary_exc} Fallback model ({cfg.fallback_model}) "
                    f"failed: {fallback_exc}"
                ) from fallback_exc

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        choice = raw["choices"][0]
        message = choice["message"]
        usage = raw.get("usage") or {}

        return GenerationResult(
            answer=message["content"].strip(),
            model_used=model_used,
            primary_model=cfg.primary_model,
            fallback_model=cfg.fallback_model,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason,
            latency_ms=latency_ms,
            prompt_tokens=self._optional_non_negative_int(
                usage.get("prompt_tokens"), "prompt_tokens"
            ),
            completion_tokens=self._optional_non_negative_int(
                usage.get("completion_tokens"), "completion_tokens"
            ),
            total_tokens=self._optional_non_negative_int(
                usage.get("total_tokens"), "total_tokens"
            ),
            response_id=self._optional_string(raw.get("id"), "response id"),
            finish_reason=self._optional_string(
                choice.get("finish_reason"), "finish_reason"
            ),
        )
