
"""Unit tests for semantic verification of RAG claims."""

import json

import pytest

from ml.rag.semantic_verifier import (
    SemanticStatus,
    SemanticVerificationResult,
    SemanticVerifier,
    verify_claim,
)


class FakeLLMResponse:
    """Simulated LLM response."""

    def __init__(self, answer: str) -> None:
        self.answer = answer


class FakeLLMClient:
    """Deterministic LLM client for unit tests."""

    def __init__(self, response: str) -> None:
        self.response = response
        self.last_messages = None

    def generate(self, messages, settings=None):
        self.last_messages = messages
        return FakeLLMResponse(self.response)


@pytest.fixture
def source() -> str:
    return (
        "Le remboursement est effectué sous 5 jours ouvrés "
        "après validation de la demande."
    )


def make_verifier(status: str, explanation: str = "Test explanation"):
    """Create a verifier with a controlled response."""

    response = json.dumps(
        {
            "status": status,
            "explanation": explanation,
        },
        ensure_ascii=False,
    )

    return SemanticVerifier(
        llm_client=FakeLLMClient(response),
    )


def test_supported_claim_is_accepted(source: str) -> None:
    verifier = make_verifier("supported")

    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés après validation.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.SUPPORTED


def test_contradicted_claim_is_rejected(source: str) -> None:
    verifier = make_verifier("contradicted")

    result = verify_claim(
        claim="Le remboursement intervient sous 30 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.CONTRADICTED


def test_unsupported_claim_returns_insufficient_evidence(
    source: str,
) -> None:
    verifier = make_verifier("insufficient_evidence")

    result = verify_claim(
        claim="Les frais de livraison sont gratuits.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_negation_contradiction_is_detected() -> None:
    verifier = make_verifier("contradicted")

    result = verify_claim(
        claim="Le remboursement n'est pas effectué.",
        sources=["Le remboursement est effectué sous 5 jours ouvrés."],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.CONTRADICTED


def test_empty_sources_return_insufficient_evidence() -> None:
    verifier = make_verifier("supported")

    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_empty_claim_returns_insufficient_evidence(
    source: str,
) -> None:
    verifier = make_verifier("supported")

    result = verify_claim(
        claim="",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_conditional_requirement_must_be_preserved() -> None:
    verifier = make_verifier("insufficient_evidence")

    result = verify_claim(
        claim="Le remboursement est effectué sous 5 jours ouvrés.",
        sources=[
            "Le remboursement est effectué sous 5 jours ouvrés "
            "uniquement après validation de la demande."
        ],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_verification_result_has_explanation(source: str) -> None:
    verifier = make_verifier(
        "contradicted",
        "La source indique 5 jours et non 30 jours.",
    )

    result = verify_claim(
        claim="Le remboursement intervient sous 30 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert isinstance(result, SemanticVerificationResult)
    assert result.explanation.strip()


def test_invalid_json_returns_insufficient_evidence(
    source: str,
) -> None:
    client = FakeLLMClient("This is not valid JSON")

    verifier = SemanticVerifier(llm_client=client)

    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_invalid_status_returns_insufficient_evidence(
    source: str,
) -> None:
    verifier = make_verifier("UNKNOWN")

    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_llm_failure_returns_insufficient_evidence(
    source: str,
) -> None:
    class FailingLLMClient:
        def generate(self, messages, settings=None):
            raise RuntimeError("Simulated LLM failure")

    verifier = SemanticVerifier(llm_client=FailingLLMClient())

    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


def test_no_verifier_returns_insufficient_evidence(
    source: str,
) -> None:
    result = verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[source],
    )

    assert result.status == SemanticStatus.INSUFFICIENT_EVIDENCE


@pytest.mark.parametrize(
    "claim",
    [
        "Le remboursement intervient sous 30 jours ouvrés.",
        "Aucun remboursement n'est effectué.",
        "Le remboursement est effectué sous 2 jours ouvrés.",
    ],
)
def test_claims_are_not_automatically_accepted(
    claim: str,
    source: str,
) -> None:
    verifier = make_verifier("insufficient_evidence")

    result = verify_claim(
        claim=claim,
        sources=[source],
        verifier=verifier,
    )

    assert result.status != SemanticStatus.SUPPORTED


def test_llm_receives_claim_and_sources(source: str) -> None:
    client = FakeLLMClient(
        json.dumps(
            {
                "status": "supported",
                "explanation": "The source supports the claim.",
            }
        )
    )

    verifier = SemanticVerifier(llm_client=client)

    verify_claim(
        claim="Le remboursement intervient sous 5 jours ouvrés.",
        sources=[source],
        verifier=verifier,
    )

    assert client.last_messages is not None
    assert client.last_messages[0]["role"] == "system"
    assert client.last_messages[1]["role"] == "user"

    payload = json.loads(client.last_messages[1]["content"])

    assert payload["claim"] == (
        "Le remboursement intervient sous 5 jours ouvrés."
    )
    assert payload["sources"] == [source]
