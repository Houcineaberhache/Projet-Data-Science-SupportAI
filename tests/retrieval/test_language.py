
import pytest

from ml.retrieval.language import detect_language


@pytest.mark.parametrize(
    "query",
    [
        "How long does delivery take?",
        "Is the return free?",
        "Do you accept cash on delivery?",
        "How can I track my order?",
        "What is your refund policy?",
        "When will my order arrive?",
    ],
)
def test_english_queries(query):
    assert detect_language(query) == "en"


@pytest.mark.parametrize(
    "query",
    [
        "Quels sont les délais de livraison ?",
        "Le retour est-il gratuit ?",
        "Acceptez-vous le paiement à la livraison ?",
        "Comment suivre ma commande ?",
        "Quelle est votre politique de remboursement ?",
        "Quand vais-je recevoir ma commande ?",
    ],
)
def test_french_queries(query):
    assert detect_language(query) == "fr"


@pytest.mark.parametrize("default", ["fr", "en"])
def test_empty_query(default):
    assert detect_language("", default=default) == default


@pytest.mark.parametrize("default", ["fr", "en"])
def test_ambiguous_query(default):
    assert detect_language("12345", default=default) == default
