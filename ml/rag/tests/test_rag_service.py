from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from ml.rag.api.main import app, get_llm_client, get_retriever_client
from ml.rag.config import ProviderConfig
from ml.rag.llm_client import GenerationSettings, OpenAICompatibleLLMClient
from ml.rag.pipeline import (
    RAGPipeline,
    assemble_context,
    extract_cited_sources,
)
from ml.rag.prompts import RAG_PROMPT_VERSION
from ml.rag.rag_runner import main as rag_runner_main, run_sample_queries
from ml.rag.retriever_client import (
    HttpRetrieverClient,
    LocalRetrieverAdapter,
    RetrievalResult,
    RetrievedDocument,
    RetrieverClientError,
    normalize_retrieve_url,
)


_MISSING = object()


@contextmanager
def _dependency_overrides(overrides: dict) -> Iterator[None]:
    """
    Temporarily apply FastAPI dependency overrides.

    Only the dependencies modified by this context manager are restored.
    Existing overrides for other dependencies remain untouched.
    """
    previous = {
        dependency: app.dependency_overrides.get(dependency, _MISSING)
        for dependency in overrides
    }

    app.dependency_overrides.update(overrides)

    try:
        yield
    finally:
        for dependency, previous_value in previous.items():
            if previous_value is _MISSING:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = previous_value


def _mock_http_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chat_completion_payload(content: str, model: str) -> dict:
    return {
        "id": "chatcmpl-e2e-test",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 110,
            "completion_tokens": 25,
            "total_tokens": 135,
        },
    }


def _sample_retrieval_payload(query: str) -> dict:
    return {
        "query": query,
        "mode": "hybrid",
        "language_used": "en",
        "latency_ms": 14.5,
        "results": [
            {
                "doc_name": (
                    "FAQ-04 · Frequently Asked Questions — Returns and refunds"
                ),
                "snippet": (
                    "You have 14 calendar days from receipt of the parcel "
                    "to return a product."
                ),
                "score": 0.9495,
                "raw_score": 0.06226,
                "similarity": 0.875742,
                "rank": 1,
                "chunk_id": "FAQ-04:en:faq:c1",
                "doc_id": "FAQ-04",
                "title": "Frequently Asked Questions — Returns and refunds",
                "section": "How long do I have to return a product?",
                "page": None,
                "language": "en",
                "doc_type": "faq",
            },
            {
                "doc_name": (
                    "FAQ-02 · Frequently Asked Questions — Shipping and delivery"
                ),
                "snippet": "Standard delivery takes 2 to 4 business days.",
                "score": 0.5123,
                "raw_score": 0.0336,
                "similarity": 0.8312,
                "rank": 2,
                "chunk_id": "FAQ-02:en:faq:c1",
                "doc_id": "FAQ-02",
                "title": "Frequently Asked Questions — Shipping and delivery",
                "section": "What are the delivery times?",
                "page": None,
                "language": "en",
                "doc_type": "faq",
            },
        ],
    }


def test_retriever_client_posts_query_and_parses_results() -> None:
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={"status": "ok", "default_mode": "hybrid"},
            )

        payload = json.loads(request.content.decode("utf-8"))
        captured.append({"url": str(request.url), "payload": payload})

        return httpx.Response(
            200,
            json=_sample_retrieval_payload(payload["query"]),
        )

    assert (
        normalize_retrieve_url("http://127.0.0.1:8003")
        == "http://127.0.0.1:8003/retrieve"
    )

    with HttpRetrieverClient(
        service_url="http://127.0.0.1:8003",
        http_client=_mock_http_client(handler),
    ) as retriever:
        health = retriever.health()
        assert health["status"] == "ok"

        result = retriever.retrieve(
            "How many days to return?",
            top_k=3,
            language="en",
            mode="hybrid",
            filters={"doc_type": ["faq", "policy"]},
        )

    assert captured[0]["url"] == "http://127.0.0.1:8003/retrieve"
    assert captured[0]["payload"]["top_k"] == 3
    assert captured[0]["payload"]["filters"] == {
        "doc_type": ["faq", "policy"]
    }

    assert result.mode == "hybrid"
    assert result.language_used == "en"
    assert len(result.results) == 2
    assert result.results[0].doc_id == "FAQ-04"
    assert result.results[0].score == pytest.approx(0.9495)
    assert result.results[0].raw_score == pytest.approx(0.06226)
    assert result.results[0].similarity == pytest.approx(0.875742)
    assert (
        result.results[0].section
        == "How long do I have to return a product?"
    )


def test_retriever_client_handles_errors_and_invalid_payloads() -> None:
    def fail_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    def fail_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def fail_bad_shape(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    with HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(fail_503),
    ) as retriever:
        with pytest.raises(RetrieverClientError, match="HTTP 503"):
            retriever.retrieve("returns")

    with HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(fail_timeout),
    ) as retriever:
        with pytest.raises(RetrieverClientError, match="timed out"):
            retriever.retrieve("returns")

    with HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(fail_bad_shape),
    ) as retriever:
        with pytest.raises(
            RetrieverClientError,
            match="Invalid response format",
        ):
            retriever.retrieve("returns")


def test_local_retriever_adapter_wraps_in_process_service() -> None:
    class FakeLocalService:
        def retrieve(
            self,
            query,
            top_k=3,
            language="auto",
            mode=None,
            filters=None,
        ):
            return _sample_retrieval_payload(query)

    adapter = LocalRetrieverAdapter(FakeLocalService())
    result = adapter.retrieve("return window", top_k=2)

    assert isinstance(result, RetrievalResult)
    assert len(result.results) == 2
    assert result.results[0].doc_id == "FAQ-04"


def test_assemble_context_deduplicates_orders_and_enforces_budget() -> None:
    docs = [
        {
            "doc_name": "FAQ-02 · Shipping",
            "doc_id": "FAQ-02",
            "chunk_id": "c2",
            "rank": 2,
            "score": 0.4,
            "snippet": "Delivery takes 2 to 4 business days.",
        },
        {
            "doc_name": "FAQ-04 · Returns",
            "doc_id": "FAQ-04",
            "chunk_id": "c1",
            "section": "Return window",
            "rank": 1,
            "score": 0.9,
            "snippet": "You have 14 calendar days to return a product.",
        },
        {
            "doc_name": "FAQ-04 · Returns",
            "doc_id": "FAQ-04",
            "chunk_id": "c1",
            "rank": 3,
            "score": 0.8,
            "snippet": "You have 14 calendar days to return a product.",
        },
        {
            "doc_name": "POL-01 · Policy",
            "doc_id": "POL-01",
            "chunk_id": "c4",
            "rank": 4,
            "score": 0.3,
            "snippet": "A" * 200,
        },
    ]

    assembled = assemble_context(
        "How long do I have to return?",
        docs,
        max_chunks=3,
        max_context_chars=120,
    )

    assert len(assembled.documents) == 2
    assert assembled.documents[0].doc_id == "FAQ-04"
    assert assembled.documents[1].doc_id == "FAQ-02"
    assert (
        assembled.documents[0].citation_label
        == "FAQ-04 · Returns — Return window"
    )
    assert assembled.truncated is True
    assert "<retrieved_evidence>" in assembled.messages[1]["content"]

    # Oversized single snippet is clipped rather than dropped.
    clipped = assemble_context(
        "Long doc?",
        [{"doc_name": "POL-09", "score": 0.5, "snippet": "X" * 120}],
        max_context_chars=60,
    )

    assert len(clipped.documents) == 1
    assert len(clipped.documents[0].snippet) == 60
    assert clipped.documents[0].snippet.endswith("...")
    assert clipped.truncated is True


def test_extract_cited_sources_matches_and_filters_fabricated_ids() -> None:
    docs = [
        RetrievedDocument(
            doc_name="FAQ-01 · General",
            doc_id="FAQ-01",
            snippet="General info.",
            score=0.5,
            citation_label="FAQ-01 · General",
        ),
        RetrievedDocument(
            doc_name="FAQ-10 · Warranty",
            doc_id="FAQ-10",
            snippet="12-month warranty.",
            score=0.8,
            citation_label="FAQ-10 · Warranty",
        ),
        RetrievedDocument(
            doc_name="POL-02 · Refunds",
            snippet="Refunds within 5 business days.",
            score=0.7,
            citation_label="POL-02 · Refunds",
        ),
    ]

    cited, ids = extract_cited_sources(
        (
            "Warranty is 12 months [FAQ-10], refunds take 5 business "
            "days [POL-02], ignore [FAKE-99]."
        ),
        docs,
    )

    assert [doc.doc_name for doc in cited] == [
        "FAQ-10 · Warranty",
        "POL-02 · Refunds",
    ]
    assert ids == ["FAQ-10", "POL-02 · Refunds"]


def test_rag_pipeline_end_to_end_grounded_with_sources_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ml.rag.llm_client.time.sleep", lambda _: None)

    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json=_sample_retrieval_payload(payload["query"]),
        )

    seen_models: list[str] = []
    completeness_calls = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal completeness_calls

        payload = json.loads(request.content.decode("utf-8"))
        seen_models.append(payload["model"])

        messages = payload.get("messages", [])
        is_completeness_check = any(
            "strict completeness checker"
            in str(message.get("content", "")).lower()
            for message in messages
        )

        if is_completeness_check:
            completeness_calls += 1
            content = json.dumps({
                "status": "complete",
                "explanation": "The answer includes the relevant return deadline.",
                "missing_elements": [],
            })
        else:
            content = (
                "You have 14 calendar days to return a product [FAQ-04]."
            )

        return httpx.Response(
            200,
            json=_chat_completion_payload(content, payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(retrieval_handler),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            GenerationSettings(),
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        pipeline = RAGPipeline(
            retriever=retriever,
            llm_client=llm,
        )

        result = pipeline.run(
            "How many calendar days do I have to return a product?",
            top_k=3,
        )
    assert result.mode == "rag"
    assert result.prompt_version == RAG_PROMPT_VERSION
    assert result.is_abstained is False
    assert result.retrieved_count == 2
    assert result.cited_doc_ids == ["FAQ-04"]
    assert len(result.sources) == 1
    assert result.sources[0].doc_id == "FAQ-04"
    assert result.total_tokens == 135

    # Aucun CompletenessChecker n'est injecté dans ce test.
    assert completeness_calls == 0
    assert len(seen_models) >= 1
    assert result.used_fallback is False


def test_rag_pipeline_abstains_on_empty_retrieval_without_sources() -> None:
    def empty_retrieval(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "query": "Where is ORD-8472?",
                "mode": "hybrid",
                "language_used": "en",
                "latency_ms": 5.0,
                "results": [],
            },
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        assert (
            "NO_RETRIEVED_EVIDENCE"
            in payload["messages"][1]["content"]
        )

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                (
                    "I do not have enough information in the provided "
                    "NovaShop documents to confirm this."
                ),
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(empty_retrieval),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        pipeline = RAGPipeline(
            retriever=retriever,
            llm_client=llm,
        )
        result = pipeline.run("Where is my order ORD-8472?")

    assert result.is_abstained is True
    assert result.sources == []
    assert result.cited_doc_ids == []
    assert result.retrieved_count == 0


def test_rag_pipeline_abstains_when_llm_returns_no_citation() -> None:
    """
    A positive LLM answer without a recognized citation must not be
    returned as a grounded answer.
    """

    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json=_sample_retrieval_payload(payload["query"]),
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        content = "Returns are accepted within 14 calendar days."

        return httpx.Response(
            200,
            json=_chat_completion_payload(content, payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(retrieval_handler),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            GenerationSettings(),
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        pipeline = RAGPipeline(
            retriever=retriever,
            llm_client=llm,
        )

        result = pipeline.run(
            "How many days do I have to return a product?",
            top_k=3,
        )

    assert result.is_abstained is True
    assert result.answer == (
        "I cannot provide a reliable answer based on the available sources."
    )
    assert result.sources == []
    assert result.cited_doc_ids == []
    assert result.retrieved_count == 2

def test_fastapi_rag_endpoint_end_to_end_and_backend_contract() -> None:
    class BackendSourceDocument(BaseModel):
        doc_name: str
        snippet: str
        score: float

    class BackendRAGResponse(BaseModel):
        answer: str
        is_abstained: bool = False
        sources: list[BackendSourceDocument] = Field(
            default_factory=list
        )

    retrieval_calls = 0

    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        nonlocal retrieval_calls
        retrieval_calls += 1

        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json=_sample_retrieval_payload(payload["query"]),
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        messages = payload.get("messages", [])

        is_completeness_check = any(
            "strict completeness checker"
            in str(message.get("content", "")).lower()
            for message in messages
        )

        if is_completeness_check:
            content = json.dumps({
                "status": "complete",
                "explanation": "The answer includes the relevant return deadline.",
                "missing_elements": [],
            })
        else:
            content = (
                "You have 14 calendar days to return a product [FAQ-04]."
            )

        return httpx.Response(
            200,
            json=_chat_completion_payload(content, payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    mock_llm = OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_http_client(llm_handler),
    )

    mock_retriever = HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(retrieval_handler),
    )

    overrides = {
        get_llm_client: lambda: mock_llm,
        get_retriever_client: lambda: mock_retriever,
    }

    try:
        with _dependency_overrides(overrides):
            client = TestClient(app)

            health_resp = client.get("/health")
            assert health_resp.status_code == 200
            assert health_resp.json()["modes"] == ["no_rag", "rag"]
            assert (
                health_resp.json()["rag_prompt_version"]
                == RAG_PROMPT_VERSION
            )

            response = client.post(
                "/rag",
                json={
                    "question": "What is the return window?",
                    "top_k": 3,
                },
            )

            assert response.status_code == 200

            data = response.json()
            parsed = BackendRAGResponse(**data)

            assert parsed.is_abstained is False
            assert "14 calendar days" in parsed.answer
            assert len(parsed.sources) == 1
            assert parsed.sources[0].doc_name.startswith("FAQ-04")
            assert data["mode"] == "rag"
            assert data["retrieved_count"] == 2
            assert retrieval_calls == 1

            response_provided = client.post(
                "/rag",
                json={
                    "question": "What is the return window?",
                    "context_documents": [
                        {
                            "doc_name": "FAQ-04 · Returns",
                            "snippet": (
                                "Returns accepted within 14 calendar days."
                            ),
                            "score": 0.91,
                        }
                    ],
                },
            )

            assert response_provided.status_code == 200
            assert (
                response_provided.json()["retrieval_mode"]
                == "provided"
            )
            assert len(response_provided.json()["sources"]) == 1
            assert retrieval_calls == 1

    finally:
        mock_retriever.close()
        mock_llm.close()


def test_fastapi_rag_endpoint_validation_and_error_handling() -> None:
    def failing_retrieval(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    def ok_llm(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                "Ok",
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    mock_llm = OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_http_client(ok_llm),
    )
    mock_retriever = HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(failing_retrieval),
    )

    overrides = {
        get_llm_client: lambda: mock_llm,
        get_retriever_client: lambda: mock_retriever,
    }

    try:
        with _dependency_overrides(overrides):
            client = TestClient(app)

            assert (
                client.post("/rag", json={"question": "   "}).status_code
                == 422
            )
            assert (
                client.post(
                    "/rag",
                    json={"question": "Hi", "top_k": 50},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/rag",
                    json={
                        "question": "Hi",
                        "prompt_version": "rag_v999",
                    },
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/rag",
                    json={"question": "Return policy?"},
                ).status_code
                == 503
            )

    finally:
        mock_retriever.close()
        mock_llm.close()


def test_rag_runner_sample_queries_and_dry_run_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json=_sample_retrieval_payload(payload["query"]),
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                (
                    "Returns are accepted within 14 calendar days "
                    "[FAQ-04]."
                ),
                payload["model"],
            ),
        )

    live_dir = tmp_path / "mocked_run"

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="secret-e2e-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(retrieval_handler),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            GenerationSettings(),
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        result = run_sample_queries(
            queries=[
                {
                    "qid": "Q1",
                    "language": "en",
                    "question": "How many days to return?",
                }
            ],
            out_dir=live_dir,
            provider_config=provider,
            retriever=retriever,
            llm_client=llm,
        )

    assert result["summary"]["succeeded"] == 1
    assert result["summary"]["answered_with_sources"] == 1

    settings_content = (
        live_dir / "settings.json"
    ).read_text(encoding="utf-8")

    assert "secret-e2e-key" not in settings_content

    # Dry-run CLI without an API key.
    for variable in (
        "LLM_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)

    dry_dir = tmp_path / "dry_run"

    exit_code = rag_runner_main(
        ["--out-dir", str(dry_dir), "--dry-run"]
    )

    assert exit_code == 0

    summary = json.loads(
        (dry_dir / "summary.json").read_text(encoding="utf-8")
    )

    assert summary["dry_run"] is True
    assert summary["failed"] == 0
    assert summary["answered_with_sources"] >= 1


def test_rag_pipeline_filters_irrelevant_chunks_below_similarity_threshold() -> None:
    """Out-of-scope queries with similarity < 0.80 must trigger abstention."""

    def low_sim_retrieval(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": "hybrid",
                "language_used": "fr",
                "latency_ms": 12.0,
                "results": [
                    {
                        "doc_name": "FAQ-02 · Livraison",
                        "snippet": "La livraison standard prend 2 à 4 jours ouvrés.",
                        "score": 0.9495,
                        "raw_score": 0.06226,
                        "similarity": 0.778281,
                        "rank": 1,
                        "chunk_id": "FAQ-02:fr:faq:c1",
                        "doc_id": "FAQ-02",
                        "doc_type": "faq",
                    }
                ],
            },
        )

    seen_user_prompts: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_user_prompts.append(payload["messages"][1]["content"])
        if "NO_RETRIEVED_EVIDENCE" in payload["messages"][1]["content"]:
            return httpx.Response(
                200,
                json=_chat_completion_payload(
                    "Je ne sais pas répondre à cette question à partir des documents NovaShop.",
                    payload["model"],
                ),
            )
        return httpx.Response(
            200,
            json=_chat_completion_payload(
                "Livraison en 2 à 4 jours ouvrés [FAQ-02].",
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(low_sim_retrieval),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        pipeline = RAGPipeline(retriever=retriever, llm_client=llm)
        abstained = pipeline.run("Quelle est la distance entre la Terre et Mars ?")

        assert abstained.is_abstained is True
        assert abstained.sources == []
        assert abstained.retrieved_count == 1
        assert abstained.filtered_out_count == 1
        assert abstained.min_similarity_threshold == pytest.approx(0.80)
        assert abstained.max_similarity == pytest.approx(0.778281)
        assert "NO_RETRIEVED_EVIDENCE" in seen_user_prompts[0]

        # Disabling threshold keeps the chunk.
        unfiltered = pipeline.run(
            "Quelle est la distance entre la Terre et Mars ?",
            min_similarity=None,
        )
        assert unfiltered.filtered_out_count == 0
        assert unfiltered.min_similarity_threshold is None
        assert unfiltered.is_abstained is False
        assert len(unfiltered.sources) == 1


def test_rag_pipeline_supports_dynamic_upload_documents_and_citations() -> None:
    """Uploaded docs (doc_type='upload', doc_id='upload:<name>') are grounded and citable."""

    def upload_retrieval(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": "hybrid",
                "language_used": "fr",
                "latency_ms": 9.5,
                "results": [
                    {
                        "doc_name": "garantie_2027.pdf",
                        "snippet": "La garantie étendue 2027 couvre les pannes matérielles pendant 36 mois.",
                        "score": 0.961,
                        "raw_score": 0.0630,
                        "similarity": 0.887596,
                        "rank": 1,
                        "chunk_id": "upload:garantie_2027.pdf:fr:text:s1:c1",
                        "doc_id": "upload:garantie_2027.pdf",
                        "title": "garantie_2027.pdf",
                        "section": "1. Couverture",
                        "page": None,
                        "language": "fr",
                        "doc_type": "upload",
                    }
                ],
            },
        )

    responses_iter = iter(
        [
            "La garantie étendue 2027 couvre 36 mois [upload:garantie_2027.pdf].",
            "La garantie étendue 2027 couvre 36 mois [garantie_2027.pdf].",
        ]
    )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json=_chat_completion_payload(next(responses_iter), payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(upload_retrieval),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        pipeline = RAGPipeline(retriever=retriever, llm_client=llm)
        r1 = pipeline.run("Quelle est la durée de la garantie étendue 2027 ?")
        r2 = pipeline.run("Quelle est la durée de la garantie étendue 2027 ?")

    for res in (r1, r2):
        assert res.is_abstained is False
        assert len(res.sources) == 1
        assert res.sources[0].doc_name == "garantie_2027.pdf"
        assert res.sources[0].doc_type == "upload"
        assert res.sources[0].similarity == pytest.approx(0.887596)


def test_fastapi_rag_endpoint_similarity_threshold_override_and_health() -> None:
    def low_sim_retrieval(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": "hybrid",
                "language_used": "en",
                "latency_ms": 8.0,
                "results": [
                    {
                        "doc_name": "FAQ-04 · Returns",
                        "snippet": "Returns accepted within 14 calendar days.",
                        "score": 0.91,
                        "raw_score": 0.059,
                        "similarity": 0.79,
                        "rank": 1,
                        "doc_id": "FAQ-04",
                    }
                ],
            },
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        messages = payload.get("messages", [])

        is_completeness_check = any(
            "strict completeness checker"
            in str(message.get("content", "")).lower()
            for message in messages
        )

        if is_completeness_check:
            content = json.dumps({
                "status": "complete",
                "explanation": "The answer includes the relevant return deadline.",
                "missing_elements": [],
            })
        elif (
            len(messages) > 1
            and "NO_RETRIEVED_EVIDENCE"
            in str(messages[1].get("content", ""))
        ):
            content = (
                "I do not have enough information in the provided NovaShop documents."
            )
        else:
            content = (
                "Returns are accepted within 14 calendar days [FAQ-04]."
            )

        return httpx.Response(
            200,
            json=_chat_completion_payload(content, payload["model"]),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    mock_llm = OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_http_client(llm_handler),
    )

    mock_retriever = HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(low_sim_retrieval),
    )

    overrides = {
        get_llm_client: lambda: mock_llm,
        get_retriever_client: lambda: mock_retriever,
    }

    try:
        with _dependency_overrides(overrides):
            client = TestClient(app)

            health = client.get("/health").json()
            assert health["min_similarity_threshold"] == pytest.approx(0.80)

            # Le seuil par défaut filtre le document (similarity=0.79).
            r_default = client.post(
                "/rag",
                json={"question": "Out of scope?"},
            )

            assert r_default.status_code == 200
            assert r_default.json()["is_abstained"] is True
            assert r_default.json()["filtered_out_count"] == 1

            # Le seuil personnalisé autorise le document.
            r_override = client.post(
                "/rag",
                json={
                    "question": "Return policy?",
                    "min_similarity": 0.75,
                },
            )

            assert r_override.status_code == 200
            assert r_override.json()["is_abstained"] is False
            assert r_override.json()["filtered_out_count"] == 0
            assert len(r_override.json()["sources"]) == 1

    finally:
        mock_retriever.close()
        mock_llm.close()