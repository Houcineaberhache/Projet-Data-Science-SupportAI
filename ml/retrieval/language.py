
"""Query language detection, restricted to French and English."""
from __future__ import annotations

import re
from collections import Counter

from .config import DEFAULT_LANGUAGE


LANGUAGE_CONFIDENCE_THRESHOLD = 0.8

ENGLISH_MARKERS = {
    "how", "what", "when", "where", "which", "why",
    "does", "do", "did", "is", "are", "can", "could",
    "would", "should", "the", "my", "your", "you",
    "please", "with", "from", "long", "take",
    "delivery", "shipping", "return", "refund",
    "free", "cash", "payment", "order", "tracking",
    "accept", "days", "much", "cost", "policy",
    "arrive", "track", "will", "isn't", "don't",
}

FRENCH_MARKERS = {
    "comment", "pourquoi", "quand", "combien",
    "quel", "quelle", "quels", "quelles", "où",
    "est", "sont", "avec", "dans", "pour",
    "vous", "votre", "mon", "ma", "mes",
    "le", "la", "les", "des", "du", "une",
    "livraison", "retour", "remboursement",
    "commande", "paiement", "gratuit", "gratuite",
    "délais", "délai", "jours", "suivi",
    "acceptez", "réception", "coûte", "coute",
    "prix", "arriver", "recevoir", "où",
}


def _lexical_language(text: str) -> str | None:
    """Infer language using common French and English query vocabulary."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    counts = Counter(words)

    en_score = sum(counts[word] for word in ENGLISH_MARKERS)
    fr_score = sum(counts[word] for word in FRENCH_MARKERS)

    if en_score > fr_score:
        return "en"

    if fr_score > en_score:
        return "fr"

    return None


def detect_language(
    text: str,
    default: str = DEFAULT_LANGUAGE,
) -> str:
    """Return 'fr' or 'en' for a query."""
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException

    if not text or not text.strip():
        return default

    DetectorFactory.seed = 0

    try:
        probs = {
            item.lang: item.prob
            for item in detect_langs(text)
        }
    except LangDetectException:
        probs = {}

    fr = probs.get("fr", 0.0)
    en = probs.get("en", 0.0)

    # Use a confident supported-language prediction only
    # when it is clearly stronger than the other language.
    if fr > en and fr >= LANGUAGE_CONFIDENCE_THRESHOLD:
        return "fr"

    if en > fr and en >= LANGUAGE_CONFIDENCE_THRESHOLD:
        return "en"

    # Resolve unsupported or uncertain predictions lexically.
    lexical = _lexical_language(text)

    if lexical is not None:
        return lexical

    # Preserve weak supported-language evidence.
    if fr > en:
        return "fr"

    if en > fr:
        return "en"

    return default


def detect_document_language(
    text: str,
    minimum: float = 0.6,
) -> str | None:
    """Return 'fr' or 'en' for a document, otherwise None."""
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException

    if not text or not text.strip():
        return None

    DetectorFactory.seed = 0

    try:
        best = detect_langs(text[:5000])[0]
    except LangDetectException:
        return None

    return (
        best.lang
        if best.lang in ("fr", "en") and best.prob >= minimum
        else None
    )
