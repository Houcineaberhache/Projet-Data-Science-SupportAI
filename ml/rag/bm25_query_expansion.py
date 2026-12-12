
"""Targeted bilingual query expansion for BM25 retrieval."""

from ml.retrieval.config import DEFAULT_LANGUAGE
from ml.retrieval.language import detect_language


def expand_bm25_query(query: str, language: str = "fr") -> str:
    """Expand targeted French and English queries without modifying the original."""
    if not isinstance(query, str):
        raise TypeError("query must be a string")

    if not query.strip():
        return query

    if language not in ("fr", "en", "auto"):
        raise ValueError("language must be 'fr', 'en' or 'auto'")

    resolved_language = (
        detect_language(query, DEFAULT_LANGUAGE)
        if language == "auto"
        else language
    )

    normalized = query.casefold()
    additions = []

    if resolved_language == "fr":
        # Return deadline intent
        if (
            "combien de jours" in normalized
            and ("renvoyer" in normalized or "retourner" in normalized)
        ):
            additions.extend([
                "retourner",
                "retour",
                "délai",
                "produit",
            ])

        # Wrong-item intent
        if "mauvais article" in normalized:
            additions.extend([
                "article",
                "défectueux",
                "erreur",
                "livraison",
            ])

    elif resolved_language == "en":
        # Return deadline intent
        if (
            ("how many days" in normalized or "how long" in normalized)
            and any(term in normalized for term in ("return", "back", "send"))
        ):
            additions.extend([
                "return",
                "refund",
                "deadline",
                "return period",
            ])

    if not additions:
        return query

    # Avoid adding duplicate expansion terms.
    additions = list(dict.fromkeys(additions))

    return f"{query} {' '.join(additions)}"
