

import os

import pytest
import requests


BACKEND_URL = os.getenv(
    "BACKEND_URL",
    "http://localhost:8000",
).rstrip("/")

TOKEN = os.getenv("TOKEN")

pytestmark = pytest.mark.skipif(
    not TOKEN,
    reason="TOKEN environment variable is required",
)


def ask_backend(question: str) -> dict:
    """Send a question to the authenticated Backend API."""
    response = requests.post(
        f"{BACKEND_URL}/api/chat",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TOKEN}",
        },
        json={"message": question},
        timeout=60,
    )

    response.raise_for_status()
    return response.json()


def test_grounded_answer_with_sources():
    """A covered question must return an answer with relevant sources."""
    result = ask_backend(
        "Quelle est la politique de retour de NovaShop ?"
    )

    assert result["answer"].strip()
    assert result["sources"], (
        "Aucune source retournée par le Backend. "
        f"Réponse complète : {result}"
    )

    source_names = [
        source["doc_name"]
        for source in result["sources"]
    ]

    assert any("POL-01" in name for name in source_names)


def test_out_of_scope_question_abstains():
    """An unsupported question must not produce fabricated sources."""
    result = ask_backend(
        "Quelle est la capitale du Japon ?"
    )

    assert result["answer"].strip()
    assert result["sources"] == []



def test_combined_question_uses_relevant_sources():
    """A combined question must return grounded return-policy information."""
    result = ask_backend(
        "Quelle est la politique de retour de NovaShop "
        "et quels sont les frais de retour ?"
    )

    assert result["answer"].strip()
    assert result["sources"]

    source_names = [
        source["doc_name"]
        for source in result["sources"]
    ]

    # POL-01 contains the return policy and the return fees.
    assert any("POL-01" in name for name in source_names)

    # Check that the requested fee is present in the answer.
    assert "39" in result["answer"], (
        f"Le montant des frais de retour est absent. "
        f"Réponse reçue : {result['answer']}"
    )
