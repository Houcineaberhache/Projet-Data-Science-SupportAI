"""Paths and defaults for the retrieval module."""
import os
from pathlib import Path

# ml/retrieval/config.py -> repository root is two levels up from this folder
ROOT = Path(__file__).resolve().parents[2]

DOCUMENTS_JSONL = ROOT / "data" / "processed" / "extracted" / "documents.jsonl"
SOURCE_MANIFEST = ROOT / "data" / "source_manifest.csv"

LANGUAGES = ("fr", "en")
DEFAULT_LANGUAGE = "fr"  # used when the language of a query cannot be decided

# Vector index (ChromaDB). The folder is rebuilt by build_index.py and never committed.
# RETRIEVAL_CHROMA_PATH lets Docker point it to a volume.
CHROMA_PATH = Path(os.getenv("RETRIEVAL_CHROMA_PATH", ROOT / "ml" / "retrieval" / ".chroma"))
COLLECTION_NAME = "novashop_kb"

# Key of the chosen model in embedding_models.CANDIDATES (see docs/retrieval_model_selection.md)
EMBEDDING_MODEL = "e5-base"

# How chunks are cut: "page" (as extracted) or "section" (PDF documents cut at their numbered
# headings). "section" won the comparison on the dev set (see docs/retrieval_tuning.md).
# Docker can override it.
CHUNKING = os.getenv("RETRIEVAL_CHUNKING", "section")
