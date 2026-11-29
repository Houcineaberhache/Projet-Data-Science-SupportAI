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
