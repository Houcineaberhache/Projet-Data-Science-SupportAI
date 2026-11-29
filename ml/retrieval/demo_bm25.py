"""Quick manual check of the BM25 baseline on the real corpus.

Run from the repository root:
    python -m ml.retrieval.demo_bm25
    python -m ml.retrieval.demo_bm25 --query "delai de livraison" --top-k 3
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter

from .bm25_retriever import BM25Retriever
from .data_loader import load_chunks

DEFAULT_QUERIES = [
    "Comment retourner un produit ?",
    "How can I return my headphones?",
    "delai de livraison a Casablanca",
    "how long is the warranty on a smartphone?",
    "SM-101 prix",
    "remboursement apres annulation",
]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # French accents on Windows consoles
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", help="run a single query")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--language", default="auto", choices=["auto", "fr", "en"])
    args = parser.parse_args()

    chunks, report = load_chunks(strict=False)
    print(report)
    for example in report.invalid_examples:
        print("  invalid record ->", example)
    print("chunks per language:", dict(Counter(c.language for c in chunks)))
    retriever = BM25Retriever(chunks)

    for query in [args.query] if args.query else DEFAULT_QUERIES:
        lang = retriever.resolve_language(query, args.language)
        print(f"\n=== {query!r}  (language: {lang})")
        results = retriever.search(query, top_k=args.top_k, language=lang)
        if not results:
            print("   no result")
        for r in results:
            c = r.chunk
            where = c.section or (f"page {c.page}" if c.page else c.unit_id)
            preview = c.text.replace("\n", " ")[:110]
            print(f"  {r.rank}. [{r.score:6.2f}] {c.doc_id} ({c.language}) {c.title} / {where}")
            print(f"       {preview}")


if __name__ == "__main__":
    main()
