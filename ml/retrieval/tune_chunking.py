"""Compare chunking strategies on a question set (use the DEV set while tuning).

    python -m ml.retrieval.tune_chunking                       # page (baseline) vs section
    python -m ml.retrieval.tune_chunking --questions ml/retrieval/evaluation/test_set.jsonl

For each strategy it builds BM25 and a dense index (in ml/retrieval/.experiments, never the
real index), evaluates both, and reports paired differences against the first strategy.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .benchmark_embeddings import load_dev_set
from .bm25_retriever import BM25Retriever
from .chunking import STRATEGIES
from .config import EMBEDDING_MODEL, ROOT
from .data_loader import load_chunks
from .dense_retriever import DenseRetriever
from .embedding_models import encode_passages, load_model
from .evaluation.evaluate import (
    DEFAULT_QUESTIONS, comparison_rows, evaluate_retriever, print_comparisons, print_summary,
)
from .vector_store import build_collection

EXPERIMENTS_DIR = ROOT / "ml" / "retrieval" / ".experiments"


def describe(strategy: str, chunks) -> str:
    words = sorted(len(c.text.split()) for c in chunks)
    pdf = [c for c in chunks if c.format == "pdf"]
    return (f"{strategy:8} {len(chunks):4} chunks | median {words[len(words) // 2]} words, max {words[-1]} | "
            f"PDF documents: {len(pdf)} chunks")


def build_dense(chunks, strategy: str, model, spec) -> DenseRetriever:
    embeddings, seconds = encode_passages(model, spec, chunks)
    if seconds is not None:
        print(f"  encoded the new texts in {seconds:.0f} s")
    collection = build_collection(chunks, embeddings, spec["name"], path=EXPERIMENTS_DIR / strategy)
    return DenseRetriever(model=model, spec=spec, collection=collection, warmup=False)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunkings", nargs="+", default=list(STRATEGIES), choices=list(STRATEGIES),
                        help="the first one is the baseline")
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument("--no-dense", action="store_true", help="BM25 only (faster)")
    args = parser.parse_args()

    questions = load_dev_set(args.questions)
    model = spec = None
    if not args.no_dense:
        model, spec = load_model(EMBEDDING_MODEL)

    evaluations: dict[tuple[str, str], Any] = {}
    for strategy in args.chunkings:
        chunks, _ = load_chunks(chunking=strategy)
        print(describe(strategy, chunks))
        print("  per format:", dict(Counter(c.format for c in chunks)))
        evaluations[("bm25", strategy)] = evaluate_retriever(f"bm25@{strategy}", BM25Retriever(chunks), questions)
        if not args.no_dense:
            evaluations[("dense", strategy)] = evaluate_retriever(
                f"dense@{strategy}", build_dense(chunks, strategy, model, spec), questions)

    print_summary(list(evaluations.values()), questions)
    baseline = args.chunkings[0]
    for kind in ("bm25", "dense"):
        for strategy in args.chunkings[1:]:
            if (kind, strategy) in evaluations:
                print_comparisons(comparison_rows(
                    [evaluations[(kind, baseline)], evaluations[(kind, strategy)]], questions))


if __name__ == "__main__":
    main()
