"""Query language detection, restricted to French and English."""
from __future__ import annotations

from .config import DEFAULT_LANGUAGE


def detect_language(text: str, default: str = DEFAULT_LANGUAGE) -> str:
    """Return "fr" or "en" for a query.

    langdetect can answer with other languages on very short texts (for example
    a product code), so we only compare the French and English probabilities
    and fall back to `default` when they are equal or missing.
    """
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException

    DetectorFactory.seed = 0  # makes the detection deterministic
    try:
        probs = {item.lang: item.prob for item in detect_langs(text)}
    except LangDetectException:
        return default
    fr, en = probs.get("fr", 0.0), probs.get("en", 0.0)
    if fr == en:
        return default
    return "fr" if fr > en else "en"


def detect_document_language(text: str, minimum: float = 0.6) -> str | None:
    """"fr" or "en" for a whole document, or None when it is neither (or too uncertain).

    Unlike detect_language, this does not force a choice between French and English: an
    Arabic or Spanish document must not be silently indexed as French.
    """
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException

    DetectorFactory.seed = 0
    try:
        best = detect_langs(text[:5000])[0]
    except LangDetectException:
        return None
    return best.lang if best.lang in ("fr", "en") and best.prob >= minimum else None
