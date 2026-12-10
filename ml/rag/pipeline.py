
"""End-to-end RAG pipeline: retrieval, context assembly, grounded generation, and response schema."""

from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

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

logger = logging.getLogger(__name__)

_BRACKET_CITATION_RE = re.compile(r"\[([^\[\]\n]+)\]")
_UNSET = object()

MAX_TOP_K = 20

ABSTENTION_MESSAGE = (
    "Je ne peux pas fournir une réponse fiable à partir "
    "des sources disponibles."
)


def detect_abstention(answer: str) -> bool:
    """Detect explicit abstention phrases in English or French.

    Avoid classifying simple conditional uncertainty as abstention.
    """
    if not isinstance(answer, str) or not answer.strip():
        return True

    normalized = (
        answer.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u02bc", "'")
        .casefold()
    )
    normalized = re.sub(r"\s+", " ", normalized).strip()

    standalone_abstentions = (
        "i don't know",
        "i do not know",
        "je ne sais pas",
    )

    if re.fullmatch(
        r"(?:"
        + "|".join(re.escape(item) for item in standalone_abstentions)
        + r")[.!?…]*",
        normalized,
    ):
        return True

    markers = [
        "i don't have access",
        "i do not have access",
        "i cannot confirm",
        "i can't confirm",
        "i cannot verify",
        "i can't verify",
        "i don't have enough information",
        "i do not have enough information",
        "i am unable to confirm",
        "i'm unable to confirm",
        "i am unable to verify",
        "i'm unable to verify",
        "don't contain information",
        "do not contain information",
        "don't contain enough information",
        "do not contain enough information",
        "cannot be confirmed",
        "je n'ai pas accès",
        "je n'ai pas acces",
        "je ne peux pas confirmer",
        "je ne peux pas vérifier",
        "je ne peux pas verifier",
        "je ne dispose pas d'informations",
        "je ne dispose pas d'information",
        "je ne dispose pas des informations nécessaires",
        "je ne dispose pas des informations necessaires",
        "je ne dispose pas des informations précises",
        "je ne dispose pas des informations precises",
        "ne contiennent pas d'information",
        "ne contiennent pas d'informations",
        "ne contiennent pas suffisamment d'informations",
        "ne contiennent pas assez d'informations",
        "je n'ai pas suffisamment d'informations",
        "je n'ai pas assez d'informations",
        "je ne suis pas en mesure de confirmer",
        "ne peut pas être confirmé",
        "ne peut pas etre confirme",
    ]

    return any(marker in normalized for marker in markers)


class AssembledContext(BaseModel):
    """Structured result of context assembly before LLM generation."""

    documents: list[RetrievedDocument] = Field(default_factory=list)
    context_text: str
    messages: list[dict[str, str]]
    total_chars: int = 0
    truncated: bool = False
    prompt_version: str = RAG_PROMPT_VERSION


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
    model_used: str
    used_fallback: bool = False
    retrieval_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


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

    Documents without a similarity value are kept because their score
    may come from a retriever that does not expose cosine similarity.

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


def _match_document_citation(
    bracket_text: str,
    doc: RetrievedDocument,
) -> bool:
    """Check whether a citation references a retrieved document."""
    token = re.sub(
        r"\s+", " ", bracket_text
    ).strip().casefold()

    if not token:
        return False

    candidates = [
        doc.citation_label,
        doc.doc_name,
    ]

    for candidate in candidates:
        if not candidate:
            continue

        normalized_candidate = re.sub(
            r"\s+", " ", candidate
        ).strip().casefold()

        if token == normalized_candidate:
            return True

    doc_id_value = (
        doc.doc_id.strip()
        if doc.doc_id and doc.doc_id.strip()
        else None
    )

    if doc_id_value is None and " · " in doc.doc_name:
        prefix = doc.doc_name.split(" · ", 1)[0].strip()

        if re.fullmatch(r"[A-Za-z]{2,8}-\d{1,4}", prefix):
            doc_id_value = prefix

    if doc_id_value:
        id_candidates = [doc_id_value]

        if doc_id_value.casefold().startswith("upload:"):
            bare_upload_name = doc_id_value.split(":", 1)[1].strip()

            if bare_upload_name:
                id_candidates.append(bare_upload_name)

        for candidate_id in id_candidates:
            escaped_id = re.escape(candidate_id.casefold())

            if re.search(
                rf"(?<![a-z0-9]){escaped_id}(?![a-z0-9])",
                token,
            ):
                return True

    return False


def extract_cited_sources(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> tuple[list[RetrievedDocument], list[str]]:
    """Match inline citations against retrieved documents."""
    if not isinstance(answer, str) or not documents:
        return [], []

    brackets = _BRACKET_CITATION_RE.findall(answer)

    if not brackets:
        return [], []

    matched_docs: list[RetrievedDocument] = []
    cited_ids: list[str] = []

    seen_doc_indices: set[int] = set()
    seen_ids: set[str] = set()

    for bracket in brackets:
        for idx, doc in enumerate(documents):
            if idx in seen_doc_indices:
                continue

            if not _match_document_citation(bracket, doc):
                continue

            seen_doc_indices.add(idx)
            matched_docs.append(doc)

            identifier = doc.doc_id or doc.citation_label or doc.doc_name

            if identifier not in seen_ids:
                seen_ids.add(identifier)
                cited_ids.append(identifier)

    return matched_docs, cited_ids


def _has_unmatched_citations(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> bool:
    """Return True when at least one bracket citation is not a retrieved source."""
    brackets = _BRACKET_CITATION_RE.findall(answer or "")

    return any(
        not any(
            _match_document_citation(bracket, doc)
            for doc in documents
        )
        for bracket in brackets
    )


class RAGPipeline:
    """Orchestrate retrieval, context assembly, generation, and source attribution."""

    def __init__(
        self,
        retriever: BaseRetriever,
        llm_client: OpenAICompatibleLLMClient,
        *,
        prompt_version: str = RAG_PROMPT_VERSION,
        max_chunks: int = DEFAULT_MAX_CONTEXT_CHUNKS,
        max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
        min_similarity: float | None = DEFAULT_MIN_SIMILARITY,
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

        self.retriever = retriever
        self.llm_client = llm_client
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
            else _validate_min_similarity(min_similarity)  # type: ignore[arg-type]
        )

        total_start = time.perf_counter()

        # Step 1: Retrieval
        if context_documents is not None:
            retrieved_docs = coerce_retrieved_documents(context_documents)
            used_retrieval_mode: str | None = "provided"
            language_used: str | None = language
            retrieval_latency_ms = 0.0

        else:
            retrieval_output = self.retriever.retrieve(
                cleaned_question,
                top_k=top_k,
                language=language,
                mode=retrieval_mode,
                filters=filters,
            )

            retrieved_docs = retrieval_output.results
            used_retrieval_mode = retrieval_output.mode
            language_used = retrieval_output.language_used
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

        answer = gen_result.answer
        detected_abstention = detect_abstention(answer)

        sources: list[RetrievedDocument] = []
        cited_doc_ids: list[str] = []
        is_abstained = not assembled.documents or detected_abstention

        # Step 4: Abstention and source attribution
        citation_tokens = _BRACKET_CITATION_RE.findall(answer or "")

        if not assembled.documents:
            abstention_reason = "no_context_documents"
            answer = ABSTENTION_MESSAGE

        elif detected_abstention:
            abstention_reason = "llm_abstention"

        else:
            cited_docs, cited_doc_ids = extract_cited_sources(
                answer,
                assembled.documents,
            )

            unmatched_citations = _has_unmatched_citations(
                answer,
                assembled.documents,
            )

            if not cited_docs:
                abstention_reason = "no_matching_citation"
                is_abstained = True
                answer = ABSTENTION_MESSAGE
                cited_doc_ids = []

            elif unmatched_citations:
                abstention_reason = "unmatched_citation"
                is_abstained = True
                answer = ABSTENTION_MESSAGE
                cited_doc_ids = []

            else:
                abstention_reason = None
                sources = cited_docs

        # Step 5: Diagnostic logging
        logger.warning(
            "RAG_DIAGNOSTIC | retrieved=%d | filtered_out=%d | "
            "context_docs=%d | detected_abstention=%s | "
            "citation_tokens=%s | matched_sources=%d | "
            "unmatched_citations=%s | abstention_reason=%s",
            len(retrieved_docs),
            filtered_out_count,
            len(assembled.documents),
            detected_abstention,
            citation_tokens,
            len(sources),
            (
                _has_unmatched_citations(answer, assembled.documents)
                if assembled.documents and not detected_abstention
                else False
            ),
            abstention_reason,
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
                "RAG_ABSTENTION | reason=%s | model=%s | fallback=%s",
                abstention_reason,
                gen_result.model_used,
                gen_result.used_fallback,
            )

        # Step 6: Response metadata
        total_latency_ms = round(
            (time.perf_counter() - total_start) * 1000.0,
            2,
        )

        return RAGPipelineResponse(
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
            model_used=gen_result.model_used,
            used_fallback=gen_result.used_fallback,
            retrieval_latency_ms=retrieval_latency_ms,
            generation_latency_ms=gen_result.latency_ms,
            latency_ms=total_latency_ms,
            prompt_tokens=gen_result.prompt_tokens,
            completion_tokens=gen_result.completion_tokens,
            total_tokens=gen_result.total_tokens,
        )
