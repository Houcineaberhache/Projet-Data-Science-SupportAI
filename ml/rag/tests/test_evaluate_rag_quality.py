"""Tests for reproducible RAG quality evaluation (faithfulness, correctness, hallucinations)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ml.rag.evaluate_rag_quality import (
    DEFAULT_DETAILS_PATH,
    DEFAULT_HUMAN_REVIEW_PATH,
    HumanReviewRecord,
    analyze_item_diagnostics,
    load_human_reviews,
    main,
    run_rag_quality_evaluation,
)


def _make_review(**overrides: object) -> HumanReviewRecord:
    base: dict[str, object] = {
        "qid": "Q01_en",
        "language": "en",
        "configuration": "bm25_rag",
        "final_correctness": 2,
        "final_groundedness": 2,
        "final_hallucination": 0,
        "final_citation_quality": 2,
        "final_abstention_quality": 2,
        "raw_correctness": 2,
        "raw_groundedness": 2,
        "raw_hallucination": 0,
        "raw_citation_quality": 2,
        "error_type": "none",
        "reviewer_id": "tester",
        "review_notes": "Accurate and well cited.",
    }
    base.update(overrides)
    return HumanReviewRecord(**base)


def test_human_review_record_validation_rules() -> None:
    # Valid RAG record
    valid_rag = _make_review()
    assert valid_rag.final_correctness == 2

    # Valid No-RAG record requires None for groundedness and citation_quality
    valid_no_rag = _make_review(
        configuration="no_rag",
        final_groundedness=None,
        final_citation_quality=None,
        raw_groundedness=None,
        raw_citation_quality=None,
        final_correctness=0,
        raw_correctness=0,
        final_hallucination=2,
        raw_hallucination=2,
        final_abstention_quality=0,
        error_type="contradicts_kb",
    )
    assert valid_no_rag.final_groundedness is None

    # Invalid error_type rejected
    with pytest.raises(ValidationError):
        _make_review(error_type="unknown_error")

    # Out-of-bounds score rejected
    with pytest.raises(ValidationError):
        _make_review(final_correctness=3)

    # no_rag with non-None groundedness rejected
    with pytest.raises(ValidationError):
        _make_review(
            configuration="no_rag",
            final_groundedness=1,
            final_citation_quality=None,
            raw_groundedness=None,
            raw_citation_quality=None,
        )

    # RAG with missing citation_quality rejected
    with pytest.raises(ValidationError):
        _make_review(final_citation_quality=None)


def test_load_human_reviews_rejects_duplicate_keys(tmp_path: Path) -> None:
    csv_path = tmp_path / "dup.csv"
    header = [
        "qid",
        "language",
        "configuration",
        "final_correctness",
        "final_groundedness",
        "final_hallucination",
        "final_citation_quality",
        "final_abstention_quality",
        "raw_correctness",
        "raw_groundedness",
        "raw_hallucination",
        "raw_citation_quality",
        "error_type",
        "reviewer_id",
        "review_notes",
    ]
    row = [
        "Q01_en",
        "en",
        "bm25_rag",
        "2",
        "2",
        "0",
        "2",
        "2",
        "2",
        "2",
        "0",
        "2",
        "none",
        "rev1",
        "note",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerow(row)
        writer.writerow(row)

    with pytest.raises(ValueError, match="Duplicate human review key"):
        load_human_reviews(csv_path)


def test_analyze_item_diagnostics_flags() -> None:
    lenticular_detail = {
        "qid": "Q01_en",
        "configuration": "bm25_rag",
        "is_abstained": True,
        "abstention_reason": "no_matching_citation",
        "raw_answer": "You have 14 calendar days【FAQ-04】.",
        "answer": "I cannot provide a reliable answer based on the available sources.",
    }
    lenticular_review = _make_review(
        final_correctness=0,
        final_groundedness=None,
        final_citation_quality=0,
        final_abstention_quality=0,
        raw_citation_quality=1,
        error_type="false_abstention_lenticular_brackets",
    )
    diag = analyze_item_diagnostics(lenticular_detail, lenticular_review)
    assert diag["has_lenticular_citations"] is True
    assert diag["lenticular_citation_tokens"] == ["FAQ-04"]
    assert diag["is_over_abstention"] is True
    assert diag["is_under_abstention"] is False
    assert diag["is_pure_boilerplate_abstention"] is True
    assert diag["raw_to_final_correctness_delta"] == -2

    closing_detail = {
        "qid": "Q04_en",
        "configuration": "bm25_rag",
        "is_abstained": True,
        "abstention_reason": "ungrounded_claim",
        "raw_answer": "Store credit adds 5% [FAQ-04]. Contact support for help.",
        "answer": "I cannot provide a reliable answer based on the available sources.",
    }
    closing_review = _make_review(
        qid="Q04_en",
        final_correctness=0,
        final_groundedness=None,
        final_citation_quality=0,
        final_abstention_quality=0,
        raw_citation_quality=1,
        error_type="false_abstention_closing_line",
    )
    diag_closing = analyze_item_diagnostics(closing_detail, closing_review)
    assert diag_closing["is_closing_line_ungrounded"] is True
    assert diag_closing["is_over_abstention"] is True

    under_detail = {
        "qid": "Q09_en",
        "configuration": "no_rag",
        "is_abstained": False,
        "abstention_reason": None,
        "raw_answer": "Sundays are available.",
        "answer": "Sundays are available.",
    }
    under_review = _make_review(
        qid="Q09_en",
        configuration="no_rag",
        final_correctness=0,
        final_groundedness=None,
        final_hallucination=2,
        final_citation_quality=None,
        final_abstention_quality=0,
        raw_correctness=0,
        raw_groundedness=None,
        raw_hallucination=2,
        raw_citation_quality=None,
        error_type="contradicts_kb",
    )
    diag_under = analyze_item_diagnostics(under_detail, under_review)
    assert diag_under["is_under_abstention"] is True


def test_run_rag_quality_evaluation_rejects_key_mismatch(tmp_path: Path) -> None:
    details_path = tmp_path / "details.jsonl"
    details_path.write_text(
        json.dumps(
            {
                "qid": "Q01_en",
                "language": "en",
                "configuration": "no_rag",
                "retrieval_mode": "none",
                "question": "Q?",
                "is_abstained": False,
                "grounded_answer": False,
                "raw_answer": "A",
                "answer": "A",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    review_path = tmp_path / "review.csv"
    with review_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "qid",
                "language",
                "configuration",
                "final_correctness",
                "final_groundedness",
                "final_hallucination",
                "final_citation_quality",
                "final_abstention_quality",
                "raw_correctness",
                "raw_groundedness",
                "raw_hallucination",
                "raw_citation_quality",
                "error_type",
                "reviewer_id",
                "review_notes",
            ]
        )
        writer.writerow(
            [
                "Q02_en",
                "en",
                "no_rag",
                "0",
                "",
                "2",
                "",
                "0",
                "0",
                "",
                "2",
                "",
                "contradicts_kb",
                "rev",
                "mismatch",
            ]
        )

    with pytest.raises(ValueError, match="must match benchmark details 1-to-1"):
        run_rag_quality_evaluation(
            details_path=details_path,
            human_review_path=review_path,
            prompt_test_results_path=None,
            out_dir=tmp_path / "out",
            report_path=None,
        )


def test_real_benchmark_evaluation_is_reproducible(tmp_path: Path) -> None:
    assert DEFAULT_DETAILS_PATH.is_file()
    assert DEFAULT_HUMAN_REVIEW_PATH.is_file()

    out_1 = tmp_path / "run1"
    out_2 = tmp_path / "run2"

    res_1 = run_rag_quality_evaluation(out_dir=out_1, report_path=None)
    res_2 = run_rag_quality_evaluation(out_dir=out_2, report_path=None)

    sum_1 = res_1["summary"]
    sum_2 = res_2["summary"]

    assert sum_1["inputs"]["num_items"] == 60
    assert sum_1["configurations"] == sum_2["configurations"]
    assert sum_1["by_language"] == sum_2["by_language"]
    assert sum_1["error_breakdown"] == sum_2["error_breakdown"]
    assert sum_1["pipeline_vs_human"] == sum_2["pipeline_vs_human"]

    for cfg in ("no_rag", "bm25_rag", "vector_rag"):
        assert sum_1["configurations"][cfg]["num_items"] == 20
        assert sum_1["by_language"][cfg]["en"]["num_items"] == 10
        assert sum_1["by_language"][cfg]["fr"]["num_items"] == 10

    for filename in (
        "summary.json",
        "settings.json",
        "scores_by_config.csv",
        "scores_by_language.csv",
        "error_breakdown.csv",
        "evaluated_items.jsonl",
        "rag_evaluation_report.md",
    ):
        file_path = out_1 / filename
        assert file_path.is_file()
        assert file_path.stat().st_size > 0


def test_evaluate_rag_quality_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(
        ["--out-dir", str(tmp_path / "cli_out"), "--no-canonical-report"]
    )
    assert exit_code == 0
    captured = capsys.readouterr().out
    payload = json.loads(captured)
    assert set(payload["configurations"].keys()) == {
        "no_rag",
        "bm25_rag",
        "vector_rag",
    }
    assert (tmp_path / "cli_out" / "rag_evaluation_report.md").is_file()
