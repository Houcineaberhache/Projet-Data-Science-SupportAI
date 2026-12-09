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


def _text_key(model_name: str, text: str) -> str:
    return hashlib.sha1((model_name + "\x00" + text).encode("utf-8")).hexdigest()


def _load_store(path) -> dict[str, np.ndarray]:
    if not path.exists():
        return {}
    data = np.load(path)
    return dict(zip(data["keys"].tolist(), data["vectors"]))


def _save_store(path, store: dict[str, np.ndarray]) -> None:
    np.savez(path, keys=np.array(list(store), dtype=str), vectors=np.stack(list(store.values())))


def encode_passages(model, spec: dict[str, str], chunks: list[Chunk]) -> tuple[np.ndarray, Optional[float]]:
    """Embeddings of every chunk. Returns (embeddings, seconds spent encoding or None if nothing was encoded).

    Vectors are cached on disk PER TEXT: changing the chunking only encodes the texts that are new.
    """
    texts = [spec["passage_prefix"] + chunk_text(c) for c in chunks]
    keys = [_text_key(spec["name"], t) for t in texts]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    slug = spec["name"].split("/")[-1]
    store_path = CACHE_DIR / f"{slug}-vectors.npz"
    store = _load_store(store_path)

    # import the whole-corpus cache written by the first benchmark runs, if it is still there
    digest = hashlib.sha1((spec["name"] + "\n".join(texts)).encode("utf-8")).hexdigest()[:10]
    legacy = CACHE_DIR / f"{slug}-{digest}.npy"
    if legacy.exists() and any(k not in store for k in keys):
        legacy_vectors = np.load(legacy)
        if len(legacy_vectors) == len(texts):
            for key, vector in zip(keys, legacy_vectors):
                store.setdefault(key, vector)
            _save_store(store_path, store)

    missing = [i for i, key in enumerate(keys) if key not in store]
    seconds: Optional[float] = None
    if missing:
        start = time.perf_counter()
        encoded = model.encode([texts[i] for i in missing], batch_size=16,
                               normalize_embeddings=True, show_progress_bar=True)
        seconds = time.perf_counter() - start
        for i, vector in zip(missing, encoded):
            store[keys[i]] = vector
        _save_store(store_path, store)
    return np.stack([store[key] for key in keys]), seconds


def embed_chunks(model, spec: dict[str, str], chunks: list[Chunk], batch_size: int = 4, guard=None) -> np.ndarray:
    """Vectors of new chunks (no disk cache). `guard` (a lock) is held during each batch only,
    so searches can run between two batches of a long document."""
    from contextlib import nullcontext

    guard = guard if guard is not None else nullcontext()
    texts = [spec["passage_prefix"] + chunk_text(c) for c in chunks]
    parts = []
    for start in range(0, len(texts), batch_size):
        with guard:
            parts.append(model.encode(texts[start:start + batch_size], batch_size=batch_size,
                                      normalize_embeddings=True, show_progress_bar=False))
    return np.concatenate(parts) if parts else np.zeros((0, 0), dtype=np.float32)


def encode_queries(model, spec: dict[str, str], queries: list[str]) -> np.ndarray:
    return model.encode([spec["query_prefix"] + q for q in queries],
                        batch_size=16, normalize_embeddings=True)
