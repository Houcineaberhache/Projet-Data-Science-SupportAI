"""ChromaDB vector index: build, open, query, verify.

One persistent collection holds one vector per chunk. Distances are cosine
(similarity = 1 - distance). The collection remembers which embedding model
created it, so vectors from two different models are never mixed.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

from .config import CHROMA_PATH, COLLECTION_NAME
from .models import Chunk

BATCH_SIZE = 256


def open_client(path: Path = CHROMA_PATH):
    import chromadb
    from chromadb.config import Settings

    Path(path).mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))


def _collection_names(client) -> set[str]:
    # depending on the version, list_collections returns names or collection objects
    return {c if isinstance(c, str) else c.name for c in client.list_collections()}


def _create_collection(client, name: str, model_name: str):
    metadata = {"embedding_model": model_name}
    try:
        # recent versions: the distance function is part of the configuration
        return client.create_collection(name=name, metadata=metadata,
                                        configuration={"hnsw": {"space": "cosine"}})
    except TypeError:
        # older versions: it is a metadata key
        return client.create_collection(name=name, metadata={**metadata, "hnsw:space": "cosine"})


def upsert_chunks(collection, chunks: Sequence[Chunk], embeddings: np.ndarray) -> None:
    """Add (or replace, by chunk id) chunks with their vectors, by batches."""
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start:start + BATCH_SIZE]
        collection.upsert(
            ids=[c.chunk_id for c in batch],
            embeddings=np.asarray(embeddings[start:start + BATCH_SIZE], dtype=float).tolist(),
            documents=[c.text for c in batch],
            metadatas=[c.chroma_metadata() for c in batch],
        )


def build_collection(
    chunks: Sequence[Chunk],
    embeddings: np.ndarray,
    model_name: str,
    path: Path = CHROMA_PATH,
    name: str = COLLECTION_NAME,
):
    """(Re)build the collection from scratch. Any previous index is replaced."""
    if len(chunks) != len(embeddings):
        raise ValueError(f"{len(chunks)} chunks but {len(embeddings)} embeddings")
    ids = [c.chunk_id for c in chunks]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate chunk_id: upsert would silently overwrite chunks")

    client = open_client(path)
    if name in _collection_names(client):
        client.delete_collection(name)
    collection = _create_collection(client, name, model_name)

    upsert_chunks(collection, chunks, embeddings)
    return collection


def open_collection(model_name: str, path: Path = CHROMA_PATH, name: str = COLLECTION_NAME):
    """Open the existing collection, checking that it was built with `model_name`."""
    client = open_client(path)
    if name not in _collection_names(client):
        raise RuntimeError(
            f"collection {name!r} not found in {path}. Build it first: python -m ml.retrieval.build_index"
        )
    collection = client.get_collection(name)
    built_with = (collection.metadata or {}).get("embedding_model")
    if built_with != model_name:
        raise RuntimeError(
            f"the index was built with {built_with!r} but {model_name!r} is configured. "
            "Rebuild it: python -m ml.retrieval.build_index"
        )
    return collection


def build_where(language: Optional[str] = None, filters: Optional[dict[str, Any]] = None) -> Optional[dict]:
    """Chroma `where` clause from a language and metadata filters (field -> value or list)."""
    conditions: list[dict] = []
    if language:
        conditions.append({"language": language})
    for field, allowed in (filters or {}).items():
        values = [allowed] if isinstance(allowed, str) else list(allowed)
        conditions.append({field: {"$in": values}})
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def chunk_from_stored(metadata: dict[str, Any], document: str) -> Chunk:
    """Rebuild a Chunk from what Chroma stores (None fields were dropped when storing)."""
    fields = {"section": None, "page": None, **metadata}
    return Chunk(**fields, text=document)


def query_collection(
    collection,
    query_embedding: Sequence[float],
    top_k: int = 5,
    language: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
) -> list[tuple[Chunk, float]]:
    """Nearest chunks as (chunk, cosine similarity), best first."""
    kwargs: dict[str, Any] = {
        "query_embeddings": [np.asarray(query_embedding, dtype=float).tolist()],
        "n_results": top_k,
        "include": ["documents", "metadatas", "distances"],
    }
    where = build_where(language, filters)
    if where:
        kwargs["where"] = where
    result = collection.query(**kwargs)
    return [
        (chunk_from_stored(meta, doc), 1.0 - float(dist))
        for doc, meta, dist in zip(result["documents"][0], result["metadatas"][0], result["distances"][0])
    ]


def verify_index(collection, chunks: Sequence[Chunk], embeddings: np.ndarray,
                 sample: int = 5, seed: int = 0) -> None:
    """Integrity checks. Raises RuntimeError at the first problem.

    1. the collection holds exactly one vector per chunk;
    2. sampled chunks find themselves among their nearest neighbours;
    3. the distances returned by Chroma equal 1 - cosine computed with numpy,
       which proves the index really uses the cosine distance.
    """
    if collection.count() != len(chunks):
        raise RuntimeError(f"index holds {collection.count()} vectors for {len(chunks)} chunks")
    index_of = {c.chunk_id: i for i, c in enumerate(chunks)}
    rng = np.random.default_rng(seed)
    for i in rng.choice(len(chunks), size=min(sample, len(chunks)), replace=False):
        result = collection.query(
            query_embeddings=[np.asarray(embeddings[i], dtype=float).tolist()],
            n_results=min(5, len(chunks)),
            include=["distances"],
        )
        ids, dists = result["ids"][0], result["distances"][0]
        if chunks[i].chunk_id not in ids[:3] or dists[0] > 1e-3:
            raise RuntimeError(f"{chunks[i].chunk_id} does not retrieve itself (got {ids[:3]})")
        for chunk_id, dist in zip(ids, dists):
            expected = 1.0 - float(np.dot(embeddings[i], embeddings[index_of[chunk_id]]))
            if abs(dist - expected) > 1e-3:
                raise RuntimeError(
                    f"distance {dist:.4f} != 1 - cosine {expected:.4f}: the index is not using cosine distance"
                )


def open_or_create_collection(model_name: str, path: Path, name: str):
    """Open a collection that must survive restarts (uploaded documents), creating it the first time."""
    client = open_client(path)
    if name not in _collection_names(client):
        return _create_collection(client, name, model_name)
    collection = client.get_collection(name)
    built_with = (collection.metadata or {}).get("embedding_model")
    if built_with != model_name:
        raise RuntimeError(f"collection {name!r} was built with {built_with!r}, not {model_name!r}")
    return collection


def list_chunks(collection) -> list[Chunk]:
    """Every chunk stored in a collection (text and metadata; the vectors are not needed)."""
    stored = collection.get(include=["documents", "metadatas"])
    return [chunk_from_stored(meta, doc) for meta, doc in zip(stored["metadatas"], stored["documents"])]


def delete_document(collection, doc_id: str) -> int:
    """Remove every chunk of a document. Returns how many were removed."""
    ids = collection.get(where={"doc_id": doc_id}, include=["metadatas"])["ids"]
    if ids:
        collection.delete(ids=ids)
    return len(ids)
