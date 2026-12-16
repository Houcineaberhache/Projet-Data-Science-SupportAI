
"""End-to-end RAG pipeline: retrieval, context assembly, grounded generation, and response schema."""

from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

from ml.retrieval.language import detect_language

from .bm25_query_expansion import expand_bm25_query
from .citation_abstention import (
    ABSTENTION_MESSAGE,
    ClaimAttribution,
    resolve_document_identifier,
    enforce_citations_and_abstention,
    extract_cited_sources,
    find_unmatched_citations,
    get_abstention_message,
    match_document_citation,
)
from .completeness_checker import (
    CompletenessChecker,
    CompletenessStatus,
)
from .config import (
    DEFAULT_MAX_CONTEXT_CHARS,
    DEFAULT_MAX_CONTEXT_CHUNKS,
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_RETRIEVAL_TOP_K,
)
from .llm_client import GenerationSettings, OpenAICompatibleLLMClient
from .prompts import (
    RAG_PROMPT_VERSION,
    build_citation_label,
    build_rag_messages,
    format_retrieved_context,
    get_rag_prompt_template,
)
from .retriever_client import (
    BaseRetriever,
    RetrievalLanguage,
    RetrievalMode,
    RetrievedDocument,
    coerce_retrieved_documents,
)
from .semantic_verifier import SemanticStatus, SemanticVerifier

logger = logging.getLogger(__name__)

_UNSET = object()
MAX_TOP_K = 20

# Backward-compatible alias.
_match_document_citation = match_document_citation


def _has_unmatched_citations(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> bool:
    """Return True when at least one citation is not a retrieved source."""
    return bool(find_unmatched_citations(answer, documents))


class AssembledContext(BaseModel):
    """Structured result of context assembly before LLM generation."""

    documents: list[RetrievedDocument] = Field(default_factory=list)
    context_text: str
    messages: list[dict[str, str]]
    total_chars: int = 0
    truncated: bool = False
    prompt_version: str = RAG_PROMPT_VERSION


class SemanticVerificationRecord(BaseModel):
    """Persisted result of one semantic claim verification."""

    claim: str
    source_ids: list[str] = Field(default_factory=list)
    status: SemanticStatus
    explanation: str


class RAGPipelineResponse(BaseModel):
    """End-to-end RAG response compatible with the backend response schema."""

    answer: str
    is_abstained: bool = False
    sources: list[RetrievedDocument] = Field(default_factory=list)
    mode: Literal["rag"] = "rag"
    prompt_version: str = RAG_PROMPT_VERSION
    retrieval_mode: str | None = None
    language_used: str | None = None
    retrieved_count: int = 0
    filtered_out_count: int = 0
    min_similarity_threshold: float | None = None
    max_similarity: float | None = None
    context_chars: int = 0
    context_truncated: bool = False
    cited_doc_ids: list[str] = Field(default_factory=list)
    claim_attributions: list[ClaimAttribution] = Field(default_factory=list)
    semantic_verifications: list[SemanticVerificationRecord] = Field(
        default_factory=list
    )
    model_used: str
    used_fallback: bool = False
    fallback_reason: str | None = None
    retrieval_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None

    # Internal evaluation diagnostics.
    # Private attributes are excluded from model_dump() and API serialization.
    _raw_answer: str = PrivateAttr(default="")
    _abstention_reason: str | None = PrivateAttr(default=None)
    _citation_tokens: list[str] = PrivateAttr(default_factory=list)
    _unmatched_citations: list[str] = PrivateAttr(default_factory=list)


def _validate_min_similarity(value: float | None) -> float | None:
    """Validate an optional cosine similarity threshold in [-1.0, 1.0]."""
    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("min_similarity must be a float or None.")

    threshold = float(value)

    if not math.isfinite(threshold) or not -1.0 <= threshold <= 1.0:
        raise ValueError(
            "min_similarity must be a finite number between -1.0 and 1.0."
        )

    return threshold


def filter_by_similarity(
    documents: Sequence[RetrievedDocument | Mapping[str, Any] | Any] | None,
    min_similarity: float | None = DEFAULT_MIN_SIMILARITY,
) -> tuple[list[RetrievedDocument], int, float | None]:
    """Filter chunks below a cosine-similarity threshold.

    Documents without a similarity value are kept.

    Returns:
        (kept_documents, filtered_out_count, max_similarity)
    """
    threshold = _validate_min_similarity(min_similarity)
    coerced = coerce_retrieved_documents(documents or [])

    similarities = [
        doc.similarity
        for doc in coerced
        if doc.similarity is not None
    ]

    max_similarity = max(similarities) if similarities else None

    if threshold is None:
        return coerced, 0, max_similarity

    kept = [
        doc
        for doc in coerced
        if doc.similarity is None or doc.similarity >= threshold
    ]

    return kept, len(coerced) - len(kept), max_similarity


def _deduplicate_and_order(
    documents: Sequence[RetrievedDocument | Mapping[str, Any] | Any],
) -> list[RetrievedDocument]:
    """Coerce documents, order by rank, and remove duplicate chunks."""
    coerced = coerce_retrieved_documents(documents)
    indexed = list(enumerate(coerced))

    indexed.sort(
        key=lambda pair: (
            pair[1].rank if pair[1].rank is not None else float("inf"),
            pair[0],
        )
    )

    seen_keys: set[str] = set()
    ordered: list[RetrievedDocument] = []

    for _, doc in indexed:
        if doc.chunk_id and doc.chunk_id.strip():
            dedup_key = f"chunk:{doc.chunk_id.strip()}"
        else:
            normalized_name = re.sub(
                r"\s+", " ", doc.doc_name
            ).strip().casefold()

            normalized_snippet = re.sub(
                r"\s+", " ", doc.snippet
            ).strip().casefold()

            dedup_key = f"text:{normalized_name}::{normalized_snippet}"

        if dedup_key in seen_keys:
            continue

        seen_keys.add(dedup_key)
        ordered.append(doc)

    return ordered


def assemble_context(
    question: str,
    documents: Sequence[RetrievedDocument | Mapping[str, Any] | Any] | None,
    *,
    max_chunks: int = DEFAULT_MAX_CONTEXT_CHUNKS,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    prompt_version: str = RAG_PROMPT_VERSION,
) -> AssembledContext:
    """Deduplicate, budget, label, and format retrieved evidence."""
    if not isinstance(question, str):
        raise ValueError("Customer question must be a string.")

    cleaned_question = question.strip()

    if not cleaned_question:
        raise ValueError("Customer question cannot be empty.")

    if not isinstance(max_chunks, int) or isinstance(max_chunks, bool):
        raise ValueError("max_chunks must be an integer.")

    if max_chunks < 1:
        raise ValueError("max_chunks must be at least 1.")

    if not isinstance(max_context_chars, int) or isinstance(
        max_context_chars, bool
    ):
        raise ValueError("max_context_chars must be an integer.")

    if max_context_chars < 50:
        raise ValueError("max_context_chars must be at least 50.")

    if not isinstance(prompt_version, str) or not prompt_version.strip():
        raise ValueError("prompt_version must be a non-empty string.")

    template = get_rag_prompt_template(prompt_version)
    ordered_docs = _deduplicate_and_order(documents or [])

    selected: list[RetrievedDocument] = []
    total_chars = 0
    truncated = False

    for doc in ordered_docs:
        if len(selected) >= max_chunks:
            truncated = True
            break

        remaining_chars = max_context_chars - total_chars

        if remaining_chars <= 0:
            truncated = True
            break

        snippet = doc.snippet

        if len(snippet) > remaining_chars:
            if selected or remaining_chars <= 3:
                truncated = True
                break

            snippet = snippet[: remaining_chars - 3].rstrip() + "..."
            truncated = True

        rank = len(selected) + 1

        citation_label = (
            doc.citation_label.strip()
            if doc.citation_label and doc.citation_label.strip()
            else build_citation_label(
                doc.doc_name,
                doc.section,
                doc.page,
            )
        )

        enriched = doc.model_copy(
            update={
                "snippet": snippet,
                "rank": doc.rank if doc.rank is not None else rank,
                "citation_label": citation_label,
            }
        )

        selected.append(enriched)
        total_chars += len(snippet)

    context_text = format_retrieved_context(selected)

    messages = build_rag_messages(
        cleaned_question,
        selected,
        version=template.version,
    )

    return AssembledContext(
        documents=selected,
        context_text=context_text,
        messages=messages,
        total_chars=total_chars,
        truncated=truncated,
        prompt_version=template.version,
    )


class RAGPipeline:
    """Orchestrate retrieval, context assembly, generation, and validation."""

    def __init__(
        self,
        retriever: BaseRetriever,
        llm_client: OpenAICompatibleLLMClient,
        *,
        prompt_version: str = RAG_PROMPT_VERSION,
        max_chunks: int = DEFAULT_MAX_CONTEXT_CHUNKS,
        max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
        min_similarity: float | None = DEFAULT_MIN_SIMILARITY,
        semantic_verifier: SemanticVerifier | None = None,
        completeness_checker: CompletenessChecker | None = None,
    ) -> None:
        if not isinstance(prompt_version, str) or not prompt_version.strip():
            raise ValueError("prompt_version must be a non-empty string.")

        get_rag_prompt_template(prompt_version)

        if not isinstance(max_chunks, int) or isinstance(max_chunks, bool):
            raise ValueError("max_chunks must be an integer.")

        if max_chunks < 1:
            raise ValueError("max_chunks must be at least 1.")

        if not isinstance(max_context_chars, int) or isinstance(
            max_context_chars, bool
        ):
            raise ValueError("max_context_chars must be an integer.")

        if max_context_chars < 50:
            raise ValueError("max_context_chars must be at least 50.")

        if retriever is None or not callable(
            getattr(retriever, "retrieve", None)
        ):
            raise ValueError(
                "retriever must expose a callable retrieve() method."
            )

        if llm_client is None or not callable(
            getattr(llm_client, "generate", None)
        ):
            raise ValueError(
                "llm_client must expose a callable generate() method."
            )

        if semantic_verifier is not None and not callable(
            getattr(semantic_verifier, "verify", None)
        ):
            raise ValueError(
                "semantic_verifier must expose a callable verify() method."
            )

        if completeness_checker is not None and not callable(
            getattr(completeness_checker, "check", None)
        ):
            raise ValueError(
                "completeness_checker must expose a callable check() method."
            )

        self.retriever = retriever
        self.llm_client = llm_client
        self.semantic_verifier = semantic_verifier
        self.completeness_checker = completeness_checker
        self.prompt_version = prompt_version
        self.max_chunks = max_chunks
        self.max_context_chars = max_context_chars
        self.min_similarity = _validate_min_similarity(min_similarity)

    def run(
        self,
        question: str,
        *,
        top_k: int = DEFAULT_RETRIEVAL_TOP_K,
        language: RetrievalLanguage = "auto",
        retrieval_mode: RetrievalMode | None = None,
        filters: Mapping[str, str | list[str]] | None = None,
        prompt_version: str | None = None,
        context_documents: Sequence[
            RetrievedDocument | Mapping[str, Any] | Any
        ] | None = None,
        min_similarity: float | None | object = _UNSET,
        generation_settings: GenerationSettings | None = None,
    ) -> RAGPipelineResponse:
        """Execute the complete RAG pipeline for one customer question."""
        if not isinstance(question, str):
            raise ValueError("Customer question must be a string.")

        cleaned_question = question.strip()

        if not cleaned_question:
            raise ValueError("Customer question cannot be empty.")

        if not isinstance(top_k, int) or isinstance(top_k, bool):
            raise ValueError("top_k must be an integer.")

        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError(
                f"top_k must be between 1 and {MAX_TOP_K}."
            )

        if language not in ("auto", "fr", "en"):
            raise ValueError("language must be 'auto', 'fr' or 'en'.")

        if retrieval_mode is not None and retrieval_mode not in (
            "hybrid",
            "dense",
            "bm25",
        ):
            raise ValueError(
                "retrieval_mode must be 'hybrid', 'dense' or 'bm25'."
            )

        if filters is not None and not isinstance(filters, Mapping):
            raise ValueError("filters must be a mapping.")

        active_version = (
            self.prompt_version
            if prompt_version is None
            else prompt_version
        )

        if not isinstance(active_version, str) or not active_version.strip():
            raise ValueError("prompt_version must be a non-empty string.")

        get_rag_prompt_template(active_version)

        active_min_similarity = (
            self.min_similarity
            if min_similarity is _UNSET
            else _validate_min_similarity(min_similarity)
        )

        total_start = time.perf_counter()

        # Step 1: Retrieval
        if context_documents is not None:
            retrieved_docs = coerce_retrieved_documents(context_documents)
            used_retrieval_mode: str | None = "provided"
            language_used: str | None = (
                detect_language(cleaned_question)
                if language == "auto"
                else language
            )
            retrieval_latency_ms = 0.0
        else:
            retrieval_query = cleaned_question

            if retrieval_mode == "bm25":
                retrieval_query = expand_bm25_query(
                    cleaned_question,
                    language=language,
                )

            retrieval_output = self.retriever.retrieve(
                retrieval_query,
                top_k=top_k,
                language=language,
                mode=retrieval_mode,
                filters=filters,
            )

            retrieved_docs = retrieval_output.results
            used_retrieval_mode = retrieval_output.mode
            language_used = retrieval_output.language_used

            if not language_used or language_used == "auto":
                language_used = (
                    detect_language(cleaned_question)
                    if language == "auto"
                    else language
                )

            retrieval_latency_ms = round(
                float(retrieval_output.latency_ms),
                2,
            )

        # Step 2: Similarity filtering and context assembly
        relevant_docs, filtered_out_count, max_similarity = (
            filter_by_similarity(
                retrieved_docs,
                min_similarity=active_min_similarity,
            )
        )

        assembled = assemble_context(
            cleaned_question,
            relevant_docs,
            max_chunks=self.max_chunks,
            max_context_chars=self.max_context_chars,
            prompt_version=active_version,
        )

        logger.info(
            "RAG retrieval completed | retrieved=%d | filtered_out=%d | "
            "context_documents=%d | max_similarity=%s | threshold=%s | "
            "retrieval_mode=%s | prompt_version=%s",
            len(retrieved_docs),
            filtered_out_count,
            len(assembled.documents),
            max_similarity,
            active_min_similarity,
            used_retrieval_mode,
            assembled.prompt_version,
        )

        # Step 3: Generation
        gen_result = self.llm_client.generate(
            assembled.messages,
            settings=generation_settings,
        )

        logger.warning("RAG_RAW_ANSWER | %r", gen_result.answer)

        # Step 4: Citation attribution and abstention enforcement
        decision = enforce_citations_and_abstention(
            gen_result.answer,
            assembled.documents,
            retrieved_count=len(retrieved_docs),
            filtered_out_count=filtered_out_count,
            abstention_message=get_abstention_message(language_used),
            language=language_used,
        )

        # Step 4b: Semantic verification of grounded claims
        semantic_verifications: list[SemanticVerificationRecord] = []
        semantic_verification_failed = False

        if (
            self.semantic_verifier is not None
            and not decision.is_abstained
        ):
            documents_by_id = {
                resolve_document_identifier(doc): doc
                for doc in assembled.documents
            }

            for attribution in decision.claim_attributions:
                if not attribution.is_grounded:
                    continue

                claim_sources = [
                    documents_by_id[source_id].snippet
                    for source_id in attribution.source_ids
                    if source_id in documents_by_id
                    and documents_by_id[source_id].snippet.strip()
                ]

                if not claim_sources:
                    verification_status = (
                        SemanticStatus.INSUFFICIENT_EVIDENCE
                    )
                    verification_explanation = (
                        "No usable source text was available for this claim."
                    )
                else:
                    verification = self.semantic_verifier.verify(
                        claim=attribution.claim,
                        sources=claim_sources,
                    )
                    verification_status = verification.status
                    verification_explanation = verification.explanation

                semantic_verifications.append(
                    SemanticVerificationRecord(
                        claim=attribution.claim,
                        source_ids=list(attribution.source_ids),
                        status=verification_status,
                        explanation=verification_explanation,
                    )
                )

                if verification_status != SemanticStatus.SUPPORTED:
                    semantic_verification_failed = True

                    logger.warning(
                        "RAG_SEMANTIC_VERIFICATION_FAILED | "
                        "status=%s | claim=%s | explanation=%s",
                        verification_status.value,
                        attribution.claim,
                        verification_explanation,
                    )
                else:
                    logger.info(
                        "RAG_SEMANTIC_VERIFICATION_SUPPORTED | claim=%s",
                        attribution.claim,
                    )

        # Step 4c: Completeness verification
        completeness_failed = False
        completeness_explanation: str | None = None
        completeness_missing_elements: list[str] = []

        if (
            self.completeness_checker is not None
            and not decision.is_abstained
            and not semantic_verification_failed
        ):
            completeness_sources = [
                doc.snippet
                for doc in assembled.documents
                if doc.snippet.strip()
            ]

            completeness_result = self.completeness_checker.check(
                question=cleaned_question,
                answer=decision.answer,
                sources=completeness_sources,
            )

            completeness_failed = (
                completeness_result.status
                != CompletenessStatus.COMPLETE
            )
            completeness_explanation = (
                completeness_result.explanation
            )
            completeness_missing_elements = list(
                completeness_result.missing_elements
            )

            if completeness_failed:
                logger.warning(
                    "RAG_COMPLETENESS_CHECK_FAILED | "
                    "explanation=%s | missing_elements=%s",
                    completeness_explanation,
                    completeness_missing_elements,
                )
            else:
                logger.info("RAG_COMPLETENESS_CHECK_PASSED")

        # Step 4d: Final answer decision
        if semantic_verification_failed:
            answer = get_abstention_message(language_used)
            is_abstained = True
            sources = []
            cited_doc_ids = []
            claim_attributions = []
            abstention_reason = "semantic_verification_failed"

        elif decision.is_abstained:
            answer = decision.answer
            is_abstained = True
            sources = []
            cited_doc_ids = []
            claim_attributions = []
            abstention_reason = decision.abstention_reason

        elif completeness_failed:
            answer = get_abstention_message(language_used)
            is_abstained = True
            sources = []
            cited_doc_ids = []
            claim_attributions = []
            abstention_reason = "incomplete_answer"

        else:
            answer = decision.answer
            is_abstained = False
            sources = decision.sources
            cited_doc_ids = decision.cited_doc_ids
            claim_attributions = decision.claim_attributions
            abstention_reason = decision.abstention_reason

        detected_abstention = (
            abstention_reason == "llm_abstention"
        )

        # Step 5: Diagnostic logging
        logger.warning(
            "RAG_DIAGNOSTIC | retrieved=%d | filtered_out=%d | "
            "context_docs=%d | detected_abstention=%s | "
            "citation_tokens=%s | matched_sources=%d | "
            "unmatched_citations=%s | abstention_reason=%s | "
            "language_used=%s",
            len(retrieved_docs),
            filtered_out_count,
            len(assembled.documents),
            detected_abstention,
            decision.citation_tokens,
            len(sources),
            bool(decision.unmatched_citations),
            abstention_reason,
            language_used,
        )

        logger.warning(
            "RAG_DOCUMENTS | %s",
            [
                {
                    "doc_id": doc.doc_id,
                    "doc_name": doc.doc_name,
                    "citation_label": doc.citation_label,
                }
                for doc in assembled.documents
            ],
        )

        if is_abstained:
            logger.warning(
                "RAG_ABSTENTION | reason=%s | model=%s | fallback=%s | "
                "fallback_reason=%s",
                abstention_reason,
                gen_result.model_used,
                gen_result.used_fallback,
                gen_result.fallback_reason,
            )

        # Step 6: Response metadata
        total_latency_ms = round(
            (time.perf_counter() - total_start) * 1000.0,
            2,
        )

        response = RAGPipelineResponse(
            answer=answer,
            is_abstained=is_abstained,
            sources=sources,
            mode="rag",
            prompt_version=assembled.prompt_version,
            retrieval_mode=used_retrieval_mode,
            language_used=language_used,
            retrieved_count=len(retrieved_docs),
            filtered_out_count=filtered_out_count,
            min_similarity_threshold=active_min_similarity,
            max_similarity=max_similarity,
            context_chars=assembled.total_chars,
            context_truncated=assembled.truncated,
            cited_doc_ids=cited_doc_ids,
            claim_attributions=claim_attributions,
            semantic_verifications=semantic_verifications,
            model_used=gen_result.model_used,
            used_fallback=gen_result.used_fallback,
            fallback_reason=gen_result.fallback_reason,
            retrieval_latency_ms=retrieval_latency_ms,
            generation_latency_ms=gen_result.latency_ms,
            latency_ms=total_latency_ms,
            prompt_tokens=gen_result.prompt_tokens,
            completion_tokens=gen_result.completion_tokens,
            total_tokens=gen_result.total_tokens,
        )

        # Preserve raw generation and validation diagnostics for offline evaluation.
        # These values are deliberately not part of the public response schema.
        response._raw_answer = gen_result.answer
        response._abstention_reason = abstention_reason
        response._citation_tokens = list(decision.citation_tokens)
        response._unmatched_citations = list(
            decision.unmatched_citations
        )

        return response
