"""Evaluate retrievers on a question set.

Metrics (document level, repeats removed): Hit@K, Precision@K, Recall@K, MRR, for
K = 1, 3, 5, 10, overall and per language, with 95% confidence intervals and
paired comparisons against the first retriever.

    python -m ml.retrieval.evaluation.evaluate
    python -m ml.retrieval.evaluation.evaluate --questions ml/retrieval/evaluation/test_set.jsonl
    python -m ml.retrieval.evaluation.evaluate --retrievers bm25 dense hybrid --baseline dense

Adding a retriever (for example the hybrid one) only needs one more entry in
`build_retrievers`.
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

from ..benchmark_embeddings import load_dev_set
from ..config import HYBRID_DENSE_WEIGHT, ROOT, RRF_K
from ..data_loader import load_chunks
from .metrics import per_question_scores, unique

KS = (1, 3, 5, 10)
RETRIEVE_TOP = 50  # chunks retrieved per question, then collapsed to distinct documents
DEFAULT_QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "dev_set.jsonl"
TUNING_SET = ROOT / "ml" / "retrieval" / "evaluation" / "tuning_set.jsonl"
OUT_DIR = ROOT / "experiments" / "retrieval"


@dataclass
class Evaluation:
    name: str
    scores: list[dict[str, float]]   # one dict of metrics per question
    rankings: list[list[str]]        # distinct doc_ids per question, best first
    latency_ms: float


def topic_of(qid: str) -> str:
    """Q01_en and Q01_fr are the same topic: they must be resampled together."""
    return qid.split("_")[0]


def bootstrap_ci(values: Sequence[float], groups: Sequence[str], n_boot: int = 2000,
                 seed: int = 0, alpha: float = 0.05) -> tuple[float, float]:
    """95% confidence interval of a mean, resampling topics (not single questions).

    The English and French versions of a question are not independent, so
    resampling them separately would make the interval look too narrow.
    """
    values = np.asarray(values, dtype=float)
    keys = sorted(set(groups))
    sums = np.array([sum(v for v, g in zip(values, groups) if g == k) for k in keys])
    counts = np.array([sum(1 for g in groups if g == k) for k in keys], dtype=float)
    picks = np.random.default_rng(seed).integers(0, len(keys), size=(n_boot, len(keys)))
    means = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    low, high = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return float(low), float(high)


def evaluate_retriever(name: str, retriever, questions: list[dict[str, Any]]) -> Evaluation:
    scores, rankings = [], []
    start = time.perf_counter()
    for item in questions:
        results = retriever.search(item["question"], top_k=RETRIEVE_TOP, language=item["language"])
        docs = unique(r.chunk.doc_id for r in results)
        rankings.append(docs)
        scores.append(per_question_scores(docs, set(item["relevant_doc_ids"]), KS))
    latency = 1000.0 * (time.perf_counter() - start) / max(len(questions), 1)
    return Evaluation(name, scores, rankings, latency)


def run_evaluation(retrievers: dict[str, Any], questions: list[dict[str, Any]]) -> list[Evaluation]:
    return [evaluate_retriever(name, r, questions) for name, r in retrievers.items()]


def column(evaluation: Evaluation, metric: str, mask: Optional[Sequence[bool]] = None) -> np.ndarray:
    values = np.array([s[metric] for s in evaluation.scores])
    return values if mask is None else values[np.asarray(mask)]


def build_retrievers(names: Sequence[str]) -> dict[str, Any]:
    from ..bm25_retriever import BM25Retriever
    from ..dense_retriever import DenseRetriever
    from ..hybrid_retriever import HybridRetriever

    unknown = set(names) - {"bm25", "dense", "hybrid"}
    if unknown:
        raise ValueError(f"unknown retriever(s) {sorted(unknown)}")
    chunks, _ = load_chunks()
    bm25 = BM25Retriever(chunks) if {"bm25", "hybrid"} & set(names) else None
    dense = DenseRetriever() if {"dense", "hybrid"} & set(names) else None
    built = {"bm25": bm25, "dense": dense}
    if "hybrid" in names:
        built["hybrid"] = HybridRetriever(  # the model and the index are shared
            [dense, bm25], weights=[HYBRID_DENSE_WEIGHT, 1.0], k=RRF_K)
    return {name: built[name] for name in names}


def summary_rows(evaluations: list[Evaluation], questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups = [topic_of(q["qid"]) for q in questions]
    langs = [q["language"] for q in questions]
    rows = []
    for ev in evaluations:
        low, high = bootstrap_ci(column(ev, "rr"), groups)
        row: dict[str, Any] = {"retriever": ev.name, "mrr": column(ev, "rr").mean(),
                               "mrr_ci_low": low, "mrr_ci_high": high}
        for k in KS:
            for metric in ("hit", "precision", "recall"):
                row[f"{metric}@{k}"] = column(ev, f"{metric}@{k}").mean()
        for lang in ("en", "fr"):
            mask = [l == lang for l in langs]
            if any(mask):
                row[f"mrr_{lang}"] = column(ev, "rr", mask).mean()
        row["query_ms"] = ev.latency_ms
        rows.append(row)
    return rows


def comparison_rows(evaluations: list[Evaluation], questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Paired differences against the first retriever, with confidence intervals."""
    groups = [topic_of(q["qid"]) for q in questions]
    base, rows = evaluations[0], []
    for ev in evaluations[1:]:
        for label, metric in (("MRR", "rr"), ("Hit@1", "hit@1"), ("Hit@3", "hit@3"),
                              ("Recall@5", "recall@5"), ("Recall@10", "recall@10")):
            diff = column(ev, metric) - column(base, metric)
            low, high = bootstrap_ci(diff, groups)
            rows.append({"comparison": f"{ev.name} - {base.name}", "metric": label,
                         "difference": diff.mean(), "ci_low": low, "ci_high": high,
                         "clear": low > 0 or high < 0})
    return rows


def print_summary(evaluations: list[Evaluation], questions: list[dict[str, Any]]) -> None:
    rows = summary_rows(evaluations, questions)
    print(f"\n{len(questions)} questions ({len({topic_of(q['qid']) for q in questions})} topics)\n")
    print(f"{'retriever':16} {'MRR [95% CI]':24} {'Hit@1':>6} {'Hit@3':>6} {'P@5':>6} "
          f"{'R@5':>6} {'R@10':>6} {'MRR en':>7} {'MRR fr':>7} {'ms':>7}")
    for r in rows:
        mrr = f"{r['mrr']:.3f} [{r['mrr_ci_low']:.3f}, {r['mrr_ci_high']:.3f}]"
        print(f"{r['retriever']:16} {mrr:24} {r['hit@1']:6.3f} {r['hit@3']:6.3f} {r['precision@5']:6.3f} "
              f"{r['recall@5']:6.3f} {r['recall@10']:6.3f} {r.get('mrr_en', float('nan')):7.3f} "
              f"{r.get('mrr_fr', float('nan')):7.3f} {r['query_ms']:7.1f}")


def print_comparisons(comparisons: list[dict[str, Any]]) -> None:
    print("\nPaired differences (95% CI). 'clear' means the interval does not contain 0:")
    for c in comparisons:
        flag = "clear" if c["clear"] else "not clear"
        print(f"  {c['comparison']:30} {c['metric']:10} {c['difference']:+.3f} "
              f"[{c['ci_low']:+.3f}, {c['ci_high']:+.3f}]  {flag}")


def print_report(evaluations: list[Evaluation], questions: list[dict[str, Any]],
                 baseline: Optional[str] = None) -> None:
    print_summary(evaluations, questions)
    base = next((e for e in evaluations if e.name == baseline), evaluations[0])
    comparisons = comparison_rows([base] + [e for e in evaluations if e is not base], questions)
    if comparisons:
        print_comparisons(comparisons)
    by_intent = intent_breakdown(evaluations, questions)
    if by_intent:
        names = [ev.name for ev in evaluations]
        print(f"\nMRR per intent\n{'intent':22} {'n':>4} {'docs':>5} " + " ".join(f"{n:>8}" for n in names))
        for r in by_intent:
            print(f"{r['intent']:22} {r['questions']:4} {r['acceptable_docs']:5} "
                  + " ".join(f"{r[n]:8.3f}" for n in names))


def intent_breakdown(evaluations: list[Evaluation], questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MRR per intent, when the questions carry an `intent` field (the test set does)."""
    if not all("intent" in q for q in questions):
        return []
    rows = []
    for intent in sorted({q["intent"] for q in questions}):
        mask = [q["intent"] == intent for q in questions]
        row: dict[str, Any] = {"intent": intent, "questions": sum(mask),
                               "acceptable_docs": len(next(q for q in questions if q["intent"] == intent)["relevant_doc_ids"])}
        for ev in evaluations:
            row[ev.name] = column(ev, "rr", mask).mean()
        rows.append(row)
    return rows


def write_csvs(evaluations: list[Evaluation], questions: list[dict[str, Any]],
               out_dir: Path, name: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = summary_rows(evaluations, questions)
    summary_path = out_dir / f"evaluation_{name}.csv"
    with open(summary_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    detail_path = out_dir / f"evaluation_{name}_questions.csv"
    with open(detail_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["retriever", "qid", "language", "question", "relevant", "first_relevant_rank", "top3"])
        for ev in evaluations:
            for item, docs in zip(questions, ev.rankings):
                relevant = set(item["relevant_doc_ids"])
                rank = next((i for i, d in enumerate(docs, 1) if d in relevant), "")
                writer.writerow([ev.name, item["qid"], item["language"], item["question"],
                                 " ".join(item["relevant_doc_ids"]), rank, " ".join(docs[:3])])
    print(f"\nsaved: {summary_path}\nsaved: {detail_path}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument("--retrievers", nargs="+", default=["bm25", "dense", "hybrid"],
                        choices=["bm25", "dense", "hybrid"])
    parser.add_argument("--baseline", help="retriever the others are compared with (default: the first)")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    questions = load_dev_set(args.questions)
    evaluations = run_evaluation(build_retrievers(args.retrievers), questions)
    print_report(evaluations, questions, args.baseline)
    write_csvs(evaluations, questions, args.out_dir, args.questions.stem)


if __name__ == "__main__":
    main()
