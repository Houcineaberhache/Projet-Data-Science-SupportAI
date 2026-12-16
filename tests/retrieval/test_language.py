
import pytest

from ml.retrieval.language import detect_language, _lexical_language


@pytest.mark.parametrize(
    "query",
    [
        "How much does shipping cost?",
        "What is your return policy?",
        "Is delivery free?",
        "How can I track my order?",
    ],
)
def test_additional_english_queries(query):
    assert detect_language(query) == "en"


@pytest.mark.parametrize(
    "query",
    [
        "Combien coûte la livraison ?",
        "Où est ma commande ?",
        "Quel est le prix de la livraison ?",
    ],
)
def test_additional_french_queries(query):
    assert detect_language(query) == "fr"


def test_lexical_detection_overrides_unsupported_language(monkeypatch):
    from langdetect import detect_langs

    monkeypatch.setattr(
        "langdetect.detect_langs",
        lambda text: [type("Result", (), {
            "lang": "af",
            "prob": 0.9999,
        })()],
    )

    assert detect_language("How long does delivery take?") == "en"


def test_lexical_language_counts_repeated_words():
    assert _lexical_language("delivery delivery delivery") == "en"
