"""Embedding models: candidates, loading and encoding.

Shared by the benchmark and by the indexing pipeline, so that the text which is
indexed is exactly the text which was benchmarked.
"""
from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Optional

import numpy as np

from .config import ROOT
from .models import Chunk

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

CACHE_DIR = ROOT / "ml" / "retrieval" / ".cache"
MAX_SEQ_CAP = 512

# e5 models were trained with these prefixes: forgetting them lowers quality.
CANDIDATES: dict[str, dict[str, str]] = {
    "minilm": {"name": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
               "query_prefix": "", "passage_prefix": ""},
    "e5-small": {"name": "intfloat/multilingual-e5-small",
                 "query_prefix": "query: ", "passage_prefix": "passage: "},
    "e5-base": {"name": "intfloat/multilingual-e5-base",
                "query_prefix": "query: ", "passage_prefix": "passage: "},
    "bge-m3": {"name": "BAAI/bge-m3", "query_prefix": "", "passage_prefix": ""},
}


def chunk_text(chunk: Chunk) -> str:
    """Text that is embedded: document title + chunk text."""
    return f"{chunk.title}\n{chunk.text}"


def load_model(key: str) -> tuple[Any, dict[str, str]]:
    """Load a SentenceTransformer by candidate key. Returns (model, spec)."""
    from sentence_transformers import SentenceTransformer

    spec = CANDIDATES[key]
    model = SentenceTransformer(spec["name"])
    model.max_seq_length = min(model.max_seq_length, MAX_SEQ_CAP)
    return model, spec


def encode_passages(model, spec: dict[str, str], chunks: list[Chunk]) -> tuple[np.ndarray, Optional[float]]:
    """Embeddings of every chunk, cached on disk. Returns (embeddings, seconds or None if cached)."""
    texts = [spec["passage_prefix"] + chunk_text(c) for c in chunks]
    digest = hashlib.sha1((spec["name"] + "\n".join(texts)).encode("utf-8")).hexdigest()[:10]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{spec['name'].split('/')[-1]}-{digest}.npy"
    if path.exists():
        return np.load(path), None
    start = time.perf_counter()
    emb = model.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=True)
    seconds = time.perf_counter() - start
    np.save(path, emb)
    return emb, seconds


def encode_queries(model, spec: dict[str, str], queries: list[str]) -> np.ndarray:
    return model.encode([spec["query_prefix"] + q for q in queries],
                        batch_size=16, normalize_embeddings=True)
