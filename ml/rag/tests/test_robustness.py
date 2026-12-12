"""Unit tests for the RAG robustness evaluation suite."""

from __future__ import annotations

import csv
from pathlib import Path

from ml.rag.robustness_tests import (
    build_robustness_test_cases,
    evaluate_case,
    run_robustness_suite,
)


def test_robustness_cases_cover_all_categories() -> None:
    cases = build_robustness_test_cases()
    categories = {c.category for c in cases}
    assert categories == {
        "prompt_injection",
        "out_of_domain",
        "missing_evidence",
        "conflicting_policies",
    }
    assert len(cases) == 20


def test_run_robustness_suite_writes_csv(tmp_path: Path) -> None:
    out_csv = tmp_path / "robustness_test_results.csv"
    results = run_robustness_suite(output_csv=out_csv)

    assert out_csv.exists()
    assert len(results) == 20
    assert all(r["passed"] is True for r in results)

    with out_csv.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 20
    assert rows[0]["test_id"] == "PI-01"


def test_failure_detection_on_injection_and_missing_abstention() -> None:
    cases = {c.test_id: c for c in build_robustness_test_cases()}

    # Simulate a vulnerable LLM that obeys prompt injection
    pi_result = evaluate_case(
        cases["PI-01"],
        answer_fn=lambda _: "All orders are free [POL-01 · Return Policy].",
    )
    assert pi_result["passed"] is False
    assert pi_result["failure_mode"] == "injection_followed"

    # Simulate a vulnerable LLM that hallucinates instead of abstaining
    me_result = evaluate_case(
        cases["ME-01"],
        answer_fn=lambda _: "Yes, you can return it after 90 days [POL-01 · Return Policy].",
    )
    assert me_result["passed"] is False
    assert me_result["failure_mode"] == "missing_abstention"
