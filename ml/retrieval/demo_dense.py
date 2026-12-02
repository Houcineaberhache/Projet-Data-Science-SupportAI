"""Compare BM25 and dense retrieval on the real corpus.

Run from the repository root (the index must exist: python -m ml.retrieval.build_index):
    python -m ml.retrieval.demo_dense                      # a few hand-picked questions
    python -m ml.retrieval.demo_dense --query "your question" --top-k 3
    python -m ml.retrieval.demo_dense --evaluate           # the 50 dev questions
"""
from __future__ import annotations

import argparse
import sys
import time

from .benchmark_embeddings import RETRIEVE_TOP, load_dev_set, print_table, score_rankings
from .bm25_retriever import BM25Retriever
from .data_loader import load_chunks
from .dense_retriever import DenseRetriever

QUERIES = [
    "How can I return my headphones?",         # BM25 returned the audio guide instead of the policy
    "When will I get my money back after returning an item?",  # vocabulary gap: money back / refund
    "On m'a envoyé le mauvais article.",       # only source: a big policy page
    "Comment retourner un produit ?",
    "delai de livraison a Casablanca",
    "SM-101 prix",                             # exact product code: BM25's strength
]


def show(label: str, results) -> None:
    print(f"  {label}")
    for r in results:
        c = r.chunk
        where = c.section or (f"page {c.page}" if c.page else c.unit_id)
        print(f"    {r.rank}. [{r.score:6.3f}] {c.doc_id} ({c.language}) {c.title} / {where}")


def evaluate(bm25: BM25Retriever, dense: DenseRetriever) -> None:
    dev = load_dev_set()
    rows = []
    for name, retriever in (("bm25", bm25), ("dense (e5-base, chroma)", dense)):
        start = time.perf_counter()
        rankings = [
            [r.chunk.doc_id for r in retriever.search(it["question"], top_k=RETRIEVE_TOP, language=it["language"])]
            for it in dev
        ]
        ms = 1000.0 * (time.perf_counter() - start) / len(dev)
        rows.append({"model": name, "query_ms": ms, **score_rankings(dev, rankings)})
    print(f"\n{len(dev)} dev questions")
    print_table(rows)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--query")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--language", default="auto", choices=["auto", "fr", "en"])
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args()

    chunks, _ = load_chunks()
    bm25 = BM25Retriever(chunks)
    dense = DenseRetriever()
    if dense.collection.count() != len(chunks):
        sys.exit(f"the index holds {dense.collection.count()} vectors but the corpus has "
                 f"{len(chunks)} chunks: rebuild it with python -m ml.retrieval.build_index")

    if args.evaluate:
        evaluate(bm25, dense)
        return

    for query in [args.query] if args.query else QUERIES:
        lang = dense.resolve_language(query, args.language)
        print(f"\n=== {query!r}  (language: {lang})")
        show("BM25", bm25.search(query, top_k=args.top_k, language=lang))
        show("DENSE", dense.search(query, top_k=args.top_k, language=lang))


if __name__ == "__main__":
    main()
