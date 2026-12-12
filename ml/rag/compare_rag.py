
"""Reproducible comparison of No-RAG, BM25-RAG, and Vector-RAG on fixed questions.

Runs the exact same fixed question set and generation hyperparameters across:
1. ``no_rag``      — Zero-context LLM baseline
2. ``bm25_rag``    — Grounded RAG with lexical BM25 retrieval (``mode="bm25"``)
3. ``vector_rag``  — Grounded RAG with dense vector retrieval (``mode="dense"``)

Run from the repository root:
    python -m ml.rag.compare_rag --dry-run
    python -m ml.rag.compare_rag --questions ml/retrieval/evaluation/dev_set.jsonl --sleep 0.3
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import statistics
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .baseline_no_rag import (
    _git_commit_short,
    _percentile,
    _relative_to_root,
    _validate_run_args,
    load_evaluation_questions,
)
from .citation_abstention import (
    _is_non_factual_transition,
    attach_source_ids_to_claims,
    detect_abstention,
    normalize_citation_text,
    resolve_document_identifier,
)
from .config import (
    DEFAULT_DEV_QUESTIONS,
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_RAG_MAX_TOKENS,
    DEFAULT_RETRIEVAL_TOP_K,
    EXPERIMENTS_DIR,
    FALLBACK_MODEL,
    PRIMARY_MODEL,
    ROOT,
    ProviderConfig,
    resolve_min_similarity,
    resolve_provider_config,
    resolve_retrieval_service_url,
)
from .llm_client import (
    GenerationResult,
    GenerationSettings,
    LLMClientError,
    OpenAICompatibleLLMClient,
)
from .pipeline import _UNSET, RAGPipeline
from .prompts import (
    NO_RAG_PROMPT_VERSION,
    RAG_PROMPT_VERSION,
    build_no_rag_messages,
    list_rag_prompt_versions,
)
from .retriever_client import (
    BaseRetriever,
    HttpRetrieverClient,
    RetrievalLanguage,
    RetrievalMode,
    RetrievalResult,
    RetrievedDocument,
)

DEFAULT_CANONICAL_COMPARISON_CSV = EXPERIMENTS_DIR / "rag_comparison.csv"

COMPARISON_CONFIGS: tuple[tuple[str, str | None], ...] = (
    ("no_rag", None),
    ("bm25_rag", "bm25"),
    ("vector_rag", "dense"),
)

SUMMARY_CSV_FIELDS: tuple[str, ...] = (
    "configuration",
    "retrieval_mode",
    "prompt_version",
    "num_questions",
    "succeeded",
    "failed",
    "answer_rate",
    "abstention_rate",
    "grounded_answer_rate",
    "retrieval_hit_rate",
    "retrieval_recall_at_k",
    "citation_rate",
    "citation_hit_rate",
    "citation_precision",
    "citation_recall",
    "claim_grounding_rate",
    "avg_citations_per_answer",
    "avg_sources_returned",
    "mean_retrieval_ms",
    "mean_generation_ms",
    "mean_latency_ms",
    "median_latency_ms",
    "p95_latency_ms",
    "mean_total_tokens",
    "total_tokens_sum",
    "fallback_rate",
    "grounded_rate_en",
    "grounded_rate_fr",
    "citation_hit_rate_en",
    "citation_hit_rate_fr",
)

QUESTION_CSV_FIELDS: tuple[str, ...] = (
    "qid",
    "language",
    "intent",
    "configuration",
    "retrieval_mode",
    "question",
    "relevant_doc_ids",
    "retrieved_doc_ids",
    "cited_doc_ids",
    "is_abstained",
    "grounded_answer",
    "retrieval_hit",
    "retrieval_recall_at_k",
    "citation_hit",
    "citation_precision",
    "citation_recall",
    "claim_grounding_rate",
    "retrieval_latency_ms",
    "generation_latency_ms",
    "total_latency_ms",
    "total_tokens",
    "model_used",
    "used_fallback",
    "fallback_reason",
    "error",
    "answer",
    "raw_answer",
    "abstention_reason",
    "citation_tokens",
    "unmatched_citations",
)


class _RecordingRetriever:
    """Wrap a BaseRetriever to capture all retrieved document IDs per query."""

    def __init__(self, inner: BaseRetriever) -> None:
        self._inner = inner
        self.last_result: RetrievalResult | None = None

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
    ) -> RetrievalResult:
        result = self._inner.retrieve(
            query,
            top_k=top_k,
            language=language,
            mode=mode,
            filters=filters,
        )
        self.last_result = result
        return result


class _DryRunRetriever:
    """Deterministic offline retriever stub for ``--dry-run`` validation."""

    _DOCS = (
        RetrievedDocument(
            doc_name="FAQ-04 · Frequently Asked Questions — Returns and refunds",
            doc_id="FAQ-04",
            section="Returns",
            rank=1,
            score=0.94,
            similarity=0.88,
            snippet="Returns are accepted within 14 calendar days from receipt.",
        ),
        RetrievedDocument(
            doc_name="POL-01 · Politique de retours et d'échanges",
            doc_id="POL-01",
            section="Retours",
            rank=2,
            score=0.90,
            similarity=0.85,
            snippet="Les frais de retour sont de 39 MAD pour un changement d'avis.",
        ),
    )

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
    ) -> RetrievalResult:
        del filters
        active_mode: RetrievalMode = mode or "dense"
        docs = list(self._DOCS[:top_k])

        if active_mode == "bm25" and len(docs) > 1:
            docs = [docs[1], docs[0]][:top_k]

        lang: RetrievalLanguage = (
            language if language in ("en", "fr") else "en"
        )

        return RetrievalResult(
            query=query,
            mode=active_mode,
            language_used=lang,
            latency_ms=1.5 if active_mode == "bm25" else 8.0,
            results=docs,
        )


class _DryRunLLMClient:
    """Deterministic offline LLM stub for ``--dry-run`` validation."""

    def __init__(self, settings: GenerationSettings) -> None:
        self.settings = settings

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings | None = None,
    ) -> GenerationResult:
        cfg = settings or self.settings
        user_msg = messages[-1]["content"]

        if "<retrieved_evidence>" in user_msg:
            if "NO_RETRIEVED_EVIDENCE" in user_msg:
                answer = (
                    "I do not have enough information in the provided "
                    "NovaShop documents to confirm this."
                )
            elif "doc_id: FAQ-04" in user_msg:
                answer = (
                    "Returns are accepted within 14 calendar days from receipt "
                    "[FAQ-04]."
                )
            else:
                answer = (
                    "Les frais de retour sont de 39 MAD pour un changement "
                    "d'avis [POL-01]."
                )
        else:
            answer = (
                "I cannot confirm exact NovaShop policy timeframes without "
                "consulting the internal documents."
            )

        return GenerationResult(
            answer=answer,
            model_used=cfg.primary_model,
            primary_model=cfg.primary_model,
            fallback_model=cfg.fallback_model,
            used_fallback=False,
            latency_ms=12.0,
            prompt_tokens=60,
            completion_tokens=20,
            total_tokens=80,
            finish_reason="stop",
        )


def _normalize_doc_id(identifier: str) -> str:
    """Normalize a doc ID or leading `CODE-NN` label for ground-truth matching."""
    cleaned = identifier.strip()

    if " · " in cleaned:
        cleaned = cleaned.split(" · ", 1)[0].strip()

    return normalize_citation_text(cleaned)


def _compute_record_metrics(
    *,
    relevant_doc_ids: Sequence[str],
    retrieved_doc_ids: Sequence[str],
    cited_doc_ids: Sequence[str],
    is_abstained: bool,
    answer: str,
    claim_attributions: Sequence[Any],
    error: str | None,
) -> dict[str, Any]:
    """Compute comparable per-question quality and citation metrics."""
    relevant_set = {
        _normalize_doc_id(doc_id)
        for doc_id in relevant_doc_ids
        if str(doc_id).strip()
    }
    retrieved_set = {
        _normalize_doc_id(doc_id)
        for doc_id in retrieved_doc_ids
        if str(doc_id).strip()
    }
    cited_set = {
        _normalize_doc_id(doc_id)
        for doc_id in cited_doc_ids
        if str(doc_id).strip()
    }

    retrieval_hit = bool(relevant_set & retrieved_set) if relevant_set else False

    retrieval_recall = (
        len(relevant_set & retrieved_set) / len(relevant_set)
        if relevant_set
        else 0.0
    )

    grounded_answer = (
        not is_abstained
        and bool(cited_doc_ids)
        and error is None
    )
    active_cited_set = cited_set if grounded_answer else set()

    citation_hit = (
        bool(relevant_set & active_cited_set)
        if relevant_set and grounded_answer
        else False
    )

    citation_precision = (
        len(relevant_set & active_cited_set) / len(active_cited_set)
        if active_cited_set
        else 0.0
    )

    citation_recall = (
        len(relevant_set & active_cited_set) / len(relevant_set)
        if relevant_set and grounded_answer
        else 0.0
    )

    factual_claims = [
        item
        for item in claim_attributions
        if not _is_non_factual_transition(item.claim)
    ]

    total_claims = len(factual_claims)

    grounded_claims = sum(
        1
        for item in factual_claims
        if getattr(item, "is_grounded", False)
    )

    claim_grounding_rate = (
        grounded_claims / total_claims
        if total_claims > 0
        else 0.0
    )

    return {
        "answer_non_empty": bool(answer.strip()) and error is None,
        "has_citations": bool(cited_set),
        "grounded_answer": grounded_answer,
        "retrieval_hit": retrieval_hit,
        "retrieval_recall_at_k": round(retrieval_recall, 4),
        "citation_hit": citation_hit,
        "citation_precision": round(citation_precision, 4),
        "citation_recall": round(citation_recall, 4),
        "total_claims": total_claims,
        "grounded_claims": grounded_claims,
        "claim_grounding_rate": round(claim_grounding_rate, 4),
    }


def _safe_mean(values: Sequence[float | int]) -> float:
    return round(float(statistics.mean(values)), 4) if values else 0.0


def _aggregate_configuration(
    config_name: str,
    retrieval_mode: str | None,
    prompt_version: str,
    records: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate quality, citation, and latency metrics for one configuration."""
    succeeded = [r for r in records if r["error"] is None]
    failed = [r for r in records if r["error"] is not None]
    n_succ = len(succeeded)

    retrieval_latencies = [
        float(r["retrieval_latency_ms"])
        for r in succeeded
        if r["retrieval_latency_ms"] is not None
    ]
    generation_latencies = [
        float(r["generation_latency_ms"])
        for r in succeeded
        if r["generation_latency_ms"] is not None
    ]
    total_latencies = sorted(
        float(r["total_latency_ms"])
        for r in succeeded
        if r["total_latency_ms"] is not None
    )
    token_totals = [
        int(r["total_tokens"])
        for r in succeeded
        if r["total_tokens"] is not None
    ]

    en_records = [r for r in succeeded if r["language"] == "en"]
    fr_records = [r for r in succeeded if r["language"] == "fr"]

    def _rate(rows: Sequence[dict[str, Any]], key: str) -> float:
        if not rows:
            return 0.0
        return round(
            sum(1 for row in rows if row[key]) / len(rows),
            4,
        )

    return {
        "configuration": config_name,
        "retrieval_mode": retrieval_mode or "none",
        "prompt_version": prompt_version,
        "num_questions": len(records),
        "succeeded": n_succ,
        "failed": len(failed),
        "answer_rate": _rate(succeeded, "answer_non_empty"),
        "abstention_rate": _rate(succeeded, "is_abstained"),
        "grounded_answer_rate": _rate(succeeded, "grounded_answer"),
        "retrieval_hit_rate": _rate(succeeded, "retrieval_hit"),
        "retrieval_recall_at_k": _safe_mean(
            [r["retrieval_recall_at_k"] for r in succeeded]
        ),
        "citation_rate": _rate(succeeded, "has_citations"),
        "citation_hit_rate": _rate(succeeded, "citation_hit"),
        "citation_precision": _safe_mean(
            [r["citation_precision"] for r in succeeded]
        ),
        "citation_recall": _safe_mean(
            [r["citation_recall"] for r in succeeded]
        ),
        "claim_grounding_rate": _safe_mean(
            [r["claim_grounding_rate"] for r in succeeded]
        ),
        "avg_citations_per_answer": _safe_mean(
            [len(r["cited_doc_ids"]) for r in succeeded]
        ),
        "avg_sources_returned": _safe_mean(
            [r["sources_count"] for r in succeeded]
        ),
        "mean_retrieval_ms": (
            round(statistics.mean(retrieval_latencies), 2)
            if retrieval_latencies
            else 0.0
        ),
        "mean_generation_ms": (
            round(statistics.mean(generation_latencies), 2)
            if generation_latencies
            else 0.0
        ),
        "mean_latency_ms": (
            round(statistics.mean(total_latencies), 2)
            if total_latencies
            else 0.0
        ),
        "median_latency_ms": (
            round(statistics.median(total_latencies), 2)
            if total_latencies
            else 0.0
        ),
        "p95_latency_ms": _percentile(total_latencies, 0.95) or 0.0,
        "mean_total_tokens": (
            round(statistics.mean(token_totals), 2)
            if token_totals
            else 0.0
        ),
        "total_tokens_sum": sum(token_totals),
        "fallback_rate": _rate(succeeded, "used_fallback"),
        "grounded_rate_en": _rate(en_records, "grounded_answer"),
        "grounded_rate_fr": _rate(fr_records, "grounded_answer"),
        "citation_hit_rate_en": _rate(en_records, "citation_hit"),
        "citation_hit_rate_fr": _rate(fr_records, "citation_hit"),
    }


def _is_transient_error(exc: Exception) -> bool:
    """Return True when a retrieval or LLM failure is transient (429/network)."""
    message = str(exc)

    return any(
        marker in message
        for marker in (
            "HTTP 429",
            "RemoteProtocolError",
            "Timeout",
        )
    )


def _run_with_rate_limit_retry(
    fn: Any,
    *,
    max_retries: int,
    retry_wait_seconds: float,
) -> Any:
    """Retry transient rate-limit and network errors with backoff."""
    attempt = 0

    while True:
        try:
            return fn()

        except Exception as exc:
            if not _is_transient_error(exc) or attempt >= max_retries:
                raise

            attempt += 1

            delay = (
                retry_wait_seconds * attempt
                if "HTTP 429" in str(exc)
                else min(2.0, retry_wait_seconds)
            )

            time.sleep(delay)


def _make_output_dir(
    out_dir: Path | None,
    questions_path: Path,
) -> Path:
    if out_dir is not None:
        if out_dir.exists() and any(out_dir.iterdir()):
            raise FileExistsError(
                f"Output directory is not empty: {out_dir}. "
                "Provide a new directory to avoid overwriting prior runs."
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    target = (
        EXPERIMENTS_DIR
        / "comparison"
        / questions_path.stem
        / timestamp
    )

    target.mkdir(parents=True, exist_ok=True)
    return target


def run_rag_comparison(
    *,
    questions_path: Path = DEFAULT_DEV_QUESTIONS,
    out_dir: Path | None = None,
    canonical_csv_path: Path | None = DEFAULT_CANONICAL_COMPARISON_CSV,
    top_k: int = DEFAULT_RETRIEVAL_TOP_K,
    min_similarity: float | None | object = _UNSET,
    prompt_version: str = RAG_PROMPT_VERSION,
    retrieval_url: str | None = None,
    settings: GenerationSettings | None = None,
    provider_config: ProviderConfig | None = None,
    retriever: BaseRetriever | None = None,
    llm_client: OpenAICompatibleLLMClient | None = None,
    include_hybrid: bool = False,
    limit: int | None = None,
    sleep_seconds: float = 0.0,
    max_retries: int = 3,
    retry_wait_seconds: float = 15.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compare no-RAG, BM25-RAG, and vector-RAG on fixed questions and settings."""
    if not 1 <= top_k <= 20:
        raise ValueError("top_k must be between 1 and 20.")

    cfg = settings or GenerationSettings(
        max_tokens=DEFAULT_RAG_MAX_TOKENS
    )

    _validate_run_args(cfg, sleep_seconds, limit)

    active_min_similarity = (
        DEFAULT_MIN_SIMILARITY
        if min_similarity is _UNSET
        else min_similarity
    )

    provider = provider_config or resolve_provider_config()
    resolved_retrieval_url = resolve_retrieval_service_url(retrieval_url)

    questions = load_evaluation_questions(
        questions_path,
        limit=limit,
    )

    if not dry_run and not provider.api_key and llm_client is None:
        raise LLMClientError(
            "No LLM API key found. Set GROQ_API_KEY, OPENROUTER_API_KEY, "
            "or LLM_API_KEY in your environment or .env file. "
            "Use --dry-run to validate offline."
        )

    target_dir = _make_output_dir(out_dir, questions_path)

    owns_retriever = retriever is None and not dry_run
    owns_llm = llm_client is None and not dry_run

    base_retriever: Any = (
        _DryRunRetriever()
        if dry_run
        else (
            retriever
            or HttpRetrieverClient(service_url=resolved_retrieval_url)
        )
    )

    recording_retriever = _RecordingRetriever(base_retriever)

    active_llm: Any = (
        _DryRunLLMClient(cfg)
        if dry_run
        else (
            llm_client
            or OpenAICompatibleLLMClient(
                provider_config=provider,
                settings=cfg,
            )
        )
    )

    pipeline = RAGPipeline(
        retriever=recording_retriever,
        llm_client=active_llm,
        prompt_version=prompt_version,
        min_similarity=active_min_similarity,
    )

    configs: list[tuple[str, str | None]] = list(COMPARISON_CONFIGS)

    if include_hybrid:
        configs.append(("hybrid_rag", "hybrid"))

    records_by_config: dict[str, list[dict[str, Any]]] = {
        name: [] for name, _ in configs
    }

    all_records: list[dict[str, Any]] = []

    try:
        for cfg_idx, (config_name, retrieval_mode) in enumerate(configs):
            for q_idx, item in enumerate(questions):
                qid = item["qid"]
                question = item["question"]
                language = item["language"]
                intent = item.get("intent")
                relevant_doc_ids = list(
                    item.get("relevant_doc_ids") or []
                )

                if retrieval_mode is None:
                    # Zero-context No-RAG configuration with identical generation settings.
                    messages = build_no_rag_messages(question)

                    try:
                        gen_res = _run_with_rate_limit_retry(
                            lambda: active_llm.generate(
                                messages,
                                settings=cfg,
                            ),
                            max_retries=max_retries,
                            retry_wait_seconds=retry_wait_seconds,
                        )

                        abstained = detect_abstention(gen_res.answer)

                        claim_attrs = attach_source_ids_to_claims(
                            gen_res.answer,
                            [],
                        )

                        metrics = _compute_record_metrics(
                            relevant_doc_ids=relevant_doc_ids,
                            retrieved_doc_ids=[],
                            cited_doc_ids=[],
                            is_abstained=abstained,
                            answer=gen_res.answer,
                            claim_attributions=claim_attrs,
                            error=None,
                        )

                        record = {
                            "qid": qid,
                            "language": language,
                            "intent": intent,
                            "configuration": config_name,
                            "retrieval_mode": "none",
                            "prompt_version": NO_RAG_PROMPT_VERSION,
                            "question": question,
                            "relevant_doc_ids": relevant_doc_ids,
                            "retrieved_doc_ids": [],
                            "cited_doc_ids": [],
                            "sources_count": 0,
                            "answer": gen_res.answer,
                            "raw_answer": gen_res.answer,
                            "abstention_reason": (
                                "llm_abstention" if abstained else None
                            ),
                            "citation_tokens": [],
                            "unmatched_citations": [],
                            "is_abstained": abstained,
                            "retrieval_latency_ms": 0.0,
                            "generation_latency_ms": gen_res.latency_ms,
                            "total_latency_ms": gen_res.latency_ms,
                            "prompt_tokens": gen_res.prompt_tokens,
                            "completion_tokens": gen_res.completion_tokens,
                            "total_tokens": gen_res.total_tokens,
                            "model_used": gen_res.model_used,
                            "used_fallback": gen_res.used_fallback,
                            "fallback_reason": gen_res.fallback_reason,
                            "finish_reason": gen_res.finish_reason,
                            "error": None,
                            **metrics,
                        }

                    except Exception as exc:
                        record = {
                            "qid": qid,
                            "language": language,
                            "intent": intent,
                            "configuration": config_name,
                            "retrieval_mode": "none",
                            "prompt_version": NO_RAG_PROMPT_VERSION,
                            "question": question,
                            "relevant_doc_ids": relevant_doc_ids,
                            "retrieved_doc_ids": [],
                            "cited_doc_ids": [],
                            "sources_count": 0,
                            "answer": "",
                            "raw_answer": "",
                            "abstention_reason": "generation_error",
                            "citation_tokens": [],
                            "unmatched_citations": [],
                            "is_abstained": True,
                            "retrieval_latency_ms": None,
                            "generation_latency_ms": None,
                            "total_latency_ms": None,
                            "prompt_tokens": None,
                            "completion_tokens": None,
                            "total_tokens": None,
                            "model_used": None,
                            "used_fallback": False,
                            "fallback_reason": None,
                            "finish_reason": None,
                            "error": f"{type(exc).__name__}: {exc}",
                            **_compute_record_metrics(
                                relevant_doc_ids=relevant_doc_ids,
                                retrieved_doc_ids=[],
                                cited_doc_ids=[],
                                is_abstained=True,
                                answer="",
                                claim_attributions=[],
                                error=str(exc),
                            ),
                        }

                else:
                    # Grounded RAG configuration (bm25 or dense) with identical settings.
                    recording_retriever.last_result = None

                    try:
                        rag_res = _run_with_rate_limit_retry(
                            lambda: pipeline.run(
                                question,
                                top_k=top_k,
                                language="auto",
                                retrieval_mode=retrieval_mode,
                                prompt_version=prompt_version,
                                generation_settings=cfg,
                            ),
                            max_retries=max_retries,
                            retry_wait_seconds=retry_wait_seconds,
                        )

                        retrieved_docs = (
                            recording_retriever.last_result.results
                            if recording_retriever.last_result is not None
                            else []
                        )

                        retrieved_ids = [
                            resolve_document_identifier(doc)
                            for doc in retrieved_docs
                        ]

                        claim_attrs = rag_res.claim_attributions

                        metrics = _compute_record_metrics(
                            relevant_doc_ids=relevant_doc_ids,
                            retrieved_doc_ids=retrieved_ids,
                            cited_doc_ids=rag_res.cited_doc_ids,
                            is_abstained=rag_res.is_abstained,
                            answer=rag_res.answer,
                            claim_attributions=claim_attrs,
                            error=None,
                        )

                        record = {
                            "qid": qid,
                            "language": language,
                            "intent": intent,
                            "configuration": config_name,
                            "retrieval_mode": retrieval_mode,
                            "prompt_version": rag_res.prompt_version,
                            "question": question,
                            "relevant_doc_ids": relevant_doc_ids,
                            "retrieved_doc_ids": retrieved_ids,
                            "cited_doc_ids": rag_res.cited_doc_ids,
                            "sources_count": len(rag_res.sources),
                            "answer": rag_res.answer,
                            "raw_answer": getattr(
                                rag_res,
                                "_raw_answer",
                                rag_res.answer,
                            ),
                            "abstention_reason": getattr(
                                rag_res,
                                "_abstention_reason",
                                None,
                            ),
                            "citation_tokens": list(
                                getattr(
                                    rag_res,
                                    "_citation_tokens",
                                    [],
                                )
                            ),
                            "unmatched_citations": list(
                                getattr(
                                    rag_res,
                                    "_unmatched_citations",
                                    [],
                                )
                            ),
                            "is_abstained": rag_res.is_abstained,
                            "retrieval_latency_ms": rag_res.retrieval_latency_ms,
                            "generation_latency_ms": rag_res.generation_latency_ms,
                            "total_latency_ms": rag_res.latency_ms,
                            "prompt_tokens": rag_res.prompt_tokens,
                            "completion_tokens": rag_res.completion_tokens,
                            "total_tokens": rag_res.total_tokens,
                            "model_used": rag_res.model_used,
                            "used_fallback": rag_res.used_fallback,
                            "fallback_reason": rag_res.fallback_reason,
                            "finish_reason": None,
                            "error": None,
                            **metrics,
                        }

                    except Exception as exc:
                        failed_retrieval = recording_retriever.last_result

                        failed_retrieved_docs = (
                            failed_retrieval.results
                            if failed_retrieval
                            else []
                        )

                        failed_retrieved_ids = [
                            resolve_document_identifier(doc)
                            for doc in failed_retrieved_docs
                        ]

                        record = {
                            "qid": qid,
                            "language": language,
                            "intent": intent,
                            "configuration": config_name,
                            "retrieval_mode": retrieval_mode,
                            "prompt_version": prompt_version,
                            "question": question,
                            "relevant_doc_ids": relevant_doc_ids,
                            "retrieved_doc_ids": failed_retrieved_ids,
                            "cited_doc_ids": [],
                            "sources_count": 0,
                            "answer": "",
                            "raw_answer": "",
                            "abstention_reason": "pipeline_error",
                            "citation_tokens": [],
                            "unmatched_citations": [],
                            "is_abstained": True,
                            "retrieval_latency_ms": (
                                failed_retrieval.latency_ms
                                if failed_retrieval is not None
                                else None
                            ),
                            "generation_latency_ms": None,
                            "total_latency_ms": None,
                            "prompt_tokens": None,
                            "completion_tokens": None,
                            "total_tokens": None,
                            "model_used": None,
                            "used_fallback": False,
                            "fallback_reason": None,
                            "finish_reason": None,
                            "error": f"{type(exc).__name__}: {exc}",
                            **_compute_record_metrics(
                                relevant_doc_ids=relevant_doc_ids,
                                retrieved_doc_ids=failed_retrieved_ids,
                                cited_doc_ids=[],
                                is_abstained=True,
                                answer="",
                                claim_attributions=[],
                                error=str(exc),
                            ),
                        }

                records_by_config[config_name].append(record)
                all_records.append(record)

                if sleep_seconds > 0 and (
                    q_idx + 1 < len(questions)
                    or cfg_idx + 1 < len(configs)
                ):
                    time.sleep(sleep_seconds)

    finally:
        if owns_retriever and hasattr(base_retriever, "close"):
            base_retriever.close()

        if owns_llm and hasattr(active_llm, "close"):
            active_llm.close()

    summary_rows = [
        _aggregate_configuration(
            config_name,
            retrieval_mode,
            (
                NO_RAG_PROMPT_VERSION
                if retrieval_mode is None
                else prompt_version
            ),
            records_by_config[config_name],
        )
        for config_name, retrieval_mode in configs
    ]

    comparison_csv_path = target_dir / "rag_comparison.csv"

    with comparison_csv_path.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=SUMMARY_CSV_FIELDS,
        )
        writer.writeheader()
        writer.writerows(summary_rows)

    questions_csv_path = target_dir / "rag_comparison_questions.csv"

    with questions_csv_path.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=QUESTION_CSV_FIELDS,
        )
        writer.writeheader()

        for row in all_records:
            writer.writerow(
                {
                    **{
                        k: row.get(k)
                        for k in QUESTION_CSV_FIELDS
                    },
                    "relevant_doc_ids": "|".join(
                        row["relevant_doc_ids"]
                    ),
                    "retrieved_doc_ids": "|".join(
                        row["retrieved_doc_ids"]
                    ),
                    "cited_doc_ids": "|".join(
                        row["cited_doc_ids"]
                    ),
                    "citation_tokens": "|".join(
                        row.get("citation_tokens") or []
                    ),
                    "unmatched_citations": "|".join(
                        row.get("unmatched_citations") or []
                    ),
                }
            )

    details_path = target_dir / "rag_comparison_details.jsonl"

    details_path.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in all_records
        )
        + "\n",
        encoding="utf-8",
    )

    settings_payload = {
        "mode": "rag_comparison",
        "configurations": [name for name, _ in configs],
        "questions_path": _relative_to_root(questions_path),
        "num_questions": len(questions),
        "top_k": top_k,
        "min_similarity_threshold": active_min_similarity,
        "rag_prompt_version": prompt_version,
        "no_rag_prompt_version": NO_RAG_PROMPT_VERSION,
        "retrieval_service_url": (
            "dry_run" if dry_run else resolved_retrieval_url
        ),
        "provider": provider.provider,
        "base_url": provider.base_url,
        "primary_model": cfg.primary_model,
        "fallback_model": cfg.fallback_model,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "max_tokens": cfg.max_tokens,
        "seed": cfg.seed,
        "timeout_seconds": cfg.timeout_seconds,
        "sleep_seconds": sleep_seconds,

        # Backward compatibility with existing settings consumers.
        "max_retries": max_retries,
        "retry_wait_seconds": retry_wait_seconds,

        # Explicit documentation of both retry layers.
        "retry_policy": {
            "comparison_wrapper": {
                "max_retries": max_retries,
                "retry_wait_seconds": retry_wait_seconds,
                "retry_on": [
                    "HTTP 429",
                    "RemoteProtocolError",
                    "Timeout",
                ],
                "backoff": "linear_for_429",
            },
            "llm_client": {
                "max_attempts": 3,
                "base_wait_seconds": 2.0,
                "max_wait_seconds": 30.0,
                "jitter_seconds": 1.0,
                "retry_on_status_codes": [429],
                "retry_after_supported": True,
                "retry_after_formats": [
                    "numeric",
                    "HTTP-date",
                ],
            },
        },

        "dry_run": dry_run,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit_short(),
        "python_version": platform.python_version(),
    }

    (target_dir / "settings.json").write_text(
        json.dumps(
            settings_payload,
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    summary_payload = {
        "questions_path": _relative_to_root(questions_path),
        "num_questions": len(questions),
        "dry_run": dry_run,
        "configurations": {
            row["configuration"]: row
            for row in summary_rows
        },
    }

    (target_dir / "summary.json").write_text(
        json.dumps(
            summary_payload,
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    exported_canonical: str | None = None

    if canonical_csv_path is not None and not dry_run:
        canonical_csv_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        canonical_csv_path.write_text(
            comparison_csv_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        exported_canonical = str(canonical_csv_path)

    return {
        "out_dir": str(target_dir),
        "rag_comparison_csv": str(comparison_csv_path),
        "canonical_csv": exported_canonical,
        "summary": summary_payload,
        "rows": summary_rows,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compare no-RAG, BM25-RAG, and vector-RAG on identical questions "
            "and generation settings."
        )
    )

    parser.add_argument(
        "--questions",
        type=Path,
        default=DEFAULT_DEV_QUESTIONS,
        help="Fixed evaluation question file (.jsonl or .csv).",
    )

    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional output directory (must be empty or not exist).",
    )

    parser.add_argument(
        "--canonical-csv",
        type=Path,
        default=DEFAULT_CANONICAL_COMPARISON_CSV,
        help="Path to write the canonical rag_comparison.csv deliverable.",
    )

    parser.add_argument(
        "--no-canonical-csv",
        action="store_true",
        help="Skip writing the canonical experiments/rag/rag_comparison.csv copy.",
    )

    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_RETRIEVAL_TOP_K,
    )

    parser.add_argument(
        "--min-similarity",
        type=str,
        default=None,
        help="Similarity threshold (e.g. 0.80, or 'none' to disable).",
    )

    parser.add_argument(
        "--prompt-version",
        choices=list_rag_prompt_versions(),
        default=RAG_PROMPT_VERSION,
    )

    parser.add_argument(
        "--retrieval-url",
        type=str,
        default=None,
    )

    parser.add_argument(
        "--primary-model",
        default=PRIMARY_MODEL,
    )

    parser.add_argument(
        "--fallback-model",
        default=FALLBACK_MODEL,
    )

    parser.add_argument(
        "--base-url",
        default=None,
    )

    parser.add_argument(
        "--temperature",
        type=float,
        default=0.0,
    )

    parser.add_argument(
        "--top-p",
        type=float,
        default=1.0,
    )

    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_RAG_MAX_TOKENS,
    )

    parser.add_argument(
        "--seed",
        type=int,
        default=42,
    )

    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
    )

    parser.add_argument(
        "--include-hybrid",
        action="store_true",
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=None,
    )

    parser.add_argument(
        "--sleep",
        type=float,
        default=0.0,
    )

    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
    )

    parser.add_argument(
        "--retry-wait",
        type=float,
        default=15.0,
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run offline with deterministic stubs.",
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
        None
        if args.out_dir is None
        else (
            args.out_dir
            if args.out_dir.is_absolute()
            else ROOT / args.out_dir
        )
    )

    canonical_csv = (
        None
        if args.no_canonical_csv
        else (
            args.canonical_csv
            if args.canonical_csv.is_absolute()
            else ROOT / args.canonical_csv
        )
    )

    min_sim = (
        resolve_min_similarity(args.min_similarity)
        if args.min_similarity is not None
        else _UNSET
    )

    settings = GenerationSettings(
        primary_model=args.primary_model,
        fallback_model=args.fallback_model,
        temperature=args.temperature,
        top_p=args.top_p,
        max_tokens=args.max_tokens,
        seed=args.seed,
        timeout_seconds=args.timeout,
    )

    provider = resolve_provider_config(
        base_url=args.base_url
    )

    result = run_rag_comparison(
        questions_path=questions_path,
        out_dir=out_dir,
        canonical_csv_path=canonical_csv,
        top_k=args.top_k,
        min_similarity=min_sim,
        prompt_version=args.prompt_version,
        retrieval_url=args.retrieval_url,
        settings=settings,
        provider_config=provider,
        include_hybrid=args.include_hybrid,
        limit=args.limit,
        sleep_seconds=args.sleep,
        max_retries=args.max_retries,
        retry_wait_seconds=args.retry_wait,
        dry_run=args.dry_run,
    )

    print(
        json.dumps(
            {
                "out_dir": result["out_dir"],
                "rag_comparison_csv": result["rag_comparison_csv"],
                "canonical_csv": result["canonical_csv"],
                "configurations": result["summary"]["configurations"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )

    any_failed = any(
        row["failed"] > 0
        for row in result["rows"]
    )

    return 0 if not any_failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
