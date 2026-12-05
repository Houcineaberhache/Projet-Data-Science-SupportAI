"""Reproducible zero-context (no-RAG) LLM baseline runner on evaluation questions.

Run from the repository root:
    python -m ml.rag.baseline_no_rag --dry-run
    python -m ml.rag.baseline_no_rag --questions ml/retrieval/evaluation/test_set.jsonl --limit 5

The script stores prompts, settings, per-question outputs, and a summary.
No retrieved documents or internal knowledge-base content are sent to the LLM.
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_DEV_QUESTIONS,
    EXPERIMENTS_DIR,
    FALLBACK_MODEL,
    PRIMARY_MODEL,
    ROOT,
    ProviderConfig,
    resolve_provider_config,
)
from .llm_client import GenerationSettings, LLMClientError, OpenAICompatibleLLMClient
from .prompts import NO_RAG_PROMPT_VERSION, build_no_rag_messages, export_prompt_spec


def load_evaluation_questions(
    path: Path, limit: int | None = None
) -> list[dict[str, Any]]:
    """Load and normalize evaluation questions from a JSONL or CSV file."""
    if not path.is_file():
        raise FileNotFoundError(f"Evaluation questions file not found: {path}")
    if limit is not None and limit < 1:
        raise ValueError("--limit must be >= 1")

    questions: list[dict[str, Any]] = []
    suffix = path.suffix.lower()

    if suffix == ".jsonl":
        with path.open(encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid JSON on line {line_number} of {path}: {exc}"
                    ) from exc
                if not isinstance(item, dict):
                    raise ValueError(
                        f"Expected a JSON object on line {line_number} of {path}"
                    )
                questions.append(_normalize_question_item(item, line_number))
    elif suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise ValueError(f"CSV file has no header: {path}")
            for row_number, row in enumerate(reader, start=2):
                questions.append(_normalize_question_item(dict(row), row_number))
    else:
        raise ValueError(
            f"Unsupported questions format: {path.suffix}. Expected .jsonl or .csv"
        )

    if limit is not None:
        questions = questions[:limit]
    if not questions:
        raise ValueError(f"No evaluation questions found in: {path}")
    return questions


def _normalize_question_item(item: dict[str, Any], index: int) -> dict[str, Any]:
    question_text = str(item.get("question") or item.get("text") or "").strip()
    if not question_text:
        raise ValueError(f"Missing 'question' text at record #{index}")

    relevant = item.get("relevant_doc_ids") or []
    if isinstance(relevant, str):
        relevant = [part.strip() for part in relevant.split("|") if part.strip()]
    elif not isinstance(relevant, list):
        raise ValueError(
            f"'relevant_doc_ids' must be a list or pipe-separated string at record #{index}"
        )

    return {
        "qid": str(item.get("qid") or f"Q{index:03d}"),
        "language": str(item.get("language") or item.get("lang") or "unknown"),
        "question": question_text,
        "intent": item.get("intent"),
        # Evaluation metadata only. This field is never added to LLM messages.
        "relevant_doc_ids": relevant,
    }


def _validate_run_args(
    settings: GenerationSettings, sleep_seconds: float, limit: int | None
) -> None:
    if sleep_seconds < 0:
        raise ValueError("--sleep must be >= 0")
    if limit is not None and limit < 1:
        raise ValueError("--limit must be >= 1")
    if settings.timeout_seconds <= 0:
        raise ValueError("--timeout must be > 0")
    if settings.max_tokens < 1:
        raise ValueError("--max-tokens must be >= 1")
    if not 0.0 <= settings.temperature <= 2.0:
        raise ValueError("--temperature must be between 0 and 2")
    if not 0.0 < settings.top_p <= 1.0:
        raise ValueError("--top-p must be greater than 0 and at most 1")


def _git_commit_short() -> str | None:
    try:
        result = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return result.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _relative_to_root(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _percentile(sorted_values: list[float], percentile: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    position = (len(sorted_values) - 1) * percentile
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    fraction = position - low
    value = sorted_values[low] * (1.0 - fraction) + sorted_values[high] * fraction
    return round(value, 2)


def _build_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    succeeded = [record for record in records if record["error"] is None]
    failed = [record for record in records if record["error"] is not None]
    latencies = sorted(
        record["latency_ms"]
        for record in succeeded
        if record["latency_ms"] is not None
    )

    by_language: dict[str, dict[str, int]] = {}
    for record in records:
        language = record["language"]
        bucket = by_language.setdefault(
            language, {"total": 0, "succeeded": 0, "failed": 0, "fallback": 0}
        )
        bucket["total"] += 1
        if record["error"] is None:
            bucket["succeeded"] += 1
            if record["used_fallback"] is True:
                bucket["fallback"] += 1
        else:
            bucket["failed"] += 1

    return {
        "total_questions": len(records),
        "succeeded": len(succeeded),
        "failed": len(failed),
        "primary_model_count": sum(
            1 for record in succeeded if record["used_fallback"] is False
        ),
        "fallback_model_count": sum(
            1 for record in succeeded if record["used_fallback"] is True
        ),
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 2) if latencies else None,
            "median": round(statistics.median(latencies), 2) if latencies else None,
            "p95": _percentile(latencies, 0.95),
        },
        "tokens": {
            "prompt_tokens": sum(r["prompt_tokens"] or 0 for r in succeeded),
            "completion_tokens": sum(r["completion_tokens"] or 0 for r in succeeded),
            "total_tokens": sum(r["total_tokens"] or 0 for r in succeeded),
        },
        "by_language": by_language,
    }


def _make_output_dir(out_dir: Path | None, questions_path: Path) -> Path:
    """Create a unique run directory by default, avoiding accidental overwrites."""
    if out_dir is not None:
        target = out_dir
        if target.exists() and any(target.iterdir()):
            raise FileExistsError(
                f"Output directory is not empty: {target}. "
                "Choose another --out-dir to preserve previous results."
            )
    else:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = (
            EXPERIMENTS_DIR
            / "no_rag_baseline"
            / questions_path.stem
            / timestamp
        )
    target.mkdir(parents=True, exist_ok=True)
    return target


def run_no_rag_baseline(
    questions_path: Path = DEFAULT_DEV_QUESTIONS,
    out_dir: Path | None = None,
    settings: GenerationSettings | None = None,
    provider_config: ProviderConfig | None = None,
    llm_client: OpenAICompatibleLLMClient | None = None,
    limit: int | None = None,
    sleep_seconds: float = 0.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run the no-RAG baseline and persist all experiment artifacts."""
    cfg = settings or GenerationSettings()
    provider = provider_config or resolve_provider_config()
    _validate_run_args(cfg, sleep_seconds, limit)
    questions = load_evaluation_questions(questions_path, limit=limit)

    if not dry_run and not provider.api_key and llm_client is None:
        raise LLMClientError(
            "No LLM API key found. Set GROQ_API_KEY, OPENROUTER_API_KEY, "
            "or LLM_API_KEY in your environment or .env file. "
            "Use --dry-run to test artifact generation without an API call."
        )

    target_dir = _make_output_dir(out_dir, questions_path)
    example_messages = build_no_rag_messages(questions[0]["question"])
    prompts_payload = {
        **export_prompt_spec(),
        "example_messages": example_messages,
    }
    (target_dir / "prompts.json").write_text(
        json.dumps(prompts_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    settings_payload = {
        "mode": "no_rag",
        "dry_run": dry_run,
        "provider": provider.provider,
        "base_url": provider.base_url,
        "primary_model": cfg.primary_model,
        "fallback_model": cfg.fallback_model,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "max_tokens": cfg.max_tokens,
        "seed": cfg.seed,
        "timeout_seconds": cfg.timeout_seconds,
        "prompt_version": NO_RAG_PROMPT_VERSION,
        "questions_path": _relative_to_root(questions_path),
        "num_questions": len(questions),
        "sleep_seconds": sleep_seconds,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit_short(),
        "python_version": platform.python_version(),
    }
    (target_dir / "settings.json").write_text(
        json.dumps(settings_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    owns_client = llm_client is None and not dry_run
    client = (
        OpenAICompatibleLLMClient(provider_config=provider, settings=cfg)
        if owns_client
        else llm_client
    )

    records: list[dict[str, Any]] = []
    try:
        for index, item in enumerate(questions):
            messages = build_no_rag_messages(item["question"])
            base_record = {
                "qid": item["qid"],
                "language": item["language"],
                "intent": item["intent"],
                "question": item["question"],
                "relevant_doc_ids": item["relevant_doc_ids"],
                "prompt_version": NO_RAG_PROMPT_VERSION,
                "system_prompt": messages[0]["content"],
                "user_prompt": messages[1]["content"],
            }

            if dry_run:
                records.append({
                    **base_record,
                    "answer": "[DRY RUN - no LLM call made]",
                    "model_used": cfg.primary_model,
                    "used_fallback": False,
                    "fallback_reason": None,
                    "latency_ms": 0.0,
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "total_tokens": None,
                    "finish_reason": "dry_run",
                    "response_id": None,
                    "error": None,
                })
            else:
                try:
                    assert client is not None
                    response = client.generate(messages, settings=cfg)
                    records.append({
                        **base_record,
                        "answer": response.answer,
                        "model_used": response.model_used,
                        "used_fallback": response.used_fallback,
                        "fallback_reason": response.fallback_reason,
                        "latency_ms": response.latency_ms,
                        "prompt_tokens": response.prompt_tokens,
                        "completion_tokens": response.completion_tokens,
                        "total_tokens": response.total_tokens,
                        "finish_reason": response.finish_reason,
                        "response_id": response.response_id,
                        "error": None,
                    })
                except LLMClientError as exc:
                    records.append({
                        **base_record,
                        "answer": "",
                        "model_used": None,
                        # A failed request does not prove that fallback succeeded.
                        "used_fallback": None,
                        "fallback_reason": None,
                        "latency_ms": None,
                        "prompt_tokens": None,
                        "completion_tokens": None,
                        "total_tokens": None,
                        "finish_reason": None,
                        "response_id": None,
                        "error": str(exc),
                    })
                except Exception as exc:
                    # Preserve the question-level failure and continue the batch.
                    records.append({
                        **base_record,
                        "answer": "",
                        "model_used": None,
                        "used_fallback": None,
                        "fallback_reason": None,
                        "latency_ms": None,
                        "prompt_tokens": None,
                        "completion_tokens": None,
                        "total_tokens": None,
                        "finish_reason": None,
                        "response_id": None,
                        "error": f"Unexpected {type(exc).__name__}: {exc}",
                    })

            if sleep_seconds > 0 and index + 1 < len(questions):
                time.sleep(sleep_seconds)
    finally:
        if owns_client and client is not None:
            client.close()

    with (target_dir / "outputs.jsonl").open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    csv_fields = [
        "qid", "language", "intent", "question", "answer", "model_used",
        "used_fallback", "latency_ms", "total_tokens", "error",
    ]
    with (target_dir / "outputs.csv").open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(
            {field: record.get(field) for field in csv_fields}
            for record in records
        )

    summary = _build_summary(records)
    (target_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return {
        "out_dir": str(target_dir),
        "settings": settings_payload,
        "summary": summary,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a reproducible zero-context (no-RAG) LLM baseline."
    )
    parser.add_argument(
        "--questions", type=Path, default=DEFAULT_DEV_QUESTIONS,
        help="Evaluation questions file (.jsonl or .csv).",
    )
    parser.add_argument(
        "--out-dir", type=Path, default=None,
        help="Optional output directory. It must be empty or not exist.",
    )
    parser.add_argument("--primary-model", default=PRIMARY_MODEL)
    parser.add_argument("--fallback-model", default=FALLBACK_MODEL)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--top-p", type=float, default=1.0)
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.0)
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Write prompts/settings and placeholder outputs without calling the API.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    questions_path = (
        args.questions
        if args.questions.is_absolute()
        else ROOT / args.questions
    )
    out_dir = (
        None if args.out_dir is None
        else args.out_dir if args.out_dir.is_absolute()
        else ROOT / args.out_dir
    )

    try:
        settings = GenerationSettings(
            primary_model=args.primary_model,
            fallback_model=args.fallback_model,
            temperature=args.temperature,
            top_p=args.top_p,
            max_tokens=args.max_tokens,
            seed=args.seed,
            timeout_seconds=args.timeout,
        )
        provider = resolve_provider_config(base_url=args.base_url)
        result = run_no_rag_baseline(
            questions_path=questions_path,
            out_dir=out_dir,
            settings=settings,
            provider_config=provider,
            limit=args.limit,
            sleep_seconds=args.sleep,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"Error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result["summary"], indent=2, ensure_ascii=False))
    print(f"Artifacts written to: {result['out_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
