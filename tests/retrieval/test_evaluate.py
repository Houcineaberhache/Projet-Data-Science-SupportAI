import csv

import pytest

from ml.retrieval.evaluation.evaluate import (
    bootstrap_ci, comparison_rows, run_evaluation, summary_rows, topic_of, write_csvs,
)
from ml.retrieval.evaluation.metrics import per_question_scores
from ml.retrieval.models import Chunk
from ml.retrieval.results import SearchResult


def make_chunk(doc_id: str) -> Chunk:
    return Chunk(
        chunk_id=f"{doc_id}:en:docx:s1:c1", doc_id=doc_id, language="en", chunk_index=1, title="t",
        section=None, page=None, unit_type="section", unit_id="s1", format="docx", source_path="x",
        doc_type="faq", category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text="text", word_count=1,
    )


class FakeRetriever:
    """Returns a fixed list of doc_ids per question."""

    def __init__(self, answers: dict[str, list[str]]):
        self.answers = answers

    def search(self, query, top_k=5, language="auto", filters=None):
        return [SearchResult(rank=i, score=1.0 / i, chunk=make_chunk(d))
                for i, d in enumerate(self.answers[query], 1)]


QUESTIONS = [
    {"qid": "Q1_en", "language": "en", "question": "a", "relevant_doc_ids": ["A"]},
    {"qid": "Q1_fr", "language": "fr", "question": "a-fr", "relevant_doc_ids": ["A"]},
    {"qid": "Q2_en", "language": "en", "question": "b", "relevant_doc_ids": ["B", "C"]},
    {"qid": "Q2_fr", "language": "fr", "question": "b-fr", "relevant_doc_ids": ["B", "C"]},
]
GOOD = FakeRetriever({"a": ["A", "X"], "a-fr": ["A", "X"], "b": ["B", "C"], "b-fr": ["C", "B"]})
BAD = FakeRetriever({"a": ["X", "A"], "a-fr": ["X", "Y"], "b": ["X", "B"], "b-fr": ["Y", "Z"]})


def test_per_question_scores():
    scores = per_question_scores(["X", "A", "B"], {"A", "B"}, ks=(1, 3))
    assert scores["hit@1"] == 0.0 and scores["hit@3"] == 1.0
    assert scores["recall@3"] == 1.0
    assert scores["precision@3"] == pytest.approx(2 / 3, abs=1e-9)
    assert scores["rr"] == 0.5


def test_topic_groups_the_two_languages_together():
    assert topic_of("Q07_en") == topic_of("Q07_fr") == "Q07"


def test_bootstrap_ci_of_a_constant_is_that_constant():
    low, high = bootstrap_ci([1.0] * 4, ["Q1", "Q1", "Q2", "Q2"])
    assert low == high == 1.0


def test_bootstrap_ci_contains_the_mean_and_is_ordered():
    values, groups = [1.0, 1.0, 0.0, 0.5, 1.0, 0.0], ["a", "a", "b", "b", "c", "c"]
    low, high = bootstrap_ci(values, groups)
    assert low <= sum(values) / len(values) <= high


def test_summary_and_comparison_on_fake_retrievers():
    evaluations = run_evaluation({"bad": BAD, "good": GOOD}, QUESTIONS)
    summary = {r["retriever"]: r for r in summary_rows(evaluations, QUESTIONS)}
    assert summary["good"]["mrr"] > summary["bad"]["mrr"]
    assert summary["good"]["hit@1"] == 1.0  # C is also relevant for the last question
    assert summary["bad"]["hit@1"] == 0.0
    comparison = {r["metric"]: r for r in comparison_rows(evaluations, QUESTIONS)}
    assert comparison["MRR"]["difference"] > 0
    assert comparison["MRR"]["comparison"] == "good - bad"


def test_csv_outputs_are_written(tmp_path):
    evaluations = run_evaluation({"good": GOOD}, QUESTIONS)
    write_csvs(evaluations, QUESTIONS, tmp_path, "unit")
    with open(tmp_path / "evaluation_unit_questions.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4 and rows[0]["first_relevant_rank"] == "1"
    assert (tmp_path / "evaluation_unit.csv").exists()


def test_intent_breakdown():
    from ml.retrieval.evaluation.evaluate import intent_breakdown

    questions = [{**q, "intent": "intent_a" if q["qid"].startswith("Q1") else "intent_b"} for q in QUESTIONS]
    evaluations = run_evaluation({"good": GOOD, "bad": BAD}, questions)
    rows = {r["intent"]: r for r in intent_breakdown(evaluations, questions)}
    assert rows["intent_a"]["questions"] == 2 and rows["intent_a"]["good"] == 1.0
    assert rows["intent_a"]["bad"] < 1.0
    assert intent_breakdown(evaluations, QUESTIONS) == []  # no intent field -> no breakdown
