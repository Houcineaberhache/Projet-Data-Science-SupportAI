"""Build the ChromaDB vector index from the corpus.

    python -m ml.retrieval.build_index
    python -m ml.retrieval.build_index --model e5-small --path ml/retrieval/.chroma_small
    python -m ml.retrieval.build_index --query "How can I return my headphones?"

The index is rebuilt from scratch every time. Embeddings are cached on disk
(ml/retrieval/.cache), so rebuilding after the first run takes seconds.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

from .config import CHROMA_PATH, COLLECTION_NAME, EMBEDDING_MODEL
from .data_loader import load_chunks
from .embedding_models import CANDIDATES, encode_passages, encode_queries, load_model
from .vector_store import build_collection, query_collection, verify_index


def folder_size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file()) / 1e6


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=EMBEDDING_MODEL, choices=sorted(CANDIDATES))
    parser.add_argument("--path", type=Path, default=CHROMA_PATH)
    parser.add_argument("--query", help="run one query against the new index as a smoke test")
    args = parser.parse_args()

    chunks, report = load_chunks(strict=True)  # the index must never contain invalid chunks
    print(report)

    start = time.perf_counter()
    model, spec = load_model(args.model)
    embeddings, encode_seconds = encode_passages(model, spec, chunks)
    print(f"model: {spec['name']} | embeddings: {embeddings.shape} | "
          + ("from cache" if encode_seconds is None else f"encoded in {encode_seconds:.0f} s"))

    collection = build_collection(chunks, embeddings, spec["name"], path=args.path)
    verify_index(collection, chunks, embeddings)
    print(f"index OK: {collection.count()} vectors in collection {COLLECTION_NAME!r} "
          f"({folder_size_mb(args.path):.1f} MB) at {args.path}")
    print("vectors per language:", dict(Counter(c.language for c in chunks)))
    print("vectors per doc_type:", dict(Counter(c.doc_type for c in chunks)))
    print(f"total time: {time.perf_counter() - start:.0f} s")

    if args.query:
        q_emb = encode_queries(model, spec, [args.query])[0]
        print(f"\nquery: {args.query!r}")
        for chunk, similarity in query_collection(collection, q_emb, top_k=3):
            where = chunk.section or (f"page {chunk.page}" if chunk.page else chunk.unit_id)
            print(f"  [{similarity:.3f}] {chunk.doc_id} ({chunk.language}) {chunk.title} / {where}")


if __name__ == "__main__":
    main()
