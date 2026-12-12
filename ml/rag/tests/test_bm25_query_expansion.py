
import pytest

from ml.rag.bm25_query_expansion import expand_bm25_query


def test_return_deadline_query_is_expanded():
    query = "Combien de jours ai-je pour renvoyer un article ?"

    result = expand_bm25_query(query, language="fr")

    assert result == (
        query + " retourner retour délai produit"
    )


def test_wrong_item_query_is_expanded():
    query = "J'ai reçu un mauvais article."

    result = expand_bm25_query(query, language="fr")

    assert result == (
        query + " article défectueux erreur livraison"
    )


def test_unrelated_french_query_is_unchanged():
    query = "Quels sont les moyens de paiement disponibles ?"

    assert expand_bm25_query(query, language="fr") == query


def test_english_return_deadline_query_is_expanded():
    query = "How many days do I have to send a product back?"

    result = expand_bm25_query(query, language="en")

    assert result == (
        query + " return refund deadline return period"
    )


def test_english_how_long_return_query_is_expanded():
    query = "How long do I have to return an item?"

    result = expand_bm25_query(query, language="en")

    assert "deadline" in result
    assert "refund" in result


def test_unrelated_english_query_is_unchanged():
    query = "What payment methods are available?"

    assert expand_bm25_query(query, language="en") == query


def test_auto_language_expands_french_return_query():
    query = "Combien de jours ai-je pour renvoyer un article ?"

    result = expand_bm25_query(query, language="auto")

    assert "retourner" in result
    assert "retour" in result
    assert "délai" in result
    assert "produit" in result


def test_auto_language_expands_english_return_query():
    query = "How many days do I have to send a product back?"

    result = expand_bm25_query(query, language="auto")

    assert "deadline" in result
    assert "refund" in result


def test_empty_query_is_unchanged():
    assert expand_bm25_query("", language="fr") == ""
    assert expand_bm25_query("   ", language="en") == "   "


def test_invalid_language_raises_error():
    with pytest.raises(ValueError):
        expand_bm25_query("Some question", language="de")
