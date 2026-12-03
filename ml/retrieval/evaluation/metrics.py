"""Retrieval metrics at document level.

A retriever returns chunks, but relevance is judged on `doc_id` (the same id in
French and English). A ranked list therefore contains doc_ids, possibly
repeated when several chunks of one document are retrieved. Repeats are
removed (first occurrence kept) before computing any metric.
"""
from __future__ import annotations

from typing import Iterable, Sequence


def unique(ranked: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for doc_id in ranked:
        if doc_id not in seen:
            seen.add(doc_id)
            out.append(doc_id)
    return out


def hit_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    """1 if at least one relevant document is in the top k, else 0."""
    return float(any(d in relevant for d in unique(ranked)[:k]))


def precision_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    """Share of the k slots filled by relevant documents."""
    top = unique(ranked)[:k]
    return sum(d in relevant for d in top) / k


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    """Share of all relevant documents found in the top k."""
    if not relevant:
        return 0.0
    top = unique(ranked)[:k]
    return sum(d in relevant for d in top) / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    """1 / rank of the first relevant document (0 if none is retrieved)."""
    for position, doc_id in enumerate(unique(ranked), start=1):
        if doc_id in relevant:
            return 1.0 / position
    return 0.0


def per_question_scores(
    ranked: Sequence[str], relevant: set[str], ks: Sequence[int] = (1, 3, 5, 10)
) -> dict[str, float]:
    """Every metric for ONE question (needed for confidence intervals)."""
    out: dict[str, float] = {}
    for k in ks:
        out[f"hit@{k}"] = hit_at_k(ranked, relevant, k)
        out[f"precision@{k}"] = precision_at_k(ranked, relevant, k)
        out[f"recall@{k}"] = recall_at_k(ranked, relevant, k)
    out["rr"] = reciprocal_rank(ranked, relevant)
    return out


def summarize(
    rankings: Sequence[Sequence[str]],
    relevants: Sequence[set[str]],
    ks: Sequence[int] = (1, 3, 5),
) -> dict[str, float]:
    """Average every metric over all questions (MRR = mean reciprocal rank)."""
    if len(rankings) != len(relevants):
        raise ValueError("rankings and relevants must have the same length")
    n = len(rankings)
    if n == 0:
        return {}
    out: dict[str, float] = {}
    for k in ks:
        out[f"hit@{k}"] = sum(hit_at_k(r, rel, k) for r, rel in zip(rankings, relevants)) / n
        out[f"precision@{k}"] = sum(precision_at_k(r, rel, k) for r, rel in zip(rankings, relevants)) / n
        out[f"recall@{k}"] = sum(recall_at_k(r, rel, k) for r, rel in zip(rankings, relevants)) / n
    out["mrr"] = sum(reciprocal_rank(r, rel) for r, rel in zip(rankings, relevants)) / n
    return out
