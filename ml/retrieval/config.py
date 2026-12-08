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

# BM25 parameters. k1 = 2.0 (instead of the usual 1.5) gave a small, clear gain on the tuning set
# (MRR +0.014); b = 0.75 is kept, since 0.5 to 0.9 made no difference. See docs/retrieval_tuning.md.
BM25_K1 = 2.0
BM25_B = 0.75

# Hybrid retrieval: Reciprocal Rank Fusion of the dense and BM25 retrievers. Any dense weight
# from 2 to 4 gave the same MRR on the tuning set (a plateau, 0.791 to 0.794), so the middle
# is used; k = 60 is the usual RRF constant. See docs/retrieval_tuning.md.
HYBRID_DENSE_WEIGHT = 3.0
RRF_K = 60

# Retrieval mode used by the API when a request does not choose one: "hybrid", "dense" or "bm25".
DEFAULT_MODE = os.getenv("RETRIEVAL_MODE", "hybrid")

# Documents uploaded at run time (POST /index). The folder must be a persistent volume in Docker.
UPLOADS_PATH = Path(os.getenv("RETRIEVAL_UPLOADS_PATH", ROOT / "ml" / "retrieval" / ".uploads"))
UPLOADS_COLLECTION = "novashop_uploads"
UPLOAD_CHUNK_WORDS = 180      # target size of a chunk of an uploaded document
MAX_UPLOAD_CHARS = 500_000    # about 80 000 words
# If set, /index requests must send it in the X-Admin-Key header.
ADMIN_KEY = os.getenv("RETRIEVAL_ADMIN_KEY", "")
