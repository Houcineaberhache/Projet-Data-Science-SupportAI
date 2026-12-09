"""Documents uploaded at run time (POST /index): chunking, storage, and search index updates.

Uploaded chunks live in their OWN ChromaDB collection (`novashop_uploads`), in a folder that must be
a persistent volume. The collection created at build time is never modified. BM25 cannot be updated
in place, so it is rebuilt (corpus + uploads) after each upload or removal: this takes well under a
second for a few thousand chunks.
"""
from __future__ import annotations

import threading
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import numpy as np

from .chunking import chunk_free_text
from .config import MAX_UPLOAD_CHARS, UPLOAD_CHUNK_WORDS, UPLOADS_COLLECTION
from .language import detect_document_language
from .models import Chunk
from .vector_store import delete_document, list_chunks, open_or_create_collection, upsert_chunks

UPLOAD_PREFIX = "upload:"
MAX_NAME_CHARS = 200
MIN_WORDS = 5


def upload_doc_id(doc_name: str) -> str:
    """doc_id of an uploaded document. The prefix keeps it apart from the corpus ids (POL-01...)."""
    return UPLOAD_PREFIX + doc_name


def clean_name(doc_name: str) -> str:
    name = (doc_name or "").strip()
    if not name or len(name) > MAX_NAME_CHARS:
        raise ValueError(f"doc_name must have 1 to {MAX_NAME_CHARS} characters")
    return name


def make_upload_chunks(doc_name: str, text: str, language: str, today: Optional[str] = None,
                       max_words: int = UPLOAD_CHUNK_WORDS) -> list[Chunk]:
    """Chunks of an uploaded document, in the same format as the corpus chunks."""
    today = today or date.today().isoformat()
    doc_id = upload_doc_id(doc_name)
    chunks = []
    for n, (section, part) in enumerate(chunk_free_text(text, max_words), start=1):
        chunks.append(Chunk(
            chunk_id=f"{doc_id}:{language}:text:s{n}:c1", doc_id=doc_id, language=language, chunk_index=1,
            title=doc_name, section=section, page=None, unit_type="section", unit_id=f"s{n}", format="text",
            source_path=doc_id, doc_type="upload", category="uploads", chunking_profile="runtime_upload",
            version="1", effective_date=today, text=part, word_count=len(part.split()),
        ))
    return chunks


class UploadStore:
    """The persistent part: uploaded chunks and their vectors."""

    def __init__(self, path: Path, model_name: str, collection=None) -> None:
        self.collection = collection if collection is not None else open_or_create_collection(
            model_name, Path(path) / "chroma", UPLOADS_COLLECTION)

    def chunks(self) -> list[Chunk]:
        return list_chunks(self.collection)

    def replace(self, doc_id: str, chunks: Sequence[Chunk], embeddings: np.ndarray) -> int:
        """Store a document, replacing the previous version. Returns how many chunks it replaced."""
        removed = delete_document(self.collection, doc_id)
        upsert_chunks(self.collection, chunks, embeddings)
        return removed

    def remove(self, doc_id: str) -> int:
        return delete_document(self.collection, doc_id)

    def documents(self) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for chunk in self.chunks():
            info = grouped.setdefault(chunk.doc_id, {"doc_name": chunk.title, "language": chunk.language, "chunks": 0})
            info["chunks"] += 1
        return sorted(grouped.values(), key=lambda d: d["doc_name"])


class RuntimeIndexer:
    """Adds and removes documents while the service is running."""

    def __init__(self, store: UploadStore, bm25, base_chunks: Sequence[Chunk],
                 embed: Callable[[Sequence[Chunk], Any], np.ndarray], search_lock: threading.Lock) -> None:
        self.store, self.bm25, self.base_chunks = store, bm25, list(base_chunks)
        self._embed = embed              # embed(chunks, lock): vectors; holds `lock` batch by batch
        self._search_lock = search_lock  # searches hold it too
        self._index_lock = threading.Lock()  # one upload or removal at a time

    def refresh_bm25(self) -> None:
        self.bm25.rebuild(self.base_chunks + self.store.chunks())

    def index(self, doc_name: str, text: str, language: str = "auto") -> dict[str, Any]:
        name = clean_name(doc_name)
        if len(text) > MAX_UPLOAD_CHARS:
            raise ValueError(f"text is too long ({len(text)} characters, maximum {MAX_UPLOAD_CHARS})")
        if len(text.split()) < MIN_WORDS:
            raise ValueError(f"text is too short: at least {MIN_WORDS} words are needed")
        if language == "auto":
            language = detect_document_language(text)
            if language is None:
                raise ValueError("the language of the document is not French or English, or could not be "
                                 "decided: send 'language': 'fr' or 'en'")
        elif language not in ("fr", "en"):
            raise ValueError("language must be 'auto', 'fr' or 'en'")

        chunks = make_upload_chunks(name, text, language)
        with self._index_lock:
            embeddings = self._embed(chunks, self._search_lock)  # slow part: searches can interleave
            with self._search_lock:
                removed = self.store.replace(upload_doc_id(name), chunks, embeddings)
                self.refresh_bm25()
        return {"doc_name": name, "chunks_added": len(chunks), "chunks_replaced": removed,
                "replaced": removed > 0, "language": language}

    def delete(self, doc_name: str) -> dict[str, Any]:
        name = clean_name(doc_name)
        with self._index_lock, self._search_lock:
            removed = self.store.remove(upload_doc_id(name))
            if removed:
                self.refresh_bm25()
        if not removed:
            raise KeyError(name)
        return {"doc_name": name, "chunks_removed": removed}

    def documents(self) -> list[dict[str, Any]]:
        with self._search_lock:
            return self.store.documents()
