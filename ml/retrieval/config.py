"""Paths and defaults for the retrieval module."""
from pathlib import Path

# ml/retrieval/config.py -> repository root is two levels up from this folder
ROOT = Path(__file__).resolve().parents[2]

DOCUMENTS_JSONL = ROOT / "data" / "processed" / "extracted" / "documents.jsonl"
SOURCE_MANIFEST = ROOT / "data" / "source_manifest.csv"

LANGUAGES = ("fr", "en")
DEFAULT_LANGUAGE = "fr"  # used when the language of a query cannot be decided
