"""Tune the BM25 parameters on the TUNING set.

    python -m ml.retrieval.tune_bm25

Grid: k1 (term-frequency saturation), b (length normalisation), whether the title is added to
the indexed text, and whether words are stemmed. Each configuration is compared with the
default one. With dozens of configurations, the best one is partly luck: a gain is only
trusted if its interval excludes 0, and it must then be confirmed on the test set.
"""
from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path
from typing import Any

from .benchmark_embeddings import load_dev_set
from .bm25_retriever import BM25Retriever
from .data_loader import load_chunks
from .evaluation.evaluate import (
    OUT_DIR, TUNING_SET, Evaluation, column, comparison_rows, evaluate_retriever,
    print_comparisons, print_summary,
)

K1_VALUES = (0.9, 1.2, 1.5, 2.0)
B_VALUES = (0.5, 0.75, 0.9)
DEFAULT = {"k1": 1.5, "b": 0.75, "use_title": True, "stem": True}  # the values used so far


def name_of(config: dict[str, Any]) -> str:
    return f"k1={config['k1']} b={config['b']} title={int(config['use_title'])} stem={int(config['stem'])}"


def grid() -> list[dict[str, Any]]:
    return [{"k1": k1, "b": b, "use_title": t, "stem": s}
            for k1, b, t, s in itertools.product(K1_VALUES, B_VALUES, (True, False), (True, False))]


def run_grid(chunks, questions, configs) -> dict[str, Evaluation]:
    evaluations = {}
    for config in configs:
        retriever = BM25Retriever(chunks, stem=config["stem"], use_title=config["use_title"],
                                  k1=config["k1"], b=config["b"])
        evaluations[name_of(config)] = evaluate_retriever(name_of(config), retriever, questions)
    return evaluations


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
    evaluations = run_grid(chunks, questions, grid())
    default = evaluations[name_of(DEFAULT)]

    ranked = sorted(evaluations.values(), key=mean_rr, reverse=True)
    print(f"\n{len(ranked)} configurations. The 8 best by MRR, and the default:")
    shown = ranked[:8] + ([default] if default not in ranked[:8] else [])
    print_summary(shown, questions)

    print("\nEffect of each choice alone (everything else at the default):")
    for label, change in (("no title in the text", {"use_title": False}), ("no stemming", {"stem": False})):
        other = evaluations[name_of({**DEFAULT, **change})]
        print(f"\n[{label}]")
        print_comparisons([r for r in comparison_rows([default, other], questions) if r["metric"] in ("MRR", "Hit@1")])

    best = ranked[0]
    if best is not default:
        print(f"\nBest configuration ({best.name}) against the default:")
        print_comparisons(comparison_rows([default, best], questions))
        print("Beware: this is the best of many tries, so it is optimistic. Confirm on the test set.")


if __name__ == "__main__":
    main()
