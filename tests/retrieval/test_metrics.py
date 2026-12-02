from ml.retrieval.evaluation.metrics import (
    hit_at_k, precision_at_k, recall_at_k, reciprocal_rank, summarize, unique,
)


def test_unique_keeps_first_occurrence():
    assert unique(["A", "B", "A", "C", "B"]) == ["A", "B", "C"]


def test_hit_and_reciprocal_rank():
    ranked = ["X", "A", "Y"]
    assert hit_at_k(ranked, {"A"}, 1) == 0.0
    assert hit_at_k(ranked, {"A"}, 2) == 1.0
    assert reciprocal_rank(ranked, {"A"}) == 0.5
    assert reciprocal_rank(ranked, {"Z"}) == 0.0


def test_repeated_documents_do_not_inflate_precision():
    # three chunks of the same relevant document count once
    assert precision_at_k(["A", "A", "A", "B"], {"A"}, 3) == 1 / 3


def test_precision_and_recall_with_several_relevant_documents():
    ranked = ["A", "X", "B", "Y"]
    relevant = {"A", "B", "C"}
    assert precision_at_k(ranked, relevant, 4) == 0.5
    assert recall_at_k(ranked, relevant, 4) == 2 / 3


def test_summarize_averages_over_questions():
    rankings = [["A", "B"], ["X", "B"]]
    relevants = [{"A"}, {"B"}]
    result = summarize(rankings, relevants, ks=(1, 2))
    assert result["hit@1"] == 0.5
    assert result["hit@2"] == 1.0
    assert result["mrr"] == (1.0 + 0.5) / 2
