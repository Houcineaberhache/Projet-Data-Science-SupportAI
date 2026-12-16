
"""End-to-end RAG sample query runner and evaluation CLI.

Run from the repository root:
    python -m ml.rag.rag_runner --dry-run
    python -m ml.rag.rag_runner --retrieval-url http://127.0.0.1:8003/retrieve
    python -m ml.rag.rag_runner --query "How many days do I have to return a product?"
    python -m ml.rag.rag_runner --enable-semantic-verification
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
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
from .prompts import RAG_PROMPT_VERSION, list_rag_prompt_versions
from .retriever_client import (
    BaseRetriever,
    HttpRetrieverClient,
    RetrievalLanguage,
    RetrievalMode,
    RetrievalResult,
    RetrievedDocument,
    RetrieverClientError,
)
from .semantic_verifier import SemanticVerifier


DEFAULT_SAMPLE_QUERIES: tuple[dict[str, str], ...] = (
    {
        "qid": "SQ01",
        "language": "en",
        "question": "How many calendar days do I have to return a product?",
    },
    {
        "qid": "SQ02",
        "language": "fr",
        "question": "Le retour est-il gratuit en boutique ou en cas de changement d'avis ?",
    },
    {
        "qid": "SQ03",
        "language": "en",
        "question": "Can I return in-ear earbuds if I opened the seal?",
    },
    {
        "qid": "SQ04",
        "language": "fr",
        "question": "Quels moyens de paiement acceptez-vous sur NovaShop ?",
    },
    {
        "qid": "SQ05",
        "language": "en",
        "question": "Where is my specific order ORD-8472 right now?",
    },
)


_DRY_RUN_DOCS_BY_LANG: dict[str, list[dict[str, Any]]] = {
    "en": [
        {
            "doc_name": "FAQ-04 · Frequently Asked Questions — Returns and refunds",
            "doc_id": "FAQ-04",
            "section": "How long do I have to return a product?",
            "rank": 1,
            "score": 0.9495,
            "raw_score": 0.06226,
            "similarity": 0.875742,
            "snippet": (
                "You have 14 calendar days from receipt of the parcel. "
                "The delivery day counts as day 0."
            ),
        }
    ],
    "fr": [
        {
            "doc_name": "FAQ-04 · Foire aux questions — Retours et remboursements",
            "doc_id": "FAQ-04",
            "section": "Le retour est-il gratuit ?",
            "rank": 1,
            "score": 0.9412,
            "raw_score": 0.06172,
            "similarity": 0.873693,
            "snippet": (
                "Le retour en boutique est toujours gratuit. Pour un simple changement d'avis, "
                "39 MAD de frais de transport sont déduits du remboursement."
            ),
        }
    ],
}


class _DryRunRetriever:
    """Offline retriever stub used solely when --dry-run is active."""

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        mode: RetrievalMode | None = None,
        filters: Any = None,
    ) -> RetrievalResult:
        if "ord-" in query.casefold():
            return RetrievalResult(
                query=query,
                mode=mode or "hybrid",
                language_used="en",
                results=[],
            )

        lang = (
            language
            if language in ("en", "fr")
            else (
                "fr"
                if "retour" in query.casefold()
                or "paiement" in query.casefold()
                else "en"
            )
        )

        docs = [
            RetrievedDocument(**doc)
            for doc in _DRY_RUN_DOCS_BY_LANG[lang][:top_k]
        ]

        return RetrievalResult(
            query=query,
            mode=mode or "hybrid",
            language_used=lang,
            latency_ms=1.0,
            results=docs,
        )


class _DryRunLLMClient:
    """Offline LLM stub used solely when --dry-run is active."""

    def __init__(self, settings: GenerationSettings) -> None:
        self.settings = settings

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings | None = None,
    ) -> GenerationResult:
        cfg = settings or self.settings
        user_msg = messages[-1]["content"]

        if "NO_RETRIEVED_EVIDENCE" in user_msg:
            answer = (
                "I do not have enough information in the provided NovaShop documents "
                "to confirm this. Please contact NovaShop customer support."
            )
        elif "[Source 1]" in user_msg and "doc_id: FAQ-04" in user_msg:
            if "retour" in user_msg.casefold():
                answer = (
                    "Le retour en boutique est toujours gratuit et un changement "
                    "d'avis entraîne 39 MAD de frais de transport [FAQ-04]."
                )
            else:
                answer = (
                    "You have 14 calendar days from receipt of the parcel [FAQ-04]."
                )
        else:
            answer = "[DRY RUN] Grounded answer placeholder."

        return GenerationResult(
            answer=answer,
            model_used=cfg.primary_model,
            primary_model=cfg.primary_model,
            fallback_model=cfg.fallback_model,
            used_fallback=False,
            latency_ms=0.0,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
        )


def _get_git_commit() -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip() or None
    except Exception:
        return None


def _make_output_dir(
    out_dir: Path | None,
    prompt_version: str,
    timestamp: str,
) -> Path:
    if out_dir is None:
        target = EXPERIMENTS_DIR / "end_to_end" / prompt_version / timestamp
        target.mkdir(parents=True, exist_ok=False)
        return target

    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(
            f"Output directory {out_dir} already exists and is not empty."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def run_sample_queries(
    *,
    queries: list[dict[str, str]] | None = None,
    out_dir: Path | None = None,
    top_k: int = DEFAULT_RETRIEVAL_TOP_K,
    retrieval_mode: RetrievalMode | None = None,
    prompt_version: str = RAG_PROMPT_VERSION,
    min_similarity: float | None | object = _UNSET,
    retrieval_url: str | None = None,
    settings: GenerationSettings | None = None,
    provider_config: ProviderConfig | None = None,
    retriever: BaseRetriever | None = None,
    llm_client: OpenAICompatibleLLMClient | None = None,
    sleep_seconds: float = 0.0,
    dry_run: bool = False,
    enable_semantic_verification: bool = False,
) -> dict[str, Any]:
    """Run sample queries end-to-end through retrieval, context assembly, and generation."""

    if top_k < 1 or top_k > 20:
        raise ValueError("top_k must be between 1 and 20.")

    if sleep_seconds < 0:
        raise ValueError("sleep_seconds cannot be negative.")

    active_min_similarity = (
        DEFAULT_MIN_SIMILARITY
        if min_similarity is _UNSET
        else min_similarity
    )

    active_queries = queries or [
        dict(query) for query in DEFAULT_SAMPLE_QUERIES
    ]

    cfg = settings or GenerationSettings(
        max_tokens=DEFAULT_RAG_MAX_TOKENS
    )

    provider = provider_config or resolve_provider_config()
    resolved_retrieval_url = resolve_retrieval_service_url(retrieval_url)

    now = datetime.now(timezone.utc)
    ts_dir = now.strftime("%Y%m%dT%H%M%SZ")
    target_dir = _make_output_dir(out_dir, prompt_version, ts_dir)

    owns_retriever = retriever is None and not dry_run
    owns_llm = llm_client is None and not dry_run

    owns_semantic_llm = False

    active_retriever: Any = None
    active_llm: Any = None
    semantic_llm: OpenAICompatibleLLMClient | None = None

    records: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    abstained_count = 0

    try:
        # ---------------------------------------------------------
        # 1. Initialize retrieval and generation clients
        # ---------------------------------------------------------

        active_retriever = (
            _DryRunRetriever()
            if dry_run
            else (
                retriever
                or HttpRetrieverClient(
                    service_url=resolved_retrieval_url
                )
            )
        )

        active_llm = (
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

        # ---------------------------------------------------------
        # 2. Initialize optional semantic verification
        # ---------------------------------------------------------

        semantic_verifier = None

        if enable_semantic_verification and not dry_run:
            verification_settings = GenerationSettings(
                primary_model=cfg.primary_model,
                fallback_model=cfg.fallback_model,
                temperature=0.0,
                top_p=1.0,
                max_tokens=300,
                timeout_seconds=cfg.timeout_seconds,
            )

            semantic_llm = OpenAICompatibleLLMClient(
                provider_config=provider,
                settings=verification_settings,
            )
            owns_semantic_llm = True

            semantic_verifier = SemanticVerifier(
                semantic_llm,
                generation_settings=verification_settings,
            )

        # ---------------------------------------------------------
        # 3. Build RAG pipeline
        # ---------------------------------------------------------

        pipeline = RAGPipeline(
            retriever=active_retriever,
            llm_client=active_llm,
            prompt_version=prompt_version,
            min_similarity=active_min_similarity,
            semantic_verifier=semantic_verifier,
        )

        # ---------------------------------------------------------
        # 4. Execute sample queries
        # ---------------------------------------------------------

        for idx, item in enumerate(active_queries):
            qid = item.get("qid", f"Q{idx + 1:02d}")
            question = item["question"]

            language: RetrievalLanguage = item.get(
                "language",
                "auto",
            )  # type: ignore[assignment]

            try:
                res = pipeline.run(
                    question,
                    top_k=top_k,
                    language=language,
                    retrieval_mode=retrieval_mode,
                    prompt_version=prompt_version,
                    generation_settings=cfg,
                )

                succeeded += 1

                if res.is_abstained:
                    abstained_count += 1

                records.append(
                    {
                        "qid": qid,
                        "language": language,
                        "question": question,
                        "error": None,
                        **res.model_dump(),
                    }
                )

            except (
                RetrieverClientError,
                LLMClientError,
                ValueError,
            ) as exc:
                failed += 1

                records.append(
                    {
                        "qid": qid,
                        "language": language,
                        "question": question,
                        "answer": None,
                        "is_abstained": None,
                        "sources": [],
                        "error": str(exc),
                    }
                )

            if sleep_seconds > 0 and idx + 1 < len(active_queries):
                time.sleep(sleep_seconds)

    finally:
        # Close each owned client even if another client's close() fails.
        try:
            if (
                owns_retriever
                and active_retriever is not None
                and hasattr(active_retriever, "close")
            ):
                active_retriever.close()
        finally:
            try:
                if (
                    owns_llm
                    and active_llm is not None
                    and hasattr(active_llm, "close")
                ):
                    active_llm.close()
            finally:
                if (
                    owns_semantic_llm
                    and semantic_llm is not None
                ):
                    semantic_llm.close()

    # -------------------------------------------------------------
    # 5. Save experiment metadata and results
    # -------------------------------------------------------------

    settings_payload = {
        "mode": "end_to_end_rag",
        "prompt_version": prompt_version,
        "retrieval_service_url": (
            "dry_run" if dry_run else resolved_retrieval_url
        ),
        "retrieval_mode": retrieval_mode or "default",
        "top_k": top_k,
        "min_similarity_threshold": active_min_similarity,
        "provider": provider.provider,
        "base_url": provider.base_url,
        "primary_model": cfg.primary_model,
        "fallback_model": cfg.fallback_model,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "max_tokens": cfg.max_tokens,
        "seed": cfg.seed,
        "num_queries": len(active_queries),
        "dry_run": dry_run,
        "semantic_verification_requested": enable_semantic_verification,
        "semantic_verification_enabled": (
            enable_semantic_verification and not dry_run
        ),
        "timestamp_utc": now.isoformat(),
        "git_commit": _get_git_commit(),
        "python_version": platform.python_version(),
    }

    summary = {
        "total_queries": len(active_queries),
        "succeeded": succeeded,
        "failed": failed,
        "abstained": abstained_count,
        "answered_with_sources": sum(
            1
            for record in records
            if (
                not record.get("error")
                and not record.get("is_abstained")
                and record.get("sources")
            )
        ),
        "dry_run": dry_run,
    }

    (target_dir / "settings.json").write_text(
        json.dumps(
            settings_payload,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    (target_dir / "results.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in records
        )
        + "\n",
        encoding="utf-8",
    )

    (target_dir / "summary.json").write_text(
        json.dumps(
            summary,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    return {
        "out_dir": str(target_dir),
        "summary": summary,
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run end-to-end RAG sample queries "
            "(retrieval -> context assembly -> LLM generation)."
        )
    )

    parser.add_argument(
        "--query",
        type=str,
        default=None,
        help="Run a single custom query instead of defaults.",
    )

    parser.add_argument(
        "--enable-semantic-verification",
        action="store_true",
        help="Enable LLM-based semantic verification of grounded claims.",
    )

    parser.add_argument(
        "--retrieval-url",
        type=str,
        default=None,
        help="Override RETRIEVAL_SERVICE_URL.",
    )

    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_RETRIEVAL_TOP_K,
        help="Number of chunks to retrieve (1-20).",
    )

    parser.add_argument(
        "--min-similarity",
        type=str,
        default=None,
        help="Override cosine similarity threshold (e.g. 0.82, or 'none' to disable).",
    )

    parser.add_argument(
        "--mode",
        choices=("hybrid", "dense", "bm25"),
        default=None,
        help="Retrieval mode.",
    )

    parser.add_argument(
        "--prompt-version",
        choices=list_rag_prompt_versions(),
        default=RAG_PROMPT_VERSION,
    )

    parser.add_argument("--primary-model", default=PRIMARY_MODEL)
    parser.add_argument("--fallback-model", default=FALLBACK_MODEL)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--sleep", type=float, default=0.0)

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run offline without retrieval server or LLM API key.",
    )

    args = parser.parse_args(argv)

    queries = (
        [
            {
                "qid": "CUSTOM01",
                "language": "auto",
                "question": args.query,
            }
        ]
        if args.query
        else None
    )

    settings = GenerationSettings(
        primary_model=args.primary_model,
        fallback_model=args.fallback_model,
        max_tokens=DEFAULT_RAG_MAX_TOKENS,
    )

    min_sim = (
        resolve_min_similarity(args.min_similarity)
        if args.min_similarity is not None
        else _UNSET
    )

    output = run_sample_queries(
        queries=queries,
        out_dir=args.out_dir,
        top_k=args.top_k,
        retrieval_mode=args.mode,
        prompt_version=args.prompt_version,
        min_similarity=min_sim,
        retrieval_url=args.retrieval_url,
        settings=settings,
        sleep_seconds=args.sleep,
        dry_run=args.dry_run,
        enable_semantic_verification=args.enable_semantic_verification,
    )

    print(
        json.dumps(
            {
                "out_dir": output["out_dir"],
                "summary": output["summary"],
            },
            indent=2,
        )
    )

    return 0 if output["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
