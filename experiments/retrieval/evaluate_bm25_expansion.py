
"""Compare baseline BM25 with targeted French query expansion.

Local retrieval-only benchmark. No LLM or Groq calls.
Does not modify the retrieval package or write result files.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ml.retrieval.benchmark_embeddings import load_dev_set
from ml.retrieval.config import ROOT
from ml.retrieval.data_loader import load_chunks
from ml.retrieval.bm25_retriever import BM25Retriever
from ml.retrieval.evaluation.metrics import per_question_scores, unique
from ml.rag.bm25_query_expansion import expand_bm25_query


KS = (1, 3, 5, 10)
QUESTIONS = ROOT / "ml" / "retrieval" / "evaluation" / "dev_set.jsonl"


def evaluate(retriever, questions, use_expansion: bool):
    scores = []
    details = []

    for item in questions:
        query = item["question"]

        if use_expansion:
            query = expand_bm25_query(
                query,
                language=item["language"],
            )

        results = retriever.search(
            query,
            top_k=50,
            language=item["language"],
        )

        ranked_docs = unique(result.chunk.doc_id for result in results)
        relevant_docs = set(item["relevant_doc_ids"])

        scores.append(per_question_scores(ranked_docs, relevant_docs, KS))

        first_rank = next(
            (
                rank
                for rank, doc_id in enumerate(ranked_docs, start=1)
                if doc_id in relevant_docs
            ),
            None,
        )

        details.append((item["qid"], first_rank))

    return scores, details


def mean_metric(scores, metric):
    return sum(row[metric] for row in scores) / len(scores)


def main():
    sys.stdout.reconfigure(encoding="utf-8")

    questions = load_dev_set(QUESTIONS)
    chunks, _ = load_chunks()
    retriever = BM25Retriever(chunks)

    baseline_scores, baseline_details = evaluate(
        retriever, questions, use_expansion=False
    )
    expanded_scores, expanded_details = evaluate(
        retriever, questions, use_expansion=True
    )

    print(f"\nQuestions: {len(questions)}")
    print("\nMetric              Baseline    Expansion    Difference")
    print("-" * 62)

    metrics = ["rr"] + [
        f"{name}@{k}"
        for k in KS
        for name in ("hit", "recall")
    ]

    for metric in metrics:
        baseline = mean_metric(baseline_scores, metric)
        expanded = mean_metric(expanded_scores, metric)

        print(
            f"{metric:18} {baseline:8.3f} "
            f"{expanded:11.3f} {expanded - baseline:+12.3f}"
        )

    print("\nQuestions whose first relevant document rank changed:")
    changes = 0

    for (qid, old_rank), (_, new_rank) in zip(
        baseline_details, expanded_details
    ):
        if old_rank != new_rank:
            changes += 1
            print(
                f"{qid}: {old_rank if old_rank is not None else 'not found'}"
                f" -> {new_rank if new_rank is not None else 'not found'}"
            )

    print(f"\nChanged rankings: {changes}/{len(questions)}")
    print("Benchmark completed. No files were written.")


if __name__ == "__main__":
    main()
