"""Text preprocessing for the lexical (BM25) index.

Pipeline for one text and one language:
    lowercase -> split into words -> drop stopwords -> stem -> remove accents

The same function is used for documents and for queries, so both sides always
end up in the same "vocabulary".
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Stopwords are written without accents because they are compared to the
# accent-stripped word. Negations (not, no, pas, non, sans...) are kept on
# purpose: in customer support they change the meaning ("non recu").
STOPWORDS = {
    "en": {
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from",
        "has", "have", "how", "i", "if", "in", "is", "it", "its", "me", "my",
        "of", "on", "or", "our", "so", "that", "the", "their", "there", "these",
        "this", "those", "to", "was", "we", "were", "what", "when", "where",
        "which", "who", "why", "will", "with", "you", "your", "can", "do",
        "does", "did", "am", "about", "into", "than", "then", "they", "them",
        "would", "could", "should", "any", "all",
    },
    "fr": {
        "le", "la", "les", "un", "une", "des", "du", "de", "et", "ou", "au",
        "aux", "en", "dans", "par", "pour", "sur", "avec", "sous", "ce", "ces",
        "cet", "cette", "qui", "que", "quoi", "dont", "est", "sont", "etre",
        "ete", "suis", "sommes", "etes", "ai", "as", "avons", "avez", "ont",
        "il", "elle", "ils", "elles", "on", "nous", "vous", "je", "tu", "me",
        "te", "se", "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses",
        "notre", "votre", "nos", "vos", "leur", "leurs", "qu", "y", "comment",
        "quand", "quel", "quelle", "quels", "quelles", "combien", "mais",
        "donc", "car", "si", "puis",
    },
}

_SNOWBALL_NAMES = {"fr": "french", "en": "english"}

# A word, or several words joined by hyphens (product codes like SM-101).
_TOKEN_RE = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@lru_cache(maxsize=None)
def _stemmer(language: str):
    from nltk.stem.snowball import SnowballStemmer

    return SnowballStemmer(_SNOWBALL_NAMES[language])


@lru_cache(maxsize=100_000)
def _stem(word: str, language: str) -> str:
    return _stemmer(language).stem(word)


def tokenize(text: str, language: str, stem: bool = True) -> list[str]:
    """Turn a text into the list of tokens used by BM25."""
    if language not in STOPWORDS:
        raise ValueError(f"unsupported language {language!r}")
    stopwords = STOPWORDS[language]

    text = unicodedata.normalize("NFC", text).casefold()
    text = text.replace("\u2019", " ").replace("'", " ")  # l'ecouteur -> l ecouteur

    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        parts = raw.split("-")
        # "sm-101" is kept whole AND split, so "sm-101" and "101" both match
        pieces = [raw] + parts if len(parts) > 1 else [raw]
        for piece in pieces:
            plain = strip_accents(piece)
            if len(plain) == 1 and plain.isalpha():
                continue
            if plain in stopwords:
                continue
            if stem and not any(ch.isdigit() for ch in plain):
                piece = _stem(piece, language)
            tokens.append(strip_accents(piece))
    return tokens
