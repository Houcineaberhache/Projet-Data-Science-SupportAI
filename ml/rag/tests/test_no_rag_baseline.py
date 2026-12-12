"""Tests for the no-RAG basic generation service and baseline script."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from ml.rag.api.main import app, get_llm_client
from ml.rag.baseline_no_rag import load_evaluation_questions, main as baseline_main, run_no_rag_baseline
from ml.rag.config import DEFAULT_DEV_QUESTIONS, ProviderConfig
from ml.rag.llm_client import GenerationSettings, LLMClientError, OpenAICompatibleLLMClient
from ml.rag.prompts import NO_RAG_PROMPT_VERSION, build_no_rag_messages, export_prompt_spec


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chat_completion_payload(content: str, model: str, resp_id: str = "chatcmpl-test") -> dict:
    return {
        "id": resp_id,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 25, "completion_tokens": 12, "total_tokens": 37},
    }


def test_prompt_rendering_and_export() -> None:
    messages = build_no_rag_messages("  How many days do I have to return an item?  ")
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "How many days do I have to return an item?" in messages[1]["content"]

    spec = export_prompt_spec()
    assert spec["prompt_version"] == NO_RAG_PROMPT_VERSION
    assert "{question}" in spec["user_template"]


def test_llm_client_primary_success_and_reproducible_payload() -> None:
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(payload)
        return httpx.Response(200, json=_chat_completion_payload("Baseline answer", payload["model"]))

    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="test-key")
    settings = GenerationSettings()
    with OpenAICompatibleLLMClient(provider, settings, http_client=_mock_client(handler)) as client:
        res = client.generate(build_no_rag_messages("Where is my package?"))

    assert res.answer == "Baseline answer"
    assert res.model_used == "openai/gpt-oss-20b"
    assert res.used_fallback is False
    assert res.total_tokens == 37
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["temperature"] == 0.0
    assert captured_payloads[0]["seed"] == 42
    assert captured_payloads[0]["max_tokens"] == 512

def test_llm_client_falls_back_to_120b_on_primary_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_models: list[str] = []

    # Avoid waiting during the unit test.
    monkeypatch.setattr("ml.rag.llm_client.time.sleep", lambda _: None)

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_models.append(payload["model"])

        if payload["model"] == "openai/gpt-oss-20b":
            return httpx.Response(
                429,
                json={"error": {"message": "rate limit"}},
            )

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                "Fallback answer",
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_client(handler),
    ) as client:
        res = client.generate(
            build_no_rag_messages("Can I cancel my order?")
        )

    assert seen_models == [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-20b",
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
    ]
    assert res.used_fallback is True
    assert res.model_used == "openai/gpt-oss-120b"
    assert res.answer == "Fallback answer"


def test_llm_client_retries_429_three_attempts_then_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_count = 0
    waits: list[float] = []

    monkeypatch.setattr("ml.rag.llm_client.time.sleep", waits.append)
    monkeypatch.setattr("ml.rag.llm_client.random.uniform", lambda _a, _b: 0.0)

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(429, text="rate limited")

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )
    settings = GenerationSettings(
        primary_model="openai/test-model",
        fallback_model="openai/test-model",
    )

    with OpenAICompatibleLLMClient(
        provider,
        settings,
        http_client=_mock_client(handler),
    ) as client:
        with pytest.raises(LLMClientError) as exc_info:
            client.generate(build_no_rag_messages("Hello"))

    assert call_count == 3
    assert waits == [2.0, 4.0]
    assert exc_info.value.status_code == 429


def test_llm_client_honors_numeric_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_count = 0
    waits: list[float] = []

    monkeypatch.setattr("ml.rag.llm_client.time.sleep", waits.append)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "7"},
                text="rate limited",
            )
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json=_chat_completion_payload("Recovered answer", payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )
    settings = GenerationSettings(
        primary_model="openai/test-model",
        fallback_model="",
    )

    with OpenAICompatibleLLMClient(
        provider,
        settings,
        http_client=_mock_client(handler),
    ) as client:
        result = client.generate(build_no_rag_messages("Hello"))

    assert result.answer == "Recovered answer"
    assert call_count == 2
    assert waits == [7.0]


def test_llm_client_preserves_fallback_http_error_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        if payload["model"] == "openai/primary":
            return httpx.Response(503, text="primary unavailable")
        return httpx.Response(
            429,
            headers={"Retry-After": "11"},
            text="fallback rate limited",
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )
    settings = GenerationSettings(
        primary_model="openai/primary",
        fallback_model="openai/fallback",
    )

    with OpenAICompatibleLLMClient(
        provider,
        settings,
        http_client=_mock_client(handler),
    ) as client:
        with pytest.raises(LLMClientError) as exc_info:
            client.generate(build_no_rag_messages("Hello"))

    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after_seconds == 11.0

def test_llm_client_raises_when_both_models_fail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="service unavailable")

    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="test-key")
    with OpenAICompatibleLLMClient(provider, http_client=_mock_client(handler)) as client:
        with pytest.raises(LLMClientError, match="Fallback"):
            client.generate(build_no_rag_messages("Hello"))


def test_llm_client_requires_api_key() -> None:
    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="")
    with OpenAICompatibleLLMClient(provider) as client:
        with pytest.raises(LLMClientError, match="Missing LLM API key"):
            client.generate(build_no_rag_messages("Hello"))


def test_run_no_rag_baseline_stores_prompts_settings_and_outputs(tmp_path: Path) -> None:
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        payload = json.loads(request.content.decode("utf-8"))
        # Trigger fallback on question #2 to verify telemetry tracking
        if call_count == 2 and payload["model"] == "openai/gpt-oss-20b":
            return httpx.Response(500, text="temporary error")
        return httpx.Response(
            200,
            json=_chat_completion_payload(f"Answer via {payload['model']}", payload["model"]),
        )

    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="secret-should-not-save")
    settings = GenerationSettings()
    with OpenAICompatibleLLMClient(provider, settings, http_client=_mock_client(handler)) as client:
        result = run_no_rag_baseline(
            questions_path=DEFAULT_DEV_QUESTIONS,
            out_dir=tmp_path,
            settings=settings,
            provider_config=provider,
            llm_client=client,
            limit=3,
        )

    assert (tmp_path / "prompts.json").exists()
    assert (tmp_path / "settings.json").exists()
    assert (tmp_path / "outputs.jsonl").exists()
    assert (tmp_path / "outputs.csv").exists()
    assert (tmp_path / "summary.json").exists()

    prompts_data = json.loads((tmp_path / "prompts.json").read_text(encoding="utf-8"))
    assert prompts_data["prompt_version"] == NO_RAG_PROMPT_VERSION
    assert len(prompts_data["example_messages"]) == 2

    settings_text = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert "secret-should-not-save" not in settings_text
    settings_data = json.loads(settings_text)
    assert settings_data["primary_model"] == "openai/gpt-oss-20b"
    assert settings_data["fallback_model"] == "openai/gpt-oss-120b"
    assert settings_data["seed"] == 42
    assert settings_data["temperature"] == 0.0
    assert settings_data["num_questions"] == 3

    jsonl_rows = [
        json.loads(line)
        for line in (tmp_path / "outputs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(jsonl_rows) == 3
    assert jsonl_rows[0]["model_used"] == "openai/gpt-oss-20b"
    assert jsonl_rows[1]["model_used"] == "openai/gpt-oss-120b"
    assert jsonl_rows[1]["used_fallback"] is True

    with open(tmp_path / "outputs.csv", encoding="utf-8", newline="") as f:
        csv_rows = list(csv.DictReader(f))
    assert len(csv_rows) == 3

    assert result["summary"]["succeeded"] == 3
    assert result["summary"]["primary_model_count"] == 2
    assert result["summary"]["fallback_model_count"] == 1


def test_dry_run_cli_without_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LLM_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    exit_code = baseline_main(
        [
            "--questions",
            str(DEFAULT_DEV_QUESTIONS),
            "--out-dir",
            str(tmp_path),
            "--limit",
            "2",
            "--dry-run",
        ]
    )
    assert exit_code == 0
    settings_data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert settings_data["dry_run"] is True
    assert settings_data["num_questions"] == 2
    assert len(load_evaluation_questions(DEFAULT_DEV_QUESTIONS, limit=2)) == 2


def test_fastapi_generate_matches_backend_rag_contract() -> None:
    # Mirrors backend/schemas/rag.py::RAGResponse
    class BackendSourceDocument(BaseModel):
        doc_name: str
        snippet: str
        score: float

    class BackendRAGResponse(BaseModel):
        answer: str
        is_abstained: bool = False
        sources: list[BackendSourceDocument] = Field(default_factory=list)

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_chat_completion_payload("Zero-context reply", payload["model"]))

    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="test-key")
    mock_llm = OpenAICompatibleLLMClient(provider, http_client=_mock_client(handler))
    app.dependency_overrides[get_llm_client] = lambda: mock_llm
    try:
        client = TestClient(app)

        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["primary_model"] == "openai/gpt-oss-20b"
        assert health_resp.json()["fallback_model"] == "openai/gpt-oss-120b"

        gen_resp = client.post(
            "/generate",
            json={
                "question": "Can I return my laptop?",
                "context_documents": [
                    {"doc_name": "POL-01", "snippet": "Returns within 14 days.", "score": 0.91}
                ],
            },
        )
        assert gen_resp.status_code == 200
        data = gen_resp.json()
        parsed = BackendRAGResponse(**data)
        assert parsed.answer == "Zero-context reply"
        assert parsed.is_abstained is False
        assert parsed.sources == []
        assert data["mode"] == "no_rag"
        assert data["model_used"] == "openai/gpt-oss-20b"
    finally:
        app.dependency_overrides.clear()
        mock_llm.close()


def test_fastapi_generate_detects_abstention_with_curly_apostrophes() -> None:
    curly_en_reply = (
        "I\u2019m sorry, but I don\u2019t have access to NovaShop\u2019s return policy details. "
        "I can\u2019t confirm the exact number of days you have to send a product back."
    )
    french_reply = (
        "Je ne dispose pas des informations précises concernant la politique de retour de NovaShop."
    )
    replies = iter([curly_en_reply, french_reply])

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_chat_completion_payload(next(replies), payload["model"]))

    provider = ProviderConfig(provider="groq", base_url="https://api.groq.com/openai/v1", api_key="test-key")
    mock_llm = OpenAICompatibleLLMClient(provider, http_client=_mock_client(handler))
    app.dependency_overrides[get_llm_client] = lambda: mock_llm
    try:
        client = TestClient(app)
        resp_en = client.post("/generate", json={"question": "How many days do I have to send a product back?"})
        assert resp_en.status_code == 200
        assert resp_en.json()["is_abstained"] is True

        resp_fr = client.post("/generate", json={"question": "Combien de jours ai-je pour renvoyer un article ?"})
        assert resp_fr.status_code == 200
        assert resp_fr.json()["is_abstained"] is True
    finally:
        app.dependency_overrides.clear()
        mock_llm.close()
