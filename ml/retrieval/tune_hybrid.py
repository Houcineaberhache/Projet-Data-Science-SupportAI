"""Tune the hybrid retriever (weighted Reciprocal Rank Fusion) on the TUNING set.

    python -m ml.retrieval.tune_hybrid

BM25 and dense search are run ONCE per question and their results are kept in memory
(`Replay`), so many fusion settings can be compared in seconds:
  - weight of the dense retriever (BM25 has weight 1): the stronger retriever may deserve more say;
  - the RRF constant k: a small k gives more importance to the very first ranks.
"""
from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path
from typing import Any, Optional

from .benchmark_embeddings import load_dev_set
from .bm25_retriever import BM25Retriever
from .data_loader import load_chunks
from .dense_retriever import DenseRetriever
from .evaluation.evaluate import (
    TUNING_SET, Evaluation, column, comparison_rows, evaluate_retriever, print_comparisons, print_summary,
)
from .hybrid_retriever import HybridRetriever

DENSE_WEIGHTS = (1.0, 1.5, 2.0, 3.0, 4.0)
RRF_KS = (10, 30, 60)
CANDIDATES = 50


class Replay:
    """Serves search results computed beforehand, so fusion settings can be compared quickly."""

    def __init__(self, retriever, questions: list[dict[str, Any]], top: int = CANDIDATES) -> None:
        self.retriever = retriever
        self.cache = {
            (q["question"], q["language"]): retriever.search(q["question"], top_k=top, language=q["language"])
            for q in questions
        }

    def resolve_language(self, query: str, language: str = "auto") -> str:
        return self.retriever.resolve_language(query, language)

    def search(self, query: str, top_k: int = 5, language: str = "auto",
               filters: Optional[dict[str, Any]] = None):
        return self.cache[(query, language)][:top_k]


def fusion_name(weight: float, k: int) -> str:
    return f"rrf dense*{weight:g} k={k}"


def grid() -> list[tuple[float, int]]:
    return list(itertools.product(DENSE_WEIGHTS, RRF_KS))


def run_fusions(dense, bm25, questions, settings) -> dict[str, Evaluation]:
    return {
        fusion_name(w, k): evaluate_retriever(
            fusion_name(w, k), HybridRetriever([dense, bm25], weights=[w, 1.0], k=k, candidates=CANDIDATES), questions)
        for w, k in settings
    }


def mean_rr(evaluation: Evaluation) -> float:
    return float(column(evaluation, "rr").mean())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=Path, default=TUNING_SET)
    args = parser.parse_args()

    questions = load_dev_set(args.questions)
    chunks, report = load_chunks()
    print(report)
    print("searching once with each retriever (about a minute)...")
    bm25, dense = Replay(BM25Retriever(chunks), questions), Replay(DenseRetriever(), questions)

    dense_alone = evaluate_retriever("dense alone", dense, questions)
    bm25_alone = evaluate_retriever("bm25 alone", bm25, questions)
    fusions = run_fusions(dense, bm25, questions, grid())
    default = fusions[fusion_name(1.0, 60)]  # the plain hybrid evaluated before

    ranked = sorted(fusions.values(), key=mean_rr, reverse=True)
    shown = [bm25_alone, dense_alone] + ranked[:6] + ([default] if default not in ranked[:6] else [])
    print(f"\n{len(fusions)} fusion settings. References, the 6 best by MRR, and the plain hybrid:")
    print_summary(shown, questions)

    best = ranked[0]
    print(f"\nBest fusion ({best.name}) against dense alone, and against the plain hybrid:")
    print_comparisons(comparison_rows([dense_alone, best], questions))
    print_comparisons([r for r in comparison_rows([default, best], questions) if r["metric"] in ("MRR", "Hit@1", "Hit@3")])
    print("Beware: this is the best of many settings, so it is optimistic. Confirm on the test set.")


if __name__ == "__main__":
    main()
