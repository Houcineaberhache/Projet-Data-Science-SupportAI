
"""Unit and behavioral tests for document citations, claim attribution, and abstention."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from ml.rag.api.main import app, get_llm_client, get_retriever_client
from ml.rag.citation_abstention import (
    ABSTENTION_MESSAGE,
    ABSTENTION_MESSAGES,
    analyze_citations_and_claims,
    assess_evidence_sufficiency,
    attach_source_ids_to_claims,
    detect_abstention,
    enforce_citations_and_abstention,
    extract_cited_sources,
    find_unmatched_citations,
    get_abstention_message,
    match_document_citation,
    normalize_citation_text,
    split_answer_claims,
)
from ml.rag.config import DEFAULT_RAG_MAX_TOKENS, ProviderConfig
from ml.rag.llm_client import OpenAICompatibleLLMClient
from ml.rag.pipeline import RAGPipeline
from ml.rag.semantic_verifier import (
    SemanticStatus,
    SemanticVerificationResult,
)
from ml.rag.retriever_client import HttpRetrieverClient, RetrievedDocument


_MISSING = object()


@contextmanager
def _dependency_overrides(overrides: dict) -> Iterator[None]:
    """Temporarily override FastAPI dependencies and restore their previous values."""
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


def _mock_http_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> httpx.Client:
    """Create an HTTP client backed by a deterministic mock transport."""
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chat_completion_payload(content: str, model: str) -> dict:
    """Build a minimal OpenAI-compatible completion response."""
    return {
        "id": "chatcmpl-citation-test",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": content,
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 90,
            "completion_tokens": 30,
            "total_tokens": 120,
        },
    }


def _sample_docs() -> list[RetrievedDocument]:
    """Return representative retrieved documents for citation tests."""
    return [
        RetrievedDocument(
            doc_name="POL-01 · Politique de retours et d'échanges",
            doc_id="POL-01",
            section="7. Retours partiels",
            page=2,
            rank=1,
            score=0.96,
            similarity=0.89,
            snippet=(
                "Les frais de retour de 39 MAD "
                "s'appliquent une seule fois par demande."
            ),
            citation_label=(
                "POL-01 · Politique de retours et d'échanges "
                "— 7. Retours partiels (p. 2)"
            ),
        ),
        RetrievedDocument(
            doc_name="POL-02 · Politique de remboursements",
            doc_id="POL-02",
            section="1. Principes généraux",
            page=1,
            rank=2,
            score=0.91,
            similarity=0.86,
            snippet="Le remboursement intervient sous 5 jours ouvrés.",
            citation_label=(
                "POL-02 · Politique de remboursements "
                "— 1. Principes généraux (p. 1)"
            ),
        ),
        RetrievedDocument(
            doc_name="PRO-02 · How to return a product, step by step",
            doc_id=None,
            section="2. Opening the request",
            rank=3,
            score=0.88,
            similarity=0.84,
            snippet="Sign in and click Request a return.",
            citation_label=(
                "PRO-02 · How to return a product, step by step "
                "— 2. Opening the request"
            ),
        ),
    ]


# ---------------------------------------------------------------------------
# Supported queries: normalization, citation matching, claim source IDs
# ---------------------------------------------------------------------------


def test_supported_unicode_hyphens_and_prefixes_match_source_ids() -> None:
    docs = _sample_docs()

    assert normalize_citation_text("POL\u201101") == "pol-01"
    assert match_document_citation("POL\u201101", docs[0]) is True
    assert match_document_citation("POL\u201301", docs[0]) is True

    assert match_document_citation(
        "citation_label: POL-02",
        docs[1],
    ) is True

    assert match_document_citation(
        (
            "PRO-02 · How to return a product, step by step "
            "— 2. Opening the request"
        ),
        docs[2],
    ) is True

    # A document identifier can be derived from its name when doc_id is None.
    assert match_document_citation("PRO\u201102", docs[2]) is True

    cited_docs, cited_ids = extract_cited_sources(
        (
            "Les frais sont de 39 MAD [POL\u201101] "
            "et le remboursement prend 5 jours [POL-02]."
        ),
        docs,
    )

    assert [doc.doc_id for doc in cited_docs] == ["POL-01", "POL-02"]
    assert cited_ids == ["POL-01", "POL-02"]

    assert find_unmatched_citations(
        "Les frais sont de 39 MAD [POL\u201101].",
        docs,
    ) == []


def test_attach_source_ids_to_multi_claim_and_combined_brackets() -> None:
    docs = _sample_docs()

    answer = (
        "Les frais de retour sont de 39 MAD [POL-01]. "
        "Le remboursement est effectué sous 5 jours ouvrés "
        "[POL-01, POL-02]."
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 2

    assert attributions[0].source_ids == ["POL-01"]
    assert attributions[0].is_grounded is True
    assert attributions[0].unmatched_citations == []

    assert attributions[1].source_ids == ["POL-01", "POL-02"]
    assert attributions[1].is_grounded is True
    assert attributions[1].unmatched_citations == []

    analysis = analyze_citations_and_claims(answer, docs)

    assert analysis.cited_doc_ids == ["POL-01", "POL-02"]
    assert analysis.unmatched_citations == []

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
    )

    assert decision.is_abstained is False
    assert decision.abstention_reason is None
    assert decision.cited_doc_ids == ["POL-01", "POL-02"]
    assert len(decision.sources) == 2
    assert len(decision.claim_attributions) == 2


def test_split_answer_claims_handles_lowercase_sentence_boundaries() -> None:
    """A lowercase sentence after a period must remain a separate claim."""
    answer = (
        "Les frais sont de 39 MAD [POL-01]. "
        "les retours sont acceptés pendant 30 jours."
    )

    claims = split_answer_claims(answer)

    assert len(claims) == 2
    assert "[POL-01]" in claims[0]
    assert "les retours sont acceptés" in claims[1]


def test_standalone_citation_is_attached_to_previous_claim() -> None:
    answer = (
        "The return period is 14 days.\n"
        "[FAQ-04]"
    )

    claims = split_answer_claims(answer)

    assert len(claims) == 1
    assert claims[0] == (
        "The return period is 14 days. [FAQ-04]"
    )


def test_citation_after_sentence_period_stays_with_claim() -> None:
    answer = "The return period is 14 days. [FAQ-04]"

    claims = split_answer_claims(answer)

    assert len(claims) == 1
    assert claims[0] == answer


def test_uncited_following_sentence_remains_separate_claim() -> None:
    answer = (
        "The return period is 14 days [FAQ-04]. "
        "Refunds are processed within five days."
    )

    claims = split_answer_claims(answer)

    assert len(claims) == 2
    assert "[FAQ-04]" in claims[0]
    assert "Refunds are processed" in claims[1]

def test_supported_queries_end_to_end_pipeline_and_api() -> None:
    docs = _sample_docs()

    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))

        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": "hybrid",
                "language_used": "fr",
                "latency_ms": 10.0,
                "results": [doc.model_dump() for doc in docs[:2]],
            },
        )

    captured_max_tokens: list[int] = []
    completeness_calls = 0
    generation_calls = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal completeness_calls, generation_calls

        payload = json.loads(request.content.decode("utf-8"))
        captured_max_tokens.append(payload["max_tokens"])

        messages = payload.get("messages", [])

        is_completeness_check = any(
            "strict completeness checker"
            in str(message.get("content", "")).lower()
            for message in messages
        )

        if is_completeness_check:
            completeness_calls += 1

            content = json.dumps(
                {
                    "status": "complete",
                    "explanation": (
                        "All relevant information is included."
                    ),
                    "missing_elements": [],
                }
            )
        else:
            generation_calls += 1

            content = (
                "Les frais de retour sont de 39 MAD [POL-01]. "
                "Le remboursement prend 5 jours ouvrés [POL-02]."
            )

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                content,
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    mock_retriever = HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(retrieval_handler),
    )

    mock_llm = OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_http_client(llm_handler),
    )

    try:
        # Test direct du pipeline : sans CompletenessChecker injecté.
        pipeline = RAGPipeline(
            retriever=mock_retriever,
            llm_client=mock_llm,
        )

        result = pipeline.run(
            "Quels sont les frais de retour et le délai de remboursement ?"
        )

        assert result.is_abstained is False
        assert result.cited_doc_ids == ["POL-01", "POL-02"]
        assert [
            doc.doc_id for doc in result.sources
        ] == ["POL-01", "POL-02"]
        assert len(result.claim_attributions) == 2

        # Le pipeline direct n'a pas de checker.
        assert completeness_calls == 0
        assert generation_calls > 0

        # Test de l'API : le CompletenessChecker est injecté par main.py.
        with _dependency_overrides(
            {
                get_llm_client: lambda: mock_llm,
                get_retriever_client: lambda: mock_retriever,
            }
        ):
            client = TestClient(app)

            response = client.post(
                "/rag",
                json={
                    "question": "Quels sont les frais de retour ?",
                },
            )

            assert response.status_code == 200

            data = response.json()

            assert data["is_abstained"] is False
            assert data["cited_doc_ids"] == ["POL-01", "POL-02"]
            assert len(data["sources"]) == 2
            assert len(data["claim_attributions"]) == 2

            assert completeness_calls == 1
            assert captured_max_tokens[-1] == DEFAULT_RAG_MAX_TOKENS

    finally:
        mock_retriever.close()
        mock_llm.close()

# ---------------------------------------------------------------------------
# Unsupported queries: evidence insufficiency, LLM abstention, bad citations
# ---------------------------------------------------------------------------


def test_evidence_sufficiency_checks_and_abstention_messages() -> None:
    empty_decision = assess_evidence_sufficiency(0, [])

    assert empty_decision.is_abstained is True
    assert empty_decision.reason == "no_context_documents"
    assert empty_decision.evidence_sufficient is False

    low_similarity_decision = assess_evidence_sufficiency(
        3,
        [],
        filtered_out_count=3,
    )

    assert low_similarity_decision.is_abstained is True
    assert low_similarity_decision.reason == "insufficient_similarity"
    assert low_similarity_decision.evidence_sufficient is False

    sufficient = assess_evidence_sufficiency(
        2,
        _sample_docs()[:1],
        filtered_out_count=1,
    )

    assert sufficient.is_abstained is False
    assert sufficient.evidence_sufficient is True

    assert get_abstention_message("fr") == ABSTENTION_MESSAGE
    assert get_abstention_message("en") == ABSTENTION_MESSAGES["en"]


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("", True),
        ("   ", True),
        ("I don't know.", True),
        ("Je ne sais pas", True),
        (
            "I do not have enough information in the provided documents.",
            True,
        ),
        (
            "Je n\u2019ai pas suffisamment d\u2019informations pour confirmer cela.",
            True,
        ),
        (
            "Les documents ne contiennent pas d\u2019information sur ce sujet.",
            True,
        ),
        (
            "Je ne suis pas en mesure de répondre à cette question.",
            True,
        ),
        (
            "Returns are accepted within 14 calendar days [FAQ-04].",
            False,
        ),
    ],
)
def test_detect_abstention_handles_supported_and_unsupported_phrases(
    phrase: str,
    expected: bool,
) -> None:
    assert detect_abstention(phrase) is expected


def test_enforce_abstention_on_missing_or_fabricated_citations() -> None:
    docs = _sample_docs()

    no_citation = enforce_citations_and_abstention(
        "Les frais de retour sont de 39 MAD.",
        docs,
        retrieved_count=len(docs),
    )

    assert no_citation.is_abstained is True
    assert no_citation.abstention_reason == "no_matching_citation"
    assert no_citation.answer == ABSTENTION_MESSAGE
    assert no_citation.sources == []
    assert no_citation.cited_doc_ids == []

    fabricated_only = enforce_citations_and_abstention(
        "Les frais sont gratuits [FAKE-99].",
        docs,
        retrieved_count=len(docs),
    )

    assert fabricated_only.is_abstained is True
    assert fabricated_only.abstention_reason == "no_matching_citation"
    assert fabricated_only.answer == ABSTENTION_MESSAGE
    assert fabricated_only.sources == []

    mixed_fabricated = enforce_citations_and_abstention(
        "Les frais sont de 39 MAD [POL-01, FAKE-99].",
        docs,
        retrieved_count=len(docs),
    )

    assert mixed_fabricated.is_abstained is True
    assert mixed_fabricated.abstention_reason == "unmatched_citation"
    assert mixed_fabricated.unmatched_citations == ["FAKE-99"]
    assert mixed_fabricated.answer == ABSTENTION_MESSAGE
    assert mixed_fabricated.sources == []

    empty_answer = enforce_citations_and_abstention(
        "   ",
        docs,
        retrieved_count=len(docs),
    )

    assert empty_answer.is_abstained is True
    assert empty_answer.abstention_reason == "empty_answer"
    assert empty_answer.answer == ABSTENTION_MESSAGE


def test_unsupported_queries_end_to_end_pipeline_and_api() -> None:
    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        question = payload["query"].casefold()

        if "japon" in question:
            results = [
                {
                    "doc_name": "REG-04 · Mentions légales",
                    "doc_id": "REG-04",
                    "snippet": "Informations légales NovaShop.",
                    "score": 0.4,
                    "similarity": 0.62,
                    "rank": 1,
                }
            ]

            language = "fr"
            latency = 9.0

        else:
            results = [
                {
                    "doc_name": "PRO-02 · Returns",
                    "doc_id": "PRO-02",
                    "snippet": "How to open a return request.",
                    "score": 0.85,
                    "similarity": 0.84,
                    "rank": 1,
                }
            ]

            language = "en"
            latency = 8.0

        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": "hybrid",
                "language_used": language,
                "latency_ms": latency,
                "results": results,
            },
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        user_message = payload["messages"][1]["content"]

        if "NO_RETRIEVED_EVIDENCE" in user_message:
            content = (
                "Je ne dispose pas d'informations suffisantes pour répondre."
            )

        elif "ORD-9999" in user_message:
            content = (
                "I do not have enough information in the provided NovaShop "
                "documents to check order ORD-9999. Please contact support."
            )

        else:
            content = "Unverified statement [UNKNOWN-77]."

        return httpx.Response(
            200,
            json=_chat_completion_payload(
                content,
                payload["model"],
            ),
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
    )

    mock_retriever = HttpRetrieverClient(
        "http://localhost:8003/retrieve",
        http_client=_mock_http_client(retrieval_handler),
    )

    mock_llm = OpenAICompatibleLLMClient(
        provider,
        http_client=_mock_http_client(llm_handler),
    )

    try:
        with _dependency_overrides(
            {
                get_llm_client: lambda: mock_llm,
                get_retriever_client: lambda: mock_retriever,
            }
        ):
            client = TestClient(app)

            # Out-of-scope query filtered by the similarity threshold.
            out_of_scope_response = client.post(
                "/rag",
                json={
                    "question": "Quelle est la capitale du Japon ?",
                },
            )

            assert out_of_scope_response.status_code == 200

            out_of_scope_data = out_of_scope_response.json()

            assert out_of_scope_data["is_abstained"] is True
            assert out_of_scope_data["answer"] == ABSTENTION_MESSAGE
            assert out_of_scope_data["sources"] == []
            assert out_of_scope_data["cited_doc_ids"] == []
            assert out_of_scope_data["filtered_out_count"] == 1

            # Unsupported order-specific question.
            order_response = client.post(
                "/rag",
                json={
                    "question": "Where is my order ORD-9999?",
                },
            )

            assert order_response.status_code == 200

            order_data = order_response.json()

            assert order_data["is_abstained"] is True
            assert order_data["sources"] == []
            assert order_data["cited_doc_ids"] == []

    finally:
        mock_retriever.close()
        mock_llm.close()


def test_english_abstention_message_is_available() -> None:
    message = get_abstention_message("en")

    assert message == ABSTENTION_MESSAGES["en"]
    assert message != ABSTENTION_MESSAGE
    assert isinstance(message, str)
    assert message.strip()


# ---------------------------------------------------------------------------
# Claim-level grounding: every factual claim needs a matching citation
# ---------------------------------------------------------------------------


def test_rejects_answer_with_an_uncited_claim() -> None:
    docs = _sample_docs()

    answer = (
        "Les frais de retour sont de 39 MAD [POL-01]. "
        "Les retours sont acceptés pendant 30 jours."
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 2

    # First claim: valid citation.
    assert attributions[0].source_ids == ["POL-01"]
    assert attributions[0].is_grounded is True

    # Second claim: no citation.
    assert attributions[1].source_ids == []
    assert attributions[1].is_grounded is False

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "ungrounded_claim"
    assert decision.answer == ABSTENTION_MESSAGE
    assert decision.sources == []
    assert decision.cited_doc_ids == []



def test_pipeline_rejects_cited_claim_that_contradicts_source() -> None:
    class _StubRetriever:
        def retrieve(self, *args, **kwargs):
            raise AssertionError(
                "Retriever should not be called when context_documents is provided"
            )

    class _StubLLM:
        def generate(self, messages, settings=None):
            from types import SimpleNamespace

            return SimpleNamespace(
                answer=(
                    "Le remboursement intervient sous 30 jours ouvrés "
                    "[POL-02]."
                ),
                model_used="stub-model",
                latency_ms=1.0,
                used_fallback=False,
                fallback_reason=None,
                prompt_tokens=10,
                completion_tokens=10,
                total_tokens=20,
            )

    class _StubSemanticVerifier:
        def verify(self, claim, sources):
            assert "30 jours" in claim
            assert any("5 jours" in source for source in sources)

            return SemanticVerificationResult(
                status=SemanticStatus.CONTRADICTED,
                explanation="La source indique 5 jours ouvrés, pas 30.",
            )

    pipeline = RAGPipeline(
        retriever=_StubRetriever(),
        llm_client=_StubLLM(),
        semantic_verifier=_StubSemanticVerifier(),
    )

    result = pipeline.run(
        "Quel est le délai de remboursement ?",
        language="fr",
        context_documents=_sample_docs(),
    )

    assert result.is_abstained is True
    assert result.answer == get_abstention_message("fr")
    assert result.sources == []
    assert result.cited_doc_ids == []


def test_pipeline_abstains_when_cited_source_does_not_support_claim() -> None:
    class _StubRetriever:
        def retrieve(self, *args, **kwargs):
            raise AssertionError(
                "Retriever should not be called when context_documents is provided"
            )

    class _StubLLM:
        def generate(self, messages, settings=None):
            from types import SimpleNamespace

            return SimpleNamespace(
                answer=(
                    "Le remboursement est automatiquement verse "
                    "sur une carte cadeau [POL-02]."
                ),
                model_used="stub-model",
                latency_ms=1.0,
                used_fallback=False,
                fallback_reason=None,
                prompt_tokens=10,
                completion_tokens=20,
                total_tokens=30,
            )

    class _StubSemanticVerifier:
        def verify(self, claim, sources):
            assert "carte cadeau" in claim
            assert any("5 jours" in source for source in sources)

            return SemanticVerificationResult(
                status=SemanticStatus.INSUFFICIENT_EVIDENCE,
                explanation=(
                    "La source indique le délai, mais pas le moyen de remboursement."
                ),
            )

    pipeline = RAGPipeline(
        retriever=_StubRetriever(),
        llm_client=_StubLLM(),
        semantic_verifier=_StubSemanticVerifier(),
    )

    result = pipeline.run(
        "Comment le remboursement est-il effectue ?",
        language="fr",
        context_documents=_sample_docs(),
    )

    assert result.is_abstained is True
    assert result.answer == get_abstention_message("fr")
    assert result.sources == []
    assert result.cited_doc_ids == []


def test_extract_bracket_citations_normalizes_fullwidth_brackets_and_unicode_hyphens() -> None:
    docs = [
        RetrievedDocument(
            chunk_id="pol-01-c1",
            doc_id="",
            doc_name="POL\u201101 · Return Policy",
            snippet="Returns are accepted within 14 days.",
            score=0.92,
        )
    ]
    answer = "Returns are accepted within 14 days \uff3bPOL\u201101\uff3d."

    decision = enforce_citations_and_abstention(answer, docs, retrieved_count=1)

    assert decision.is_abstained is False
    assert decision.citation_tokens == ["POL-01"]
    assert decision.cited_doc_ids == ["POL\u201101 · Return Policy"]


def test_pipeline_abstains_in_english_for_english_question_with_auto_language() -> None:
    class _StubRetriever:
        def retrieve(self, *args, **kwargs):
            raise AssertionError("Retriever should not be called when context_documents is provided")

    class _StubLLM:
        def generate(self, messages, settings=None):
            from types import SimpleNamespace
            return SimpleNamespace(
                answer="Returns are accepted within 14 days.",
                model_used="stub-model",
                latency_ms=1.0,
                used_fallback=False,
                fallback_reason=None,
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
            )

    pipeline = RAGPipeline(
        retriever=_StubRetriever(),
        llm_client=_StubLLM(),
    )
    docs = [
        RetrievedDocument(
            chunk_id="pol-01-c1",
            doc_id="POL-01",
            doc_name="Return Policy",
            snippet="Returns are accepted within 14 days.",
            score=0.9,
        )
    ]

    result = pipeline.run(
        "What is your return policy?",
        language="auto",
        context_documents=docs,
    )

    assert result.is_abstained is True
    assert result.language_used == "en"
    assert result.answer == get_abstention_message("en")


def test_pipeline_abstains_in_french_for_french_question_with_auto_language() -> None:
    class _StubRetriever:
        def retrieve(self, *args, **kwargs):
            raise AssertionError("Retriever should not be called when context_documents is provided")

    class _StubLLM:
        def generate(self, messages, settings=None):
            from types import SimpleNamespace
            return SimpleNamespace(
                answer="Les retours sont acceptés sous 14 jours.",
                model_used="stub-model",
                latency_ms=1.0,
                used_fallback=False,
                fallback_reason=None,
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
            )

    pipeline = RAGPipeline(
        retriever=_StubRetriever(),
        llm_client=_StubLLM(),
    )
    docs = [
        RetrievedDocument(
            chunk_id="pol-01-c1",
            doc_id="POL-01",
            doc_name="Politique de retour",
            snippet="Les retours sont acceptés sous 14 jours.",
            score=0.9,
        )
    ]

    result = pipeline.run(
        "Quelle est votre politique de retour ?",
        language="auto",
        context_documents=docs,
    )

    assert result.is_abstained is True
    assert result.language_used == "fr"
    assert result.answer == get_abstention_message("fr")


def test_rejects_uncited_lowercase_sentence() -> None:
    docs = _sample_docs()

    answer = (
        "Les frais de retour sont de 39 MAD [POL-01]. "
        "les retours sont acceptés pendant 30 jours."
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 2
    assert attributions[0].source_ids == ["POL-01"]
    assert attributions[0].is_grounded is True
    assert attributions[1].source_ids == []
    assert attributions[1].is_grounded is False

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "ungrounded_claim"
    assert decision.answer == ABSTENTION_MESSAGE
    assert decision.sources == []
    assert decision.cited_doc_ids == []


def test_terminal_paragraph_citation_supports_previous_uncited_claims() -> None:
    docs = _sample_docs()

    answer = (
        "The return period is 14 days. "
        "The delivery day counts as day 0. "
        "[POL-01]"
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 2

    assert all(item.is_grounded for item in attributions)
    assert all(item.source_ids == ["POL-01"] for item in attributions)


def test_terminal_citation_does_not_cross_paragraph_boundaries() -> None:
    docs = _sample_docs()

    answer = (
        "The return period is 14 days. "
        "The delivery day counts as day 0. [POL-01]\n\n"
        "Refunds are processed within five days."
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 3

    assert attributions[0].is_grounded is True
    assert attributions[1].is_grounded is True

    assert attributions[2].is_grounded is False
    assert attributions[2].source_ids == []


def test_terminal_citation_does_not_override_existing_claim_citation() -> None:
    docs = _sample_docs()

    answer = (
        "The return period is 14 days [POL-01]. "
        "The delivery day counts as day 0 [POL-01, POL-02]."
    )

    attributions = attach_source_ids_to_claims(answer, docs)

    assert len(attributions) == 2

    assert attributions[0].source_ids == ["POL-01"]
    assert attributions[1].source_ids == ["POL-01", "POL-02"]

    assert all(item.is_grounded for item in attributions)


def test_multiple_standalone_citations_attach_to_previous_claim() -> None:
    answer = (
        "The return period is 14 days.\n"
        "[POL-01][POL-02]."
    )

    claims = split_answer_claims(answer)

    assert len(claims) == 1
    assert "[POL-01]" in claims[0]
    assert "[POL-02]" in claims[0]



def test_accepts_answer_with_known_non_factual_closing_transition() -> None:
    docs = _sample_docs()

    answer = (
        "The return period is 14 days [POL-01].\n\n"
        "These steps will guide you through the return process."
    )

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
    )

    assert decision.is_abstained is False
    assert decision.abstention_reason is None
    assert decision.cited_doc_ids == ["POL-01"]


def test_rejects_uncited_factual_claim_after_cited_claim() -> None:
    docs = _sample_docs()

    answer = (
        "The return period is 14 days [POL-01].\n\n"
        "The refund is processed within 48 hours."
    )

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "ungrounded_claim"
    assert decision.sources == []
    assert decision.cited_doc_ids == []

def test_enforce_citations_uses_language_when_abstention_message_omitted() -> None:
    docs = _sample_docs()

    decision = enforce_citations_and_abstention(
        "The return period is 14 days.",
        docs,
        retrieved_count=len(docs),
        language="en",
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "no_matching_citation"
    assert decision.answer == ABSTENTION_MESSAGES["en"]


def test_enforce_citations_normalizes_wrong_language_llm_abstention() -> None:
    docs = _sample_docs()

    decision = enforce_citations_and_abstention(
        "Je ne dispose pas d'informations suffisantes pour confirmer cela.",
        docs,
        retrieved_count=len(docs),
        language="en",
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "llm_abstention"
    assert decision.answer == ABSTENTION_MESSAGES["en"]


def test_rag_config_defaults_top_k_5_and_min_similarity_080(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib
    import ml.rag.config as rag_config

    monkeypatch.delenv("RAG_TOP_K", raising=False)
    monkeypatch.delenv("RAG_MIN_SIMILARITY", raising=False)
    reloaded = importlib.reload(rag_config)
    try:
        assert reloaded.DEFAULT_RETRIEVAL_TOP_K == 5
        assert reloaded.DEFAULT_MIN_SIMILARITY == pytest.approx(0.80)
    finally:
        importlib.reload(rag_config)


def test_accepts_answer_with_markdown_bold_heading_before_cited_bullets() -> None:
    docs = _sample_docs()

    answer = (
        "**Return conditions**\n\n"
        "- The return period is 14 days [POL-01].\n"
        "- Refunds are processed after inspection [POL-02]."
    )

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
        language="en",
    )

    assert decision.is_abstained is False
    assert decision.abstention_reason is None
    assert decision.cited_doc_ids == ["POL-01", "POL-02"]

def test_enforce_citations_replaces_llm_abstention_with_canonical_message() -> None:
    docs = _sample_docs()
    answer = (
        "Je ne dispose pas des informations précises concernant cette demande. "
        "Veuillez contacter le service client pour obtenir cette information."
    )

    decision = enforce_citations_and_abstention(
        answer,
        docs,
        retrieved_count=len(docs),
        language="fr",
    )

    assert decision.is_abstained is True
    assert decision.abstention_reason == "llm_abstention"
    assert decision.answer == ABSTENTION_MESSAGES["fr"]