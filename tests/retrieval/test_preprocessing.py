import pytest

from ml.retrieval.preprocessing import tokenize


def test_accents_are_ignored():
    assert tokenize("rembours\u00e9", "fr", stem=False) == tokenize("rembourse", "fr", stem=False)


def test_french_elision_and_stopwords():
    assert tokenize("l'\u00e9couteur de la boutique", "fr", stem=False) == ["ecouteur", "boutique"]


def test_english_stopwords():
    assert tokenize("How can I return the headphones?", "en", stem=False) == ["return", "headphones"]


def test_product_code_is_kept_whole_and_split():
    assert tokenize("SM-101", "en", stem=False) == ["sm-101", "sm", "101"]


def test_plural_and_singular_match_after_stemming():
    assert tokenize("retours", "fr") == tokenize("retour", "fr")
    assert tokenize("returns", "en") == tokenize("return", "en")


def test_numbers_are_kept():
    assert "14" in tokenize("14 jours", "fr")


def test_unsupported_language():
    with pytest.raises(ValueError):
        tokenize("hola", "es")
