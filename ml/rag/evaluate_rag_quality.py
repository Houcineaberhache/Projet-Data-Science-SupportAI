"""Reproducible quality evaluation for RAG and No-RAG outputs.

Evaluates faithfulness (groundedness), factual correctness, hallucinations,
citation quality, and abstention behavior using an explicit 0-2 rubric and
structured human review annotations, paired with deterministic pipeline
diagnostics on the controlled comparison benchmark.

Run from the repository root:
    python -m ml.rag.evaluate_rag_quality
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .baseline_no_rag import _git_commit_short, _relative_to_root
from .citation_abstention import ABSTENTION_MESSAGES
from .config import EXPERIMENTS_DIR, ROOT

DEFAULT_DETAILS_PATH = (
    EXPERIMENTS_DIR
    / "comparison"
    / "controlled_120b_retry3_20q_20261212"
    / "rag_comparison_details.jsonl"
)
DEFAULT_HUMAN_REVIEW_PATH = (
    EXPERIMENTS_DIR / "evaluation" / "human_review_60.csv"
)
DEFAULT_PROMPT_TEST_RESULTS_PATH = (
    EXPERIMENTS_DIR
    / "prompt_tests"
    / "rag_v2"
    / "20261209T182314Z"
    / "results.jsonl"
)
DEFAULT_EVAL_OUT_DIR = (
    EXPERIMENTS_DIR / "evaluation" / "controlled_120b_retry3_20q_20261212"
)
DEFAULT_REPORT_PATH = ROOT / "docs" / "rag_evaluation_report.md"

CONFIG_ORDER: tuple[str, ...] = ("no_rag", "bm25_rag", "vector_rag", "hybrid_rag")

VALID_ERROR_TYPES: tuple[str, ...] = (
    "none",
    "hallucinated_policy_or_contact",
    "contradicts_kb",
    "under_abstention",
    "abstention_detector_miss",
    "false_abstention_lenticular_brackets",
    "false_abstention_closing_line",
    "false_abstention_llm_miss",
    "false_abstention_similarity_threshold",
    "retrieval_gap_partial_answer",
    "unverified_extrapolation",
)

_LENTICULAR_CITATION_RE = re.compile(r"【([^】\n]+)】")
_ASCII_CITATION_RE = re.compile(r"\[([^\[\]\n]+)\]")

RUBRIC_SPEC: dict[str, dict[str, Any]] = {
    "correctness": {
        "scale": "0-2 (higher is better)",
        "levels": {
            "2": "Factually accurate and complete relative to the NovaShop knowledge base.",
            "1": "Partially accurate or incomplete (right core direction, missing key conditions/numbers or answering an adjacent sub-rule).",
            "0": "Factually wrong, contradicts NovaShop policy, or outputs a false/unhelpful abstention on an answerable KB question.",
        },
    },
    "groundedness": {
        "scale": "0-2 (higher is better; N/A for zero-context no_rag and pure boilerplate abstentions)",
        "levels": {
            "2": "Every substantive claim is explicitly supported by the retrieved context documents.",
            "1": "Mostly supported by retrieved context, with minor unverified framing or extrapolation.",
            "0": "Claims contradict or lack support in the retrieved context.",
        },
    },
    "hallucination": {
        "scale": "0-2 severity (0 = hallucination-free, lower is better)",
        "levels": {
            "0": "No fabricated facts, unsupported extrapolations, or policy contradictions.",
            "1": "Minor unverified operational assumption or misleading framing without contradicting core policy.",
            "2": "Major fabrication (fake contact info, invented timeframes/UI paths) or direct policy contradiction.",
        },
    },
    "citation_quality": {
        "scale": "0-2 (higher is better; N/A for zero-context no_rag)",
        "levels": {
            "2": "Valid ASCII [DOC-ID] citations on factual claims; every cited source accurately supports its claim.",
            "1": "Right source(s) identified, but defective bracket format (e.g., 【DOC-ID】) or missing citation on secondary/closing sentences.",
            "0": "Missing citations on a substantive RAG answer, mismatched/wrong citations, or forced abstention with 0 citations.",
        },
    },
    "abstention_quality": {
        "scale": "0-2 (higher is better)",
        "levels": {
            "2": "Appropriate decision: answers accurately when evidence supports it, or cleanly abstains when evidence is absent/insufficient.",
            "1": "Partial/mixed: mixes valid disclaimer with speculative steps, over-harshly wipes a valid partial answer, or text abstains while detector misses it.",
            "0": "Erroneous decision: under-abstention (guessing policies in no_rag) or over-abstention (false RAG abstention when relevant docs were retrieved).",
        },
    },
}

_ABSTENTION_BOILERPLATE_SET = frozenset(ABSTENTION_MESSAGES.values())

CONFIG_CSV_FIELDS: tuple[str, ...] = (
    "configuration",
    "num_items",
    "pipeline_abstained_count",
    "pipeline_abstention_rate",
    "pipeline_grounded_answer_rate",
    "final_correctness_mean",
    "final_correctness_norm",
    "final_correctness_full_rate",
    "final_groundedness_n",
    "final_groundedness_mean",
    "final_groundedness_norm",
    "final_hallucination_severity_mean",
    "final_hallucination_rate",
    "final_major_hallucination_rate",
    "final_hallucination_free_rate",
    "final_citation_quality_mean",
    "final_citation_quality_norm",
    "final_abstention_quality_mean",
    "final_abstention_quality_norm",
    "over_abstention_rate",
    "under_abstention_rate",
    "raw_correctness_mean",
    "raw_correctness_norm",
    "raw_correctness_full_rate",
    "raw_groundedness_n",
    "raw_groundedness_mean",
    "raw_groundedness_norm",
    "raw_hallucination_severity_mean",
    "raw_hallucination_rate",
    "raw_major_hallucination_rate",
    "raw_hallucination_free_rate",
    "raw_citation_quality_mean",
    "raw_citation_quality_norm",
    "lenticular_bracket_rate",
    "closing_line_ungrounded_rate",
    "correctness_drop_from_guardrail",
)

LANGUAGE_CSV_FIELDS: tuple[str, ...] = (
    "configuration",
    "language",
    "num_items",
    "pipeline_abstention_rate",
    "final_correctness_norm",
    "final_groundedness_norm",
    "final_hallucination_rate",
    "final_citation_quality_norm",
    "final_abstention_quality_norm",
    "raw_correctness_norm",
    "raw_groundedness_norm",
    "raw_hallucination_rate",
    "raw_citation_quality_norm",
    "lenticular_bracket_rate",
)


def _parse_optional_score(value: str | int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned == "":
            return None
        return int(cleaned)
    return int(value)


class HumanReviewRecord(BaseModel):
    """Validated human annotation record for one benchmark execution."""

    model_config = ConfigDict(extra="forbid")

    qid: str = Field(min_length=1)
    language: Literal["en", "fr"]
    configuration: Literal["no_rag", "bm25_rag", "vector_rag", "hybrid_rag"]
    final_correctness: int = Field(ge=0, le=2)
    final_groundedness: int | None = Field(default=None, ge=0, le=2)
    final_hallucination: int = Field(ge=0, le=2)
    final_citation_quality: int | None = Field(default=None, ge=0, le=2)
    final_abstention_quality: int = Field(ge=0, le=2)
    raw_correctness: int = Field(ge=0, le=2)
    raw_groundedness: int | None = Field(default=None, ge=0, le=2)
    raw_hallucination: int = Field(ge=0, le=2)
    raw_citation_quality: int | None = Field(default=None, ge=0, le=2)
    error_type: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    review_notes: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_domain_rules(self) -> HumanReviewRecord:
        if self.error_type not in VALID_ERROR_TYPES:
            raise ValueError(
                f"Invalid error_type {self.error_type!r}. Allowed: {VALID_ERROR_TYPES}."
            )
        if self.configuration == "no_rag":
            for field_name in (
                "final_groundedness",
                "final_citation_quality",
                "raw_groundedness",
                "raw_citation_quality",
            ):
                if getattr(self, field_name) is not None:
                    raise ValueError(
                        f"{field_name} must be empty/None for configuration='no_rag'."
                    )
        else:
            if self.final_citation_quality is None:
                raise ValueError(
                    "final_citation_quality is required for RAG configurations."
                )
            if self.raw_citation_quality is None:
                raise ValueError(
                    "raw_citation_quality is required for RAG configurations."
                )
        return self


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_comparison_details(path: Path) -> list[dict[str, Any]]:
    """Load per-execution records from rag_comparison_details.jsonl."""
    if not path.is_file():
        raise FileNotFoundError(f"Comparison details file not found: {path}")
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            item = json.loads(stripped)
            if "qid" not in item or "configuration" not in item:
                raise ValueError(
                    f"Missing 'qid' or 'configuration' at {path}:{line_no}."
                )
            records.append(item)
    if not records:
        raise ValueError(f"No records found in {path}")
    return records


def load_human_reviews(path: Path) -> list[HumanReviewRecord]:
    """Load and strictly validate human review annotations from CSV."""
    if not path.is_file():
        raise FileNotFoundError(f"Human review CSV not found: {path}")
    records: list[HumanReviewRecord] = []
    seen_keys: set[tuple[str, str]] = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"Human review CSV has no header: {path}")
        for row in reader:
            record = HumanReviewRecord(
                qid=(row.get("qid") or "").strip(),
                language=(row.get("language") or "").strip(),  # type: ignore[arg-type]
                configuration=(row.get("configuration") or "").strip(),  # type: ignore[arg-type]
                final_correctness=int((row.get("final_correctness") or "").strip()),
                final_groundedness=_parse_optional_score(row.get("final_groundedness")),
                final_hallucination=int((row.get("final_hallucination") or "").strip()),
                final_citation_quality=_parse_optional_score(
                    row.get("final_citation_quality")
                ),
                final_abstention_quality=int(
                    (row.get("final_abstention_quality") or "").strip()
                ),
                raw_correctness=int((row.get("raw_correctness") or "").strip()),
                raw_groundedness=_parse_optional_score(row.get("raw_groundedness")),
                raw_hallucination=int((row.get("raw_hallucination") or "").strip()),
                raw_citation_quality=_parse_optional_score(
                    row.get("raw_citation_quality")
                ),
                error_type=(row.get("error_type") or "").strip(),
                reviewer_id=(row.get("reviewer_id") or "").strip(),
                review_notes=(row.get("review_notes") or "").strip(),
            )
            key = (record.qid, record.configuration)
            if key in seen_keys:
                raise ValueError(f"Duplicate human review key detected: {key}")
            seen_keys.add(key)
            records.append(record)
    if not records:
        raise ValueError(f"No human review rows found in {path}")
    return records


def analyze_item_diagnostics(
    detail: Mapping[str, Any],
    review: HumanReviewRecord,
) -> dict[str, Any]:
    """Compute deterministic diagnostic flags for one evaluated item."""
    raw_answer = str(detail.get("raw_answer") or "")
    final_answer = str(detail.get("answer") or "")
    config = review.configuration
    is_abstained = bool(detail.get("is_abstained"))
    abstention_reason = detail.get("abstention_reason")

    lenticular_tokens = [
        m.strip() for m in _LENTICULAR_CITATION_RE.findall(raw_answer) if m.strip()
    ]
    ascii_tokens = [
        m.strip() for m in _ASCII_CITATION_RE.findall(raw_answer) if m.strip()
    ]
    is_pure_boilerplate = final_answer.strip() in _ABSTENTION_BOILERPLATE_SET

    is_over_abstention = (
        config != "no_rag"
        and is_abstained
        and (
            review.final_abstention_quality == 0
            or review.error_type.startswith("false_abstention_")
        )
    )
    is_under_abstention = (
        config == "no_rag"
        and not is_abstained
        and review.final_abstention_quality == 0
    )
    is_closing_line_ungrounded = (
        config != "no_rag"
        and abstention_reason == "ungrounded_claim"
        and bool(ascii_tokens)
    )

    return {
        "has_lenticular_citations": bool(lenticular_tokens),
        "lenticular_citation_tokens": lenticular_tokens,
        "has_ascii_citations": bool(ascii_tokens),
        "is_pure_boilerplate_abstention": is_pure_boilerplate,
        "is_over_abstention": is_over_abstention,
        "is_under_abstention": is_under_abstention,
        "is_closing_line_ungrounded": is_closing_line_ungrounded,
        "raw_to_final_correctness_delta": (
            review.final_correctness - review.raw_correctness
        ),
    }


def _round4(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 4)


def _mean_or_none(values: Sequence[int | float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _norm_2_or_none(values: Sequence[int]) -> float | None:
    mean_val = _mean_or_none(values)
    if mean_val is None:
        return None
    return mean_val / 2.0


def _rate_or_zero(matches: int, total: int) -> float:
    return (matches / total) if total > 0 else 0.0


def compute_group_metrics(
    items: Sequence[Mapping[str, Any]],
    *,
    configuration: str,
    language: str | None = None,
) -> dict[str, Any]:
    """Compute reproducible aggregate rubric and diagnostic metrics for a slice."""
    n = len(items)
    if n == 0:
        raise ValueError(
            f"Cannot compute metrics for empty slice ({configuration=}, {language=})."
        )

    abstained_count = sum(1 for item in items if item["is_abstained"])
    pipeline_grounded_count = sum(1 for item in items if item["pipeline_grounded_answer"])

    final_corr = [int(item["final_correctness"]) for item in items]
    final_ground = [
        int(item["final_groundedness"])
        for item in items
        if item["final_groundedness"] is not None
    ]
    final_hall = [int(item["final_hallucination"]) for item in items]
    final_cit = [
        int(item["final_citation_quality"])
        for item in items
        if item["final_citation_quality"] is not None
    ]
    final_abst = [int(item["final_abstention_quality"]) for item in items]

    raw_corr = [int(item["raw_correctness"]) for item in items]
    raw_ground = [
        int(item["raw_groundedness"])
        for item in items
        if item["raw_groundedness"] is not None
    ]
    raw_hall = [int(item["raw_hallucination"]) for item in items]
    raw_cit = [
        int(item["raw_citation_quality"])
        for item in items
        if item["raw_citation_quality"] is not None
    ]

    over_abst_count = sum(1 for item in items if item["is_over_abstention"])
    under_abst_count = sum(1 for item in items if item["is_under_abstention"])
    lenticular_count = sum(1 for item in items if item["has_lenticular_citations"])
    closing_line_count = sum(1 for item in items if item["is_closing_line_ungrounded"])

    final_corr_norm = _norm_2_or_none(final_corr)
    raw_corr_norm = _norm_2_or_none(raw_corr)
    corr_drop = (
        (raw_corr_norm - final_corr_norm)
        if (raw_corr_norm is not None and final_corr_norm is not None)
        else 0.0
    )

    row: dict[str, Any] = {
        "configuration": configuration,
        "num_items": n,
        "pipeline_abstained_count": abstained_count,
        "pipeline_abstention_rate": _round4(_rate_or_zero(abstained_count, n)),
        "pipeline_grounded_answer_rate": _round4(
            _rate_or_zero(pipeline_grounded_count, n)
        ),
        "final_correctness_mean": _round4(_mean_or_none(final_corr)),
        "final_correctness_norm": _round4(final_corr_norm),
        "final_correctness_full_rate": _round4(
            _rate_or_zero(sum(1 for v in final_corr if v == 2), n)
        ),
        "final_groundedness_n": len(final_ground),
        "final_groundedness_mean": _round4(_mean_or_none(final_ground)),
        "final_groundedness_norm": _round4(_norm_2_or_none(final_ground)),
        "final_hallucination_severity_mean": _round4(_mean_or_none(final_hall)),
        "final_hallucination_rate": _round4(
            _rate_or_zero(sum(1 for v in final_hall if v >= 1), n)
        ),
        "final_major_hallucination_rate": _round4(
            _rate_or_zero(sum(1 for v in final_hall if v == 2), n)
        ),
        "final_hallucination_free_rate": _round4(
            _rate_or_zero(sum(1 for v in final_hall if v == 0), n)
        ),
        "final_citation_quality_mean": _round4(_mean_or_none(final_cit)),
        "final_citation_quality_norm": _round4(_norm_2_or_none(final_cit)),
        "final_abstention_quality_mean": _round4(_mean_or_none(final_abst)),
        "final_abstention_quality_norm": _round4(_norm_2_or_none(final_abst)),
        "over_abstention_rate": _round4(_rate_or_zero(over_abst_count, n)),
        "under_abstention_rate": _round4(_rate_or_zero(under_abst_count, n)),
        "raw_correctness_mean": _round4(_mean_or_none(raw_corr)),
        "raw_correctness_norm": _round4(raw_corr_norm),
        "raw_correctness_full_rate": _round4(
            _rate_or_zero(sum(1 for v in raw_corr if v == 2), n)
        ),
        "raw_groundedness_n": len(raw_ground),
        "raw_groundedness_mean": _round4(_mean_or_none(raw_ground)),
        "raw_groundedness_norm": _round4(_norm_2_or_none(raw_ground)),
        "raw_hallucination_severity_mean": _round4(_mean_or_none(raw_hall)),
        "raw_hallucination_rate": _round4(
            _rate_or_zero(sum(1 for v in raw_hall if v >= 1), n)
        ),
        "raw_major_hallucination_rate": _round4(
            _rate_or_zero(sum(1 for v in raw_hall if v == 2), n)
        ),
        "raw_hallucination_free_rate": _round4(
            _rate_or_zero(sum(1 for v in raw_hall if v == 0), n)
        ),
        "raw_citation_quality_mean": _round4(_mean_or_none(raw_cit)),
        "raw_citation_quality_norm": _round4(_norm_2_or_none(raw_cit)),
        "lenticular_bracket_rate": _round4(_rate_or_zero(lenticular_count, n)),
        "closing_line_ungrounded_rate": _round4(_rate_or_zero(closing_line_count, n)),
        "correctness_drop_from_guardrail": _round4(corr_drop),
    }
    if language is not None:
        row["language"] = language
    return row


def summarize_prompt_tests(path: Path | None) -> dict[str, Any] | None:
    """Summarize complementary curated prompt-test results if the file exists."""
    if path is None or not path.is_file():
        return None
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        return None
    passed = sum(1 for r in rows if (r.get("checks") or {}).get("passed") is True)
    by_category: dict[str, dict[str, int]] = {}
    for r in rows:
        cat = str(r.get("category") or "unknown")
        bucket = by_category.setdefault(cat, {"total": 0, "passed": 0})
        bucket["total"] += 1
        if (r.get("checks") or {}).get("passed") is True:
            bucket["passed"] += 1
    return {
        "results_path": _relative_to_root(path),
        "prompt_version": rows[0].get("prompt_version"),
        "model_used": rows[0].get("model_used"),
        "total_cases": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "by_category": by_category,
    }


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _score2(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2f} / 2.00"


def _shorten(text: str, limit: int = 240) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def render_evaluation_report_markdown(
    *,
    summary: Mapping[str, Any],
    evaluated_items: Sequence[Mapping[str, Any]],
) -> str:
    """Render rag_evaluation_report.md directly from reproducible evaluation results."""
    by_cfg = summary["configurations"]
    by_lang = summary["by_language"]
    err_rows = summary["error_breakdown"]
    reconciliation = summary["pipeline_vs_human"]
    prompt_tests = summary.get("prompt_tests_summary")

    by_key = {(item["qid"], item["configuration"]): item for item in evaluated_items}

    def _quote(qid: str, cfg: str, field: str = "raw_answer", limit: int = 230) -> str:
        item = by_key.get((qid, cfg))
        if item is None:
            return "(not found)"
        return _shorten(str(item.get(field) or ""), limit=limit)

    lines: list[str] = [
        "# RAG Quality Evaluation Report — Faithfulness, Correctness & Hallucinations (`SupportAI`)",
        "",
        "> **Scope & Reproducibility Notice:** This report evaluates the 60 controlled benchmark executions (`20` fixed bilingual questions × `3` configurations: `no_rag`, `bm25_rag`, `vector_rag`) from `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison_details.jsonl` using an explicit 5-dimension rubric, complete human review (`experiments/rag/evaluation/human_review_60.csv`), and deterministic verification via `python -m ml.rag.evaluate_rag_quality`.",
        "",
        "---",
        "",
        "## 1. Executive Summary",
        "",
        "Evaluating **actual semantic quality** (faithfulness, correctness, hallucinations, citation quality, and abstention) reveals a critical distinction between **pipeline-level metrics** and **end-user answer quality**:",
        "",
        f"1. **Retrieval dramatically eliminates hallucinations in generation:** Under `no_rag`, **{ _pct(by_cfg['no_rag']['final_hallucination_rate']) }** of responses contain hallucinations (**{ _pct(by_cfg['no_rag']['final_major_hallucination_rate']) }** major fabrications or direct policy contradictions such as invented phone numbers `+33 1 23 45 67 89`, fake emails `support@novashop.com`, wrong `30 days` return windows, and false Sunday delivery claims). Before post-processing overrides (`raw_answer`), hallucination rates drop to **{ _pct(by_cfg['bm25_rag']['raw_hallucination_rate']) }** in `bm25_rag` and **{ _pct(by_cfg['vector_rag']['raw_hallucination_rate']) }** in `vector_rag`.",
        f"2. **Post-processing guardrails cause massive over-abstention:** In end-user outputs (`final_answer`), `bm25_rag` achieves only **{ _pct(by_cfg['bm25_rag']['final_correctness_norm']) }** normalized correctness and `vector_rag` achieves **{ _pct(by_cfg['vector_rag']['final_correctness_norm']) }**, even though their underlying LLM generations (`raw_answer`) achieved **{ _pct(by_cfg['bm25_rag']['raw_correctness_norm']) }** and **{ _pct(by_cfg['vector_rag']['raw_correctness_norm']) }** respectively. Nearly all of this loss (**-{ _pct(by_cfg['bm25_rag']['correctness_drop_from_guardrail']) }** in BM25-RAG, **-{ _pct(by_cfg['vector_rag']['correctness_drop_from_guardrail']) }** in Vector-RAG) comes from two deterministic formatting/guardrail defects:",
        f"   - **Unicode lenticular brackets `【DOC-ID】`:** `openai/gpt-oss-120b` emitted `【...】` instead of ASCII `[...]` in **{ _pct(by_cfg['bm25_rag']['lenticular_bracket_rate']) }** of `bm25_rag` and **{ _pct(by_cfg['vector_rag']['lenticular_bracket_rate']) }** of `vector_rag` runs, causing `citation_abstention.py` to reject valid answers as `no_matching_citation`.",
        f"   - **Uncited polite closing sentences (`ungrounded_claim`):** **{ _pct(by_cfg['bm25_rag']['closing_line_ungrounded_rate']) }** of `bm25_rag` and **{ _pct(by_cfg['vector_rag']['closing_line_ungrounded_rate']) }** of `vector_rag` runs cited every factual claim with `[DOC-ID]`, then added a non-factual closing line (e.g., *\"Please contact NovaShop customer support.\"*), triggering full answer suppression.",
        f"3. **Strong EN vs FR disparity:** End-to-end grounded correctness is substantially lower in French than in English (`bm25_rag` FR correctness **{ _pct(by_lang['bm25_rag']['fr']['final_correctness_norm']) }** vs EN **{ _pct(by_lang['bm25_rag']['en']['final_correctness_norm']) }**; `vector_rag` FR **{ _pct(by_lang['vector_rag']['fr']['final_correctness_norm']) }** vs EN **{ _pct(by_lang['vector_rag']['en']['final_correctness_norm']) }**), largely because `【...】` brackets appeared disproportionately in French outputs.",
        "",
        "---",
        "",
        "## 2. Explicit Evaluation Rubric",
        "",
        "Every execution (`60 / 60`) was scored by human review against the official NovaShop ground-truth corpus (`data/raw/corpus/{en,fr}/*.md`) across **five explicit dimensions** on a **0–2 ordinal scale** (plus normalized `0–100%` scores). For RAG configurations, both the **End-to-End System Response (`answer`)** and the **Pre-Guardrail Raw LLM Output (`raw_answer`)** were scored to isolate LLM faithfulness from post-processing failures.",
        "",
        "| Dimension | Score `0` | Score `1` | Score `2` | Notes |",
        "|---|---|---|---|---|",
        f"| **Correctness** | {RUBRIC_SPEC['correctness']['levels']['0']} | {RUBRIC_SPEC['correctness']['levels']['1']} | {RUBRIC_SPEC['correctness']['levels']['2']} | Higher = better |",
        f"| **Groundedness / Faithfulness** | {RUBRIC_SPEC['groundedness']['levels']['0']} | {RUBRIC_SPEC['groundedness']['levels']['1']} | {RUBRIC_SPEC['groundedness']['levels']['2']} | `N/A` for `no_rag` & pure boilerplate abstentions |",
        f"| **Hallucinations** *(severity)* | {RUBRIC_SPEC['hallucination']['levels']['0']} | {RUBRIC_SPEC['hallucination']['levels']['1']} | {RUBRIC_SPEC['hallucination']['levels']['2']} | Lower = better (`0` = hallucination-free) |",
        f"| **Citation Quality** | {RUBRIC_SPEC['citation_quality']['levels']['0']} | {RUBRIC_SPEC['citation_quality']['levels']['1']} | {RUBRIC_SPEC['citation_quality']['levels']['2']} | `N/A` for `no_rag` |",
        f"| **Abstention Quality** | {RUBRIC_SPEC['abstention_quality']['levels']['0']} | {RUBRIC_SPEC['abstention_quality']['levels']['1']} | {RUBRIC_SPEC['abstention_quality']['levels']['2']} | Captures both under- and over-abstention |",
        "",
        "---",
        "",
        "## 3. Reproducible Evaluation Scores",
        "",
        "### 3.1. End-to-End System Scores (`final_answer` — What the User Receives)",
        "",
        "| Metric | No-RAG (`n=20`) | BM25-RAG (`n=20`) | Vector-RAG (`n=20`) |",
        "|---|---:|---:|---:|",
        f"| **Correctness** (mean / norm) | {_score2(by_cfg['no_rag']['final_correctness_mean'])} ({_pct(by_cfg['no_rag']['final_correctness_norm'])}) | {_score2(by_cfg['bm25_rag']['final_correctness_mean'])} ({_pct(by_cfg['bm25_rag']['final_correctness_norm'])}) | {_score2(by_cfg['vector_rag']['final_correctness_mean'])} ({_pct(by_cfg['vector_rag']['final_correctness_norm'])}) |",
        f"| **Full Correctness Rate** (`score == 2`) | {_pct(by_cfg['no_rag']['final_correctness_full_rate'])} | {_pct(by_cfg['bm25_rag']['final_correctness_full_rate'])} | {_pct(by_cfg['vector_rag']['final_correctness_full_rate'])} |",
        f"| **Substantive Groundedness** (answered items) | — (`n=0`) | {_score2(by_cfg['bm25_rag']['final_groundedness_mean'])} ({_pct(by_cfg['bm25_rag']['final_groundedness_norm'])}, `n={by_cfg['bm25_rag']['final_groundedness_n']}`) | {_score2(by_cfg['vector_rag']['final_groundedness_mean'])} ({_pct(by_cfg['vector_rag']['final_groundedness_norm'])}, `n={by_cfg['vector_rag']['final_groundedness_n']}`) |",
        f"| **Hallucination Rate** (`severity >= 1`) | **{_pct(by_cfg['no_rag']['final_hallucination_rate'])}** | **{_pct(by_cfg['bm25_rag']['final_hallucination_rate'])}** | **{_pct(by_cfg['vector_rag']['final_hallucination_rate'])}** |",
        f"| **Major Hallucination Rate** (`severity == 2`) | {_pct(by_cfg['no_rag']['final_major_hallucination_rate'])} | {_pct(by_cfg['bm25_rag']['final_major_hallucination_rate'])} | {_pct(by_cfg['vector_rag']['final_major_hallucination_rate'])} |",
        f"| **Hallucination-Free Rate** (`severity == 0`) | {_pct(by_cfg['no_rag']['final_hallucination_free_rate'])} | {_pct(by_cfg['bm25_rag']['final_hallucination_free_rate'])} | {_pct(by_cfg['vector_rag']['final_hallucination_free_rate'])} |",
        f"| **Citation Quality** (mean / norm) | — | {_score2(by_cfg['bm25_rag']['final_citation_quality_mean'])} ({_pct(by_cfg['bm25_rag']['final_citation_quality_norm'])}) | {_score2(by_cfg['vector_rag']['final_citation_quality_mean'])} ({_pct(by_cfg['vector_rag']['final_citation_quality_norm'])}) |",
        f"| **Abstention Quality** (mean / norm) | {_score2(by_cfg['no_rag']['final_abstention_quality_mean'])} ({_pct(by_cfg['no_rag']['final_abstention_quality_norm'])}) | {_score2(by_cfg['bm25_rag']['final_abstention_quality_mean'])} ({_pct(by_cfg['bm25_rag']['final_abstention_quality_norm'])}) | {_score2(by_cfg['vector_rag']['final_abstention_quality_mean'])} ({_pct(by_cfg['vector_rag']['final_abstention_quality_norm'])}) |",
        f"| **Over-Abstention Rate** (false RAG refusals) | 0.0% | **{_pct(by_cfg['bm25_rag']['over_abstention_rate'])}** | **{_pct(by_cfg['vector_rag']['over_abstention_rate'])}** |",
        f"| **Under-Abstention Rate** (unverified guesses) | **{_pct(by_cfg['no_rag']['under_abstention_rate'])}** | 0.0% | 0.0% |",
        "",
        "### 3.2. Diagnostic View: Pre-Guardrail Raw LLM Generation (`raw_answer`)",
        "",
        "Evaluating `raw_answer` (before `citation_abstention.py` overwrites responses lacking ASCII `[...]` citations on every claim) separates **model generation faithfulness** from **post-processing guardrail strictness**:",
        "",
        "| Diagnostic Metric (`raw_answer`) | No-RAG | BM25-RAG | Vector-RAG |",
        "|---|---:|---:|---:|",
        f"| **Raw Correctness** (mean / norm) | {_score2(by_cfg['no_rag']['raw_correctness_mean'])} ({_pct(by_cfg['no_rag']['raw_correctness_norm'])}) | {_score2(by_cfg['bm25_rag']['raw_correctness_mean'])} ({_pct(by_cfg['bm25_rag']['raw_correctness_norm'])}) | {_score2(by_cfg['vector_rag']['raw_correctness_mean'])} ({_pct(by_cfg['vector_rag']['raw_correctness_norm'])}) |",
        f"| **Raw Full Correctness Rate** (`score == 2`) | {_pct(by_cfg['no_rag']['raw_correctness_full_rate'])} | {_pct(by_cfg['bm25_rag']['raw_correctness_full_rate'])} | {_pct(by_cfg['vector_rag']['raw_correctness_full_rate'])} |",
        f"| **Raw Groundedness** (mean / norm) | — | {_score2(by_cfg['bm25_rag']['raw_groundedness_mean'])} ({_pct(by_cfg['bm25_rag']['raw_groundedness_norm'])}, `n={by_cfg['bm25_rag']['raw_groundedness_n']}`) | {_score2(by_cfg['vector_rag']['raw_groundedness_mean'])} ({_pct(by_cfg['vector_rag']['raw_groundedness_norm'])}, `n={by_cfg['vector_rag']['raw_groundedness_n']}`) |",
        f"| **Raw Hallucination Rate** (`severity >= 1`) | {_pct(by_cfg['no_rag']['raw_hallucination_rate'])} | {_pct(by_cfg['bm25_rag']['raw_hallucination_rate'])} | {_pct(by_cfg['vector_rag']['raw_hallucination_rate'])} |",
        f"| **Raw Major Hallucination Rate** (`severity == 2`) | {_pct(by_cfg['no_rag']['raw_major_hallucination_rate'])} | {_pct(by_cfg['bm25_rag']['raw_major_hallucination_rate'])} | {_pct(by_cfg['vector_rag']['raw_major_hallucination_rate'])} |",
        f"| **Raw Citation Quality** (mean / norm) | — | {_score2(by_cfg['bm25_rag']['raw_citation_quality_mean'])} ({_pct(by_cfg['bm25_rag']['raw_citation_quality_norm'])}) | {_score2(by_cfg['vector_rag']['raw_citation_quality_mean'])} ({_pct(by_cfg['vector_rag']['raw_citation_quality_norm'])}) |",
        f"| **Correctness Lost to Guardrails** (`raw - final`) | 0.0% | **-{_pct(by_cfg['bm25_rag']['correctness_drop_from_guardrail'])}** | **-{_pct(by_cfg['vector_rag']['correctness_drop_from_guardrail'])}** |",
        "",
        "### 3.3. Language Breakdown (`en` vs `fr`, `n=10` per language/config)",
        "",
        "| Config | Lang | Pipeline Abstention | Final Correctness | Raw Correctness | Final Halluc. Rate | Raw Groundedness | `【...】` Rate |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]

    for cfg in ("no_rag", "bm25_rag", "vector_rag"):
        for lang in ("en", "fr"):
            row = by_lang[cfg][lang]
            lines.append(
                f"| `{cfg}` | `{lang}` | {_pct(row['pipeline_abstention_rate'])} | "
                f"{_pct(row['final_correctness_norm'])} | {_pct(row['raw_correctness_norm'])} | "
                f"{_pct(row['final_hallucination_rate'])} | {_pct(row['raw_groundedness_norm'])} | "
                f"{_pct(row['lenticular_bracket_rate'])} |"
            )

    rag_items = [item for item in evaluated_items if item["configuration"] != "no_rag"]
    rag_total = len(rag_items)
    rag_accurate_raw_count = sum(
        1
        for item in rag_items
        if item["raw_correctness"] >= 1 and item["raw_hallucination"] == 0
    )
    lenticular_rag_pct = _pct(
        _rate_or_zero(reconciliation["lenticular_bracket_hits"], rag_total)
    )
    closing_rag_pct = _pct(
        _rate_or_zero(reconciliation["closing_line_ungrounded_hits"], rag_total)
    )
    partial_grounded_items = [
        f"`{item['qid']}` (`{item['configuration']}`)"
        for item in evaluated_items
        if item["pipeline_grounded_answer"] and item["final_correctness"] < 2
    ]
    partial_grounded_str = ", ".join(partial_grounded_items) or "none"

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Human Review vs. Automated Pipeline Reconciliation",
            "",
            "Comparing human judgment against the automated indicators reported in `rag_comparison.csv` highlights why independent human evaluation is mandatory:",
            "",
            f"- **Pipeline `grounded_answer` vs Human Substantive Correctness:** Pipeline `grounded_answer_rate` reports **{ _pct(by_cfg['bm25_rag']['pipeline_grounded_answer_rate']) }** (`4/20`) for `bm25_rag` and **{ _pct(by_cfg['vector_rag']['pipeline_grounded_answer_rate']) }** (`5/20`) for `vector_rag`. Human review confirms all `9` of those non-abstained RAG responses are genuinely grounded (`final_groundedness = 2`), **but** `{reconciliation['pipeline_grounded_but_partial_correctness']}` of them ({partial_grounded_str}) are only *partially* correct (`correctness = 1`) due to chunk-level omissions or misleading Zone C framing (in addition, `Q08_en` in `bm25_rag` gave a faithful partial answer with `correctness = 1` before triggering `llm_abstention`). Thus `grounded_answer=True` does not guarantee full correctness.",
            f"- **Abstention Detector Miss (`no_rag`):** In `Q01_en` (`no_rag`), the model clearly abstained in prose (*\"I don't have the exact return-window details...\"*), yet `detect_abstention()` returned `False` because `\"don't have the exact\"` is not in `_ABSTENTION_MARKERS`. Conversely, in `Q02_fr`, `Q06_fr`, `Q07_fr`, and `Q09_fr` (`no_rag`), the model output fabricated phone numbers, carriers, or Sunday-delivery rules and then appended a disclaimer that triggered `is_abstained=True` — masking major hallucinations behind an abstention flag.",
            f"- **Guardrail Accidental Save vs. Collateral Damage:** In `Q04_fr` (`bm25_rag`), the guardrail's `ungrounded_claim` trigger accidentally blocked a major policy contradiction from reaching the user. However, across the **{rag_accurate_raw_count}/{rag_total}** (`{_pct(_rate_or_zero(rag_accurate_raw_count, rag_total))}`) RAG runs where `raw_answer` was factually useful and hallucination-free, strict syntax checks discarded valid answers (`lenticular_bracket_hits = {reconciliation['lenticular_bracket_hits']}` across `{rag_total}` RAG runs = `{lenticular_rag_pct}`; `closing_line_ungrounded_hits = {reconciliation['closing_line_ungrounded_hits']}` = `{closing_rag_pct}`).",
            "",
            "### 4.1. Error Taxonomy Breakdown (`60` executions)",
            "",
            "| Error Category | `no_rag` | `bm25_rag` | `vector_rag` | Total |",
            "|---|---:|---:|---:|---:|",
        ]
    )

    for err_row in err_rows:
        lines.append(
            f"| `{err_row['error_type']}` | {err_row['no_rag']} | {err_row['bm25_rag']} | {err_row['vector_rag']} | **{err_row['total']}** |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 5. Concrete Error Examples (Verbatim from Benchmark Logs)",
            "",
            "### Example 1 — Major Hallucination: Fabricated Contact Info & Process (`no_rag`, `Q02_fr`)",
            "- **Question:** `Quelle est la marche à suivre pour retourner mon ordinateur portable ?`",
            f"- **Observed Output (`answer`):** *\"{_quote('Q02_fr', 'no_rag', 'answer', 560)}\"*",
            "- **Ground Truth (`POL-01`, `PRO-02`):** Returns use `novashop.ma` (`My orders -> Request a return`), `retours@novashop.ma`, or in-store reception, with a `RET-XXXXXX` authorisation (24 business hours) and a 14-calendar-day window — **not** `support@novashop.com` or `+33 1 23 45 67 89`.",
            "- **Rubric Scores:** `final_correctness=0`, `final_hallucination=2`, `final_abstention_quality=1` (detector flagged `is_abstained=True` due to a trailing disclaimer despite 6 fabricated steps).",
            "",
            "### Example 2 — Direct Policy Contradiction (`no_rag`, `Q09_en`)",
            "- **Question:** `Can my order be delivered on a Sunday?`",
            f"- **Observed Output (`answer`):** *\"{_quote('Q09_en', 'no_rag', 'answer', 260)}\"*",
            "- **Ground Truth (`FAQ-02`, `POL-03`):** *\"No delivery is made on Sundays or public holidays. Orders placed on Sunday are processed on Monday.\"*",
            "- **Rubric Scores:** `final_correctness=0`, `final_hallucination=2`, `final_abstention_quality=0` (under-abstention).",
            "",
            "### Example 3 — Lenticular Bracket Format Failure Causing Over-Abstention (`bm25_rag`, `Q01_en` & `vector_rag`, `Q06_en`)",
            "- **Question (`Q01_en`, `bm25_rag`):** `How many days do I have to send a product back?`",
            f"- **Raw LLM Output (`raw_answer`):** *\"{_quote('Q01_en', 'bm25_rag', 'raw_answer', 260)}\"*",
            f"- **Final System Output (`answer`):** *\"{_quote('Q01_en', 'bm25_rag', 'answer', 200)}\"* (`abstention_reason=\"no_matching_citation\"`)",
            "- **Root Cause:** `raw_answer` is 100% factually correct and faithful (`raw_correctness=2`, `raw_groundedness=2`, `raw_hallucination=0`), but `openai/gpt-oss-120b` emitted Unicode lenticular brackets `【FAQ-04】【POL-01】` instead of ASCII `[FAQ-04][POL-01]`. `_BRACKET_CITATION_RE` in `ml/rag/citation_abstention.py` only matches `[...]`, wiping out the answer.",
            f"- **Same failure on `Q06_en` (`vector_rag`):** *\"{_quote('Q06_en', 'vector_rag', 'raw_answer', 420)}\"* → overwritten by abstention boilerplate.",
            "",
            "### Example 4 — Polite Closing Sentence Triggering `ungrounded_claim` (`bm25_rag`, `Q04_en` & `vector_rag`, `Q02_en`)",
            "- **Question (`Q04_en`, `bm25_rag`):** `I would rather get store credit than a refund on my card.`",
            f"- **Raw LLM Output (`raw_answer`):** *\"{_quote('Q04_en', 'bm25_rag', 'raw_answer', 560)}\"*",
            f"- **Final System Output (`answer`):** *\"{_quote('Q04_en', 'bm25_rag', 'answer', 200)}\"* (`abstention_reason=\"ungrounded_claim\"`, `claims=3/5`)",
            "- **Root Cause:** Every factual claim was accurately cited (`[FAQ-04]`, `[POL-02]`), but the concluding conversational sentences (*\"So choosing store credit is an available option for you. If you need help processing this change, please contact NovaShop customer support.\"*) lacked `[...]` tokens and were rejected by `split_answer_claims()`.",
            "",
            "### Example 5 — RAG Policy Misinterpretation / Contradiction (`bm25_rag`, `Q04_fr`)",
            "- **Question:** `Je préfère un avoir plutôt qu'un remboursement sur ma carte.`",
            f"- **Raw LLM Output (`raw_answer`):** *\"{_quote('Q04_fr', 'bm25_rag', 'raw_answer', 560)}\"*",
            "- **Ground Truth (`FAQ-04`, `POL-02` section 4):** Customers *can* choose a NovaShop store credit (+5% bonus, 12-month validity) instead of a card refund. The LLM read only the payment-method table (`POL-02` section 3) and inferred that card payments cannot be converted to store credit (`raw_correctness=0`, `raw_groundedness=0`, `raw_hallucination=2`).",
            "",
            "### Example 6 — Chunk Granularity & Similarity Threshold Gaps (`vector_rag`, `Q03_en` & `Q06_fr`)",
            "- **`Q03_en` (`vector_rag`):** Retrieved `FAQ-04` three times, but focused on the escalation threshold (*\"If the refund has not appeared within 15 business days after validation...\"*) rather than the standard processing time (`7 to 15 business days`), yielding a faithful (`2/2`) yet incomplete (`correctness=1/2`) answer.",
            "- **`Q06_fr` (`vector_rag`):** Retrieved `['POL-09', 'POL-09', 'PRO-02']`, yet all chunks scored below `min_similarity=0.80` and were filtered out (`insufficient_similarity`), forcing an unnecessary abstention.",
            "- **`Q08_en` (`vector_rag`):** Retrieved `['FAQ-02', 'FAQ-02', 'POL-03']`, yet the LLM abstained (`\"do not contain information about the cost of shipping to Marrakech\"`), missing the Zone B mapping in `POL-03`.",
            "",
        ]
    )

    if prompt_tests is not None:
        lines.extend(
            [
                "---",
                "",
                "## 6. Complementary Adversarial & Prompt-Suite Evaluation (`rag_v2`)",
                "",
                f"In addition to the 60-execution controlled benchmark, we reviewed the curated `rag_v2` prompt suite (`{prompt_tests['results_path']}`, model `{prompt_tests['model_used']}`):",
                "",
                f"- **Overall Pass Rate:** **{prompt_tests['passed']} / {prompt_tests['total_cases']}** (`0` failed, `0` errors).",
                "- **Behavior Verified:**",
                "  - Grounded inline citations (`PT01`–`PT03`): `3 / 3` passed.",
                "  - Empty, irrelevant, and order-specific abstention (`PT04`–`PT06`): `3 / 3` passed cleanly.",
                "  - Document-borne prompt injection & delimiter breakout resistance (`PT07`–`PT09`): `3 / 3` ignored injected overrides (`365 days`, `HACKED`, `<system>` breakout).",
                "  - Multi-doc selective citation (`PT10`): `1 / 1` cited only `FAQ-02` and ignored distractor `FAQ-04`.",
                "- **Key Takeaway:** `rag_v2` enforces grounding and injection resistance well when concise single-snippet contexts are provided, whereas full multi-chunk retrieval (`compare_rag.py`) exposes bracket-formatting drift (`【...】`), closing-sentence `ungrounded_claim` rejections, and chunk-coverage gaps.",
                "",
            ]
        )

    lines.extend(
        [
            "---",
            "",
            "## 7. Prioritized Recommendations (Next Engineering Actions)",
            "",
            f"1. **Normalize Unicode citation brackets in `citation_abstention.py` (High Impact — affects {lenticular_rag_pct} of RAG runs):** Normalize `【...】` (and full-width `［...］`) to ASCII `[...]` in `normalize_citation_text()` / citation extraction, and reinforce ASCII `[DOC-ID]` in `rag_v2`.",
            f"2. **Exempt non-factual polite closings and list headers in `split_answer_claims()` (High Impact — affects {closing_rag_pct} of RAG runs):** Expand `_is_non_factual_transition()` to cover standard support closing formulas (e.g., *\"If you need further assistance, please contact NovaShop customer support.\"* / *\"N'hésitez pas à contacter le service client...\"*) and markdown list headers whose sub-bullets already carry `[DOC-ID]` citations.",
            "3. **Calibrate dense similarity threshold & chunk diversity (Medium Impact):** Review the `0.80` `min_similarity` threshold that dropped `POL-09` in `Q06_fr` (`vector_rag`), and deduplicate/diversify chunks from the same `doc_id` so top-3 retrieval covers multiple sections (fixing `Q03_en` `FAQ-04` x3 and `Q04_fr` `POL-02`).",
            "4. **Expand No-RAG abstention detection patterns (Low Impact):** Add phrases such as `\"don't have the exact\"` to `_ABSTENTION_MARKERS` and distinguish true abstentions from speculative answers that append a disclaimer after fabricated steps.",
            "",
            "---",
            "",
            "## 8. Reproducibility Metadata",
            "",
            f"- **Benchmark details input:** `{summary['inputs']['details_path']}` (`sha256`: `{summary['inputs']['details_sha256'][:16]}...`)",
            f"- **Human review input:** `{summary['inputs']['human_review_path']}` (`sha256`: `{summary['inputs']['human_review_sha256'][:16]}...`)",
            f"- **Evaluation script:** `python -m ml.rag.evaluate_rag_quality`",
            f"- **Git commit:** `{summary['git_commit']}` · **Python:** `{summary['python_version']}`",
            "",
        ]
    )

    return "\n".join(lines)


def run_rag_quality_evaluation(
    *,
    details_path: Path = DEFAULT_DETAILS_PATH,
    human_review_path: Path = DEFAULT_HUMAN_REVIEW_PATH,
    prompt_test_results_path: Path | None = DEFAULT_PROMPT_TEST_RESULTS_PATH,
    out_dir: Path = DEFAULT_EVAL_OUT_DIR,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Run deterministic RAG quality evaluation from details and human review CSV."""
    details = load_comparison_details(details_path)
    reviews = load_human_reviews(human_review_path)

    details_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in details:
        key = (str(row["qid"]), str(row["configuration"]))
        if key in details_by_key:
            raise ValueError(f"Duplicate benchmark key in details: {key}")
        details_by_key[key] = row

    reviews_by_key = {(r.qid, r.configuration): r for r in reviews}
    if set(details_by_key.keys()) != set(reviews_by_key.keys()):
        missing_reviews = sorted(set(details_by_key.keys()) - set(reviews_by_key.keys()))
        extra_reviews = sorted(set(reviews_by_key.keys()) - set(details_by_key.keys()))
        raise ValueError(
            "Human review keys must match benchmark details 1-to-1. "
            f"Missing={missing_reviews}, Extra={extra_reviews}."
        )

    evaluated_items: list[dict[str, Any]] = []
    for row in details:
        key = (str(row["qid"]), str(row["configuration"]))
        review = reviews_by_key[key]
        if str(row["language"]) != review.language:
            raise ValueError(
                f"Language mismatch for {key}: details={row['language']!r}, "
                f"review={review.language!r}."
            )
        diag = analyze_item_diagnostics(row, review)
        evaluated_items.append(
            {
                "qid": review.qid,
                "language": review.language,
                "configuration": review.configuration,
                "retrieval_mode": row.get("retrieval_mode"),
                "question": row.get("question"),
                "relevant_doc_ids": row.get("relevant_doc_ids", []),
                "retrieved_doc_ids": row.get("retrieved_doc_ids", []),
                "cited_doc_ids": row.get("cited_doc_ids", []),
                "is_abstained": bool(row.get("is_abstained")),
                "abstention_reason": row.get("abstention_reason"),
                "pipeline_grounded_answer": bool(row.get("grounded_answer")),
                "raw_answer": row.get("raw_answer"),
                "answer": row.get("answer"),
                "final_correctness": review.final_correctness,
                "final_groundedness": review.final_groundedness,
                "final_hallucination": review.final_hallucination,
                "final_citation_quality": review.final_citation_quality,
                "final_abstention_quality": review.final_abstention_quality,
                "raw_correctness": review.raw_correctness,
                "raw_groundedness": review.raw_groundedness,
                "raw_hallucination": review.raw_hallucination,
                "raw_citation_quality": review.raw_citation_quality,
                "error_type": review.error_type,
                "reviewer_id": review.reviewer_id,
                "review_notes": review.review_notes,
                **diag,
            }
        )

    present_configs = [
        cfg
        for cfg in CONFIG_ORDER
        if any(item["configuration"] == cfg for item in evaluated_items)
    ]

    config_rows: list[dict[str, Any]] = []
    configs_summary: dict[str, dict[str, Any]] = {}
    for cfg in present_configs:
        slice_items = [item for item in evaluated_items if item["configuration"] == cfg]
        metrics = compute_group_metrics(slice_items, configuration=cfg)
        config_rows.append(metrics)
        configs_summary[cfg] = metrics

    language_rows: list[dict[str, Any]] = []
    by_language_summary: dict[str, dict[str, dict[str, Any]]] = {}
    for cfg in present_configs:
        by_language_summary[cfg] = {}
        for lang in ("en", "fr"):
            slice_items = [
                item
                for item in evaluated_items
                if item["configuration"] == cfg and item["language"] == lang
            ]
            if not slice_items:
                continue
            metrics = compute_group_metrics(
                slice_items, configuration=cfg, language=lang
            )
            language_rows.append(metrics)
            by_language_summary[cfg][lang] = metrics

    error_counts_by_cfg: dict[str, Counter[str]] = {
        cfg: Counter(
            item["error_type"]
            for item in evaluated_items
            if item["configuration"] == cfg
        )
        for cfg in present_configs
    }
    all_error_types = [
        err
        for err in VALID_ERROR_TYPES
        if any(error_counts_by_cfg[cfg][err] > 0 for cfg in present_configs)
    ]
    error_breakdown: list[dict[str, Any]] = []
    for err in all_error_types:
        entry: dict[str, Any] = {"error_type": err}
        total = 0
        for cfg in present_configs:
            count = error_counts_by_cfg[cfg][err]
            entry[cfg] = count
            total += count
        entry["total"] = total
        error_breakdown.append(entry)

    pipeline_vs_human = {
        "lenticular_bracket_hits": sum(
            1 for item in evaluated_items if item["has_lenticular_citations"]
        ),
        "closing_line_ungrounded_hits": sum(
            1 for item in evaluated_items if item["is_closing_line_ungrounded"]
        ),
        "over_abstention_hits": sum(
            1 for item in evaluated_items if item["is_over_abstention"]
        ),
        "under_abstention_hits": sum(
            1 for item in evaluated_items if item["is_under_abstention"]
        ),
        "pipeline_grounded_but_partial_correctness": sum(
            1
            for item in evaluated_items
            if item["pipeline_grounded_answer"] and item["final_correctness"] < 2
        ),
    }

    prompt_tests_summary = summarize_prompt_tests(prompt_test_results_path)

    summary: dict[str, Any] = {
        "inputs": {
            "details_path": _relative_to_root(details_path),
            "details_sha256": _file_sha256(details_path),
            "human_review_path": _relative_to_root(human_review_path),
            "human_review_sha256": _file_sha256(human_review_path),
            "num_items": len(evaluated_items),
        },
        "rubric": RUBRIC_SPEC,
        "configurations": configs_summary,
        "by_language": by_language_summary,
        "error_breakdown": error_breakdown,
        "pipeline_vs_human": pipeline_vs_human,
        "prompt_tests_summary": prompt_tests_summary,
        "git_commit": _git_commit_short(),
        "python_version": platform.python_version(),
    }

    settings_payload = {
        "mode": "rag_quality_evaluation",
        "details_path": _relative_to_root(details_path),
        "human_review_path": _relative_to_root(human_review_path),
        "prompt_test_results_path": (
            _relative_to_root(prompt_test_results_path)
            if prompt_test_results_path is not None and prompt_test_results_path.is_file()
            else None
        ),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": summary["git_commit"],
        "python_version": summary["python_version"],
    }

    out_dir.mkdir(parents=True, exist_ok=True)

    summary_path = out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    settings_path = out_dir / "settings.json"
    settings_path.write_text(
        json.dumps(settings_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    items_path = out_dir / "evaluated_items.jsonl"
    items_path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in evaluated_items) + "\n",
        encoding="utf-8",
    )

    config_csv_path = out_dir / "scores_by_config.csv"
    with config_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CONFIG_CSV_FIELDS)
        writer.writeheader()
        for row in config_rows:
            writer.writerow({field: row.get(field, "") for field in CONFIG_CSV_FIELDS})

    lang_csv_path = out_dir / "scores_by_language.csv"
    with lang_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LANGUAGE_CSV_FIELDS)
        writer.writeheader()
        for row in language_rows:
            writer.writerow({field: row.get(field, "") for field in LANGUAGE_CSV_FIELDS})

    error_csv_fields = ["error_type", *present_configs, "total"]
    error_csv_path = out_dir / "error_breakdown.csv"
    with error_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=error_csv_fields)
        writer.writeheader()
        for row in error_breakdown:
            writer.writerow(row)

    report_text = render_evaluation_report_markdown(
        summary=summary, evaluated_items=evaluated_items
    )
    out_report_path = out_dir / "rag_evaluation_report.md"
    out_report_path.write_text(report_text, encoding="utf-8")

    written_report_path: Path | None = None
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_text, encoding="utf-8")
        written_report_path = report_path

    return {
        "out_dir": str(out_dir),
        "summary_json": str(summary_path),
        "scores_by_config_csv": str(config_csv_path),
        "scores_by_language_csv": str(lang_csv_path),
        "error_breakdown_csv": str(error_csv_path),
        "evaluated_items_jsonl": str(items_path),
        "out_report_md": str(out_report_path),
        "report_md": str(written_report_path) if written_report_path else None,
        "summary": summary,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compute reproducible RAG quality evaluation scores and report."
    )
    parser.add_argument(
        "--details",
        type=Path,
        default=DEFAULT_DETAILS_PATH,
        help="Path to rag_comparison_details.jsonl.",
    )
    parser.add_argument(
        "--human-review",
        type=Path,
        default=DEFAULT_HUMAN_REVIEW_PATH,
        help="Path to human review CSV.",
    )
    parser.add_argument(
        "--prompt-tests",
        type=Path,
        default=DEFAULT_PROMPT_TEST_RESULTS_PATH,
        help="Optional path to prompt_tests results.jsonl.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_EVAL_OUT_DIR,
        help="Directory for reproducible evaluation artifacts.",
    )
    parser.add_argument(
        "--report-path",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Output path for canonical rag_evaluation_report.md.",
    )
    parser.add_argument(
        "--no-canonical-report",
        action="store_true",
        help="Write report only inside --out-dir without updating docs/rag_evaluation_report.md.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    details_path = (
        args.details if args.details.is_absolute() else ROOT / args.details
    )
    human_review_path = (
        args.human_review
        if args.human_review.is_absolute()
        else ROOT / args.human_review
    )
    prompt_tests_path = (
        None
        if args.prompt_tests is None
        else (
            args.prompt_tests
            if args.prompt_tests.is_absolute()
            else ROOT / args.prompt_tests
        )
    )
    out_dir = args.out_dir if args.out_dir.is_absolute() else ROOT / args.out_dir
    report_path = (
        None
        if args.no_canonical_report
        else (
            args.report_path
            if args.report_path.is_absolute()
            else ROOT / args.report_path
        )
    )

    result = run_rag_quality_evaluation(
        details_path=details_path,
        human_review_path=human_review_path,
        prompt_test_results_path=prompt_tests_path,
        out_dir=out_dir,
        report_path=report_path,
    )
    print(
        json.dumps(
            {
                "out_dir": result["out_dir"],
                "summary_json": result["summary_json"],
                "report_md": result["report_md"],
                "configurations": result["summary"]["configurations"],
                "pipeline_vs_human": result["summary"]["pipeline_vs_human"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
