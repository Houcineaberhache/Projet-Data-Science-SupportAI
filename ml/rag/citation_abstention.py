
"""Document citation matching, claim-level source attribution, and answer abstention."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from .retriever_client import RetrievedDocument


_BRACKET_CITATION_RE = re.compile(
    r"[\[【]([^\[\]【】\n]+)[\]】]"
)
_STANDALONE_CITATION_LINE_RE = re.compile(
    r"(?:\s*[\[【][^\[\]【】\n]+[\]】])+\s*[.,;:!?]*\s*"
)

_TRAILING_CITATIONS_RE = re.compile(
    r"(?:\s*[\[【][^\[\]【】\n]+[\]】])+\s*[.!?;,]*\s*$"
)
_DOC_CODE_RE = re.compile(r"[A-Za-z]{2,8}-\d{1,4}")

_UNICODE_DASH_TRANSLATION = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\ufe58": "-",
        "\ufe63": "-",
        "\uff0d": "-",
    }
)

_UNICODE_APOSTROPHE_TRANSLATION = str.maketrans(
    {
        "\u2019": "'",
        "\u2018": "'",
        "\u02bc": "'",
    }
)

ABSTENTION_MESSAGE = (
    "Je ne peux pas fournir une réponse fiable à partir "
    "des sources disponibles."
)

ABSTENTION_MESSAGES: dict[str, str] = {
    "fr": ABSTENTION_MESSAGE,
    "en": (
        "I cannot provide a reliable answer based on the available sources."
    ),
}

AbstentionReason = Literal[
    "no_context_documents",
    "insufficient_similarity",
    "empty_answer",
    "llm_abstention",
    "no_matching_citation",
    "unmatched_citation",
    "ungrounded_claim",
    "semantic_verification_failed",
]


_STANDALONE_ABSTENTIONS = (
    "i don't know",
    "i do not know",
    "je ne sais pas",
)

_ABSTENTION_MARKERS = (
    "i don't have access",
    "i do not have access",
    "i cannot confirm",
    "i can't confirm",
    "i cannot verify",
    "i can't verify",
    "i cannot answer",
    "i can't answer",
    "i cannot provide a reliable answer",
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
    "not mentioned in the provided",
    "do not contain any information",
    "don't contain any information",
    "do not provide any information",
    "don't provide any information",
    "the available documents do not contain",
    "the available sources do not provide",
    "the provided documents do not contain",
    "cannot be confirmed",
    "je n'ai pas accès",
    "je n'ai pas acces",
    "je ne peux pas confirmer",
    "je ne peux pas vérifier",
    "je ne peux pas verifier",
    "je ne peux pas répondre",
    "je ne peux pas repondre",
    "je ne peux pas fournir une réponse fiable",
    "je ne peux pas fournir une reponse fiable",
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
    "ne permettent pas de répondre",
    "ne permettent pas de repondre",
    "je n'ai pas suffisamment d'informations",
    "je n'ai pas assez d'informations",
    "je ne suis pas en mesure de confirmer",
    "je ne suis pas en mesure de répondre",
    "je ne suis pas en mesure de repondre",
    "ne peut pas être confirmé",
    "ne peut pas etre confirme",
)

# Common abbreviations for which a period should not end a sentence.
_ABBREVIATIONS = (
    "m.",
    "mme.",
    "mlle.",
    "dr.",
    "pr.",
    "prof.",
    "etc.",
    "p.",
    "pp.",
    "n°.",
    "no.",
    "mr.",
    "mrs.",
    "ms.",
    "vs.",
    "e.g.",
    "i.e.",
)

# Split after sentence-ending punctuation when followed by whitespace.
# Decimal separators are protected separately in split_answer_claims().
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")

_LIST_PREFIX_RE = re.compile(r"^(?:[-*•]+|\d+[.)])\s+")

_DECIMAL_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")


class ClaimAttribution(BaseModel):
    """Source IDs and grounding status attached to a single answer claim."""

    claim: str
    source_ids: list[str] = Field(default_factory=list)
    citation_tokens: list[str] = Field(default_factory=list)
    unmatched_citations: list[str] = Field(default_factory=list)
    is_grounded: bool = False


class CitationExtractionResult(BaseModel):
    """Structured citation resolution across an answer and its claims."""

    cited_sources: list[RetrievedDocument] = Field(default_factory=list)
    cited_doc_ids: list[str] = Field(default_factory=list)
    citation_tokens: list[str] = Field(default_factory=list)
    matched_tokens: list[str] = Field(default_factory=list)
    unmatched_citations: list[str] = Field(default_factory=list)
    claim_attributions: list[ClaimAttribution] = Field(default_factory=list)


class AbstentionDecision(BaseModel):
    """Result of evidence sufficiency or answer abstention checks."""

    is_abstained: bool = False
    reason: AbstentionReason | None = None
    message: str | None = None
    evidence_sufficient: bool = True


class GroundedOutputDecision(BaseModel):
    """Final citation-verified and abstention-checked response decision."""

    answer: str
    is_abstained: bool = False
    abstention_reason: AbstentionReason | None = None
    sources: list[RetrievedDocument] = Field(default_factory=list)
    cited_doc_ids: list[str] = Field(default_factory=list)
    claim_attributions: list[ClaimAttribution] = Field(default_factory=list)
    citation_tokens: list[str] = Field(default_factory=list)
    unmatched_citations: list[str] = Field(default_factory=list)


def normalize_citation_text(value: str) -> str:
    """Normalize Unicode forms, dashes, apostrophes, and whitespace."""
    if not isinstance(value, str):
        return ""

    normalized = unicodedata.normalize("NFKC", value)
    normalized = normalized.translate(_UNICODE_DASH_TRANSLATION)
    normalized = normalized.translate(_UNICODE_APOSTROPHE_TRANSLATION)
    normalized = re.sub(r"\s+", " ", normalized).strip()

    return normalized.casefold()


def _is_non_factual_transition(claim: str) -> bool:
    """Identify a small, explicit set of non-factual closing phrases."""
    normalized = normalize_citation_text(claim)
    normalized = re.sub(r"[.!?]+$", "", normalized).strip()

    non_factual_transitions = {
        "these steps will guide you through the return process",
        "these steps will help you complete the return process",
        "i hope this helps",
        "j'espere que cela vous aide",
        "j'espere que cela vous sera utile",
    }

    return normalized in non_factual_transitions

def get_abstention_message(language: str | None = None) -> str:
    """Return the canonical abstention message for a language."""
    if isinstance(language, str):
        normalized_language = language.strip().lower().split("-", 1)[0]

        if normalized_language == "en":
            return ABSTENTION_MESSAGES["en"]

    return ABSTENTION_MESSAGE


def detect_abstention(answer: str) -> bool:
    """Detect explicit abstention phrases in English or French."""
    if not isinstance(answer, str) or not answer.strip():
        return True

    normalized = normalize_citation_text(answer)

    standalone_pattern = (
        r"(?:"
        + "|".join(
            re.escape(item)
            for item in _STANDALONE_ABSTENTIONS
        )
        + r")[.!?…]*"
    )

    if re.fullmatch(standalone_pattern, normalized):
        return True

    return any(
        marker in normalized
        for marker in _ABSTENTION_MARKERS
    )


def extract_bracket_citations(answer: str) -> list[str]:
    """Extract non-empty inline citation tokens from an answer."""
    if not isinstance(answer, str) or not answer:
        return []

    normalized_answer = unicodedata.normalize("NFKC", answer).translate(
        _UNICODE_DASH_TRANSLATION
    )

    return [
        match.strip()
        for match in _BRACKET_CITATION_RE.findall(normalized_answer)
        if match.strip()
    ]


def _strip_citation_prefix(token: str) -> str:
    """Remove optional citation wrapper prefixes."""
    cleaned = token.strip()

    prefixes = (
        "citation_label:",
        "doc_id:",
        "source:",
    )

    for prefix in prefixes:
        if cleaned.casefold().startswith(prefix):
            return cleaned[len(prefix):].strip()

    return cleaned


def resolve_document_identifier(doc: RetrievedDocument) -> str:
    """Return the canonical source identifier for a retrieved document."""
    if doc.doc_id and doc.doc_id.strip():
        return doc.doc_id.strip()

    if doc.citation_label and doc.citation_label.strip():
        return doc.citation_label.strip()

    return doc.doc_name.strip()


def _get_document_id(doc: RetrievedDocument) -> str | None:
    """Resolve a document ID, including IDs embedded in document names."""
    if doc.doc_id and doc.doc_id.strip():
        return doc.doc_id.strip()

    if doc.doc_name and " · " in doc.doc_name:
        prefix = unicodedata.normalize(
            "NFKC", doc.doc_name.split(" · ", 1)[0].strip()
        ).translate(_UNICODE_DASH_TRANSLATION)

        if _DOC_CODE_RE.fullmatch(prefix):
            return prefix

    return None


def match_document_citation(
    bracket_text: str,
    doc: RetrievedDocument,
) -> bool:
    """Check whether a citation token references a retrieved document."""
    token = normalize_citation_text(
        _strip_citation_prefix(bracket_text)
    )

    if not token:
        return False

    # Exact matches against the full document label or name.
    for candidate in (doc.citation_label, doc.doc_name):
        if candidate and token == normalize_citation_text(candidate):
            return True

    doc_id_value = _get_document_id(doc)

    if not doc_id_value:
        return False

    id_candidates = [doc_id_value]

    if doc_id_value.casefold().startswith("upload:"):
        bare_upload_name = doc_id_value.split(":", 1)[1].strip()

        if bare_upload_name:
            id_candidates.append(bare_upload_name)

    for candidate_id in id_candidates:
        normalized_id = normalize_citation_text(candidate_id)
        escaped_id = re.escape(normalized_id)

        if re.search(
            rf"(?<![a-z0-9]){escaped_id}(?![a-z0-9])",
            token,
        ):
            return True

    return False


def _split_citation_candidates(
    bracket_text: str,
    documents: Sequence[RetrievedDocument],
) -> list[str]:
    """Split multi-source brackets while preserving full document labels."""
    stripped = _strip_citation_prefix(bracket_text)

    if not stripped:
        return []

    # Preserve the entire citation if it matches a complete document label.
    for doc in documents:
        for candidate in (doc.citation_label, doc.doc_name):
            if (
                candidate
                and normalize_citation_text(candidate)
                == normalize_citation_text(stripped)
            ):
                return [stripped]

    if "," in stripped or ";" in stripped:
        parts = re.split(r"[,;]+", stripped)

        return [
            _strip_citation_prefix(part)
            for part in parts
            if _strip_citation_prefix(part)
        ]

    return [stripped]


def _all_citation_candidates(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> list[str]:
    """Extract and expand citation candidates in appearance order."""
    candidates: list[str] = []

    for raw_bracket in extract_bracket_citations(answer):
        candidates.extend(
            _split_citation_candidates(raw_bracket, documents)
        )

    return candidates


def _is_abbreviation_boundary(text: str, punctuation_index: int) -> bool:
    """Return True when punctuation belongs to a known abbreviation."""
    prefix = text[: punctuation_index + 1].casefold()

    return any(
        prefix.endswith(abbreviation)
        for abbreviation in _ABBREVIATIONS
    )


def _split_line_into_sentences(line: str) -> list[str]:
    """Split one line into sentences without splitting decimal numbers."""
    if not line:
        return []

    # Protect decimal points temporarily.
    protected = _DECIMAL_DOT_RE.sub("\u0000", line)

    boundaries = list(_SENTENCE_BOUNDARY_RE.finditer(protected))

    if not boundaries:
        return [protected.replace("\u0000", ".").strip()]

    sentences: list[str] = []
    start = 0

    for boundary in boundaries:
        punctuation_index = boundary.start() - 1

        # Do not split after common abbreviations such as "Dr." or "p.".
        if _is_abbreviation_boundary(protected, punctuation_index):
            continue

        sentence = protected[start:boundary.start()].strip()

        if sentence:
            sentences.append(sentence)

        start = boundary.end()

    remaining = protected[start:].strip()

    if remaining:
        sentences.append(remaining)

    return [
        sentence.replace("\u0000", ".").strip()
        for sentence in sentences
        if sentence.strip()
    ]

def _is_structural_heading(text: str) -> bool:
    """Return True for introductory lines or Markdown headings without claims."""
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.endswith(":"):
        return True
    if re.match(r"^#{1,6}\s+\S", stripped):
        return True
    if re.fullmatch(r"\*\*[^*\n]{1,80}\*\*", stripped):
        return True
    return False


def _split_answer_claim_groups(answer: str) -> list[list[str]]:
    """Split an answer into claim groups, preserving paragraph boundaries."""
    if not isinstance(answer, str) or not answer.strip():
        return []

    groups: list[list[str]] = []
    current_group: list[str] = []

    def flush_group() -> None:
        if current_group:
            groups.append(current_group.copy())
            current_group.clear()

    for raw_line in answer.splitlines():
        line = raw_line.strip()

        if not line:
            flush_group()
            continue

        cleaned_line = _LIST_PREFIX_RE.sub("", line).strip()

        if not cleaned_line:
            continue

        line_claims = _split_line_into_sentences(cleaned_line)

        for claim in line_claims:
            is_standalone_citation = bool(
                _STANDALONE_CITATION_LINE_RE.fullmatch(claim.strip())
            )

            if is_standalone_citation and current_group:
                current_group[-1] = (
                    f"{current_group[-1]} {claim.strip()}"
                )
            else:
                current_group.append(claim)

    flush_group()

    # Attach a paragraph-ending introduction or structural heading to the first claim
    # of the following paragraph. This preserves citation validation
    # without treating structural headings as independent claims.
    merged_groups: list[list[str]] = []

    for group in groups:
        if (
            merged_groups
            and merged_groups[-1]
            and _is_structural_heading(merged_groups[-1][-1])
            and group
        ):
            merged_groups[-1][-1] = (
                f"{merged_groups[-1][-1]} {group[0]}"
            )

            if len(group) > 1:
                merged_groups.append(group[1:])
        else:
            merged_groups.append(group)

    return merged_groups


def split_answer_claims(answer: str) -> list[str]:
    """Split an answer into claims while preserving standalone citations."""
    return [
        claim
        for group in _split_answer_claim_groups(answer)
        for claim in group
    ]

def attach_source_ids_to_claims(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> list[ClaimAttribution]:
    """Attach source IDs to claims, supporting paragraph-ending citations."""
    attributions: list[ClaimAttribution] = []

    for group in _split_answer_claim_groups(answer):
        claims = group.copy()

        # A citation at the end of a paragraph can support preceding
        # uncited claims in that paragraph, but never claims after it.
        trailing_citations = (
            extract_bracket_citations(claims[-1])
            if claims
            and _TRAILING_CITATIONS_RE.search(claims[-1])
            else []
        )

        if trailing_citations:
            citation_suffix = " ".join(
                f"[{token}]" for token in trailing_citations
            )

            for index in range(len(claims) - 1):
                if not extract_bracket_citations(claims[index]):
                    claims[index] = (
                        f"{claims[index]} {citation_suffix}"
                    )

        for claim in claims:
            tokens = _all_citation_candidates(claim, documents)

            source_ids: list[str] = []
            unmatched: list[str] = []
            seen_ids: set[str] = set()

            for token in tokens:
                matched_any = False

                for doc in documents:
                    if not match_document_citation(token, doc):
                        continue

                    matched_any = True
                    identifier = resolve_document_identifier(doc)

                    if identifier not in seen_ids:
                        seen_ids.add(identifier)
                        source_ids.append(identifier)

                if not matched_any:
                    unmatched.append(token)

            attributions.append(
                ClaimAttribution(
                    claim=claim,
                    source_ids=source_ids,
                    citation_tokens=tokens,
                    unmatched_citations=unmatched,
                    is_grounded=bool(source_ids) and not unmatched,
                )
            )

    return attributions

def extract_cited_sources(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> tuple[list[RetrievedDocument], list[str]]:
    """Match inline citations against retrieved documents in appearance order."""
    if not isinstance(answer, str) or not answer or not documents:
        return [], []

    tokens = _all_citation_candidates(answer, documents)

    if not tokens:
        return [], []

    matched_docs: list[RetrievedDocument] = []
    cited_ids: list[str] = []

    seen_doc_indices: set[int] = set()
    seen_ids: set[str] = set()

    for token in tokens:
        for index, doc in enumerate(documents):
            if index in seen_doc_indices:
                continue

            if not match_document_citation(token, doc):
                continue

            seen_doc_indices.add(index)
            matched_docs.append(doc)

            identifier = resolve_document_identifier(doc)

            if identifier not in seen_ids:
                seen_ids.add(identifier)
                cited_ids.append(identifier)

    return matched_docs, cited_ids


def find_unmatched_citations(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> list[str]:
    """Return citation tokens that do not match any retrieved document."""
    tokens = _all_citation_candidates(answer or "", documents)

    return [
        token
        for token in tokens
        if not any(
            match_document_citation(token, doc)
            for doc in documents
        )
    ]


def analyze_citations_and_claims(
    answer: str,
    documents: Sequence[RetrievedDocument],
) -> CitationExtractionResult:
    """Resolve citations, source IDs, unmatched tokens, and claims."""
    tokens = _all_citation_candidates(answer or "", documents)

    cited_docs, cited_ids = extract_cited_sources(
        answer,
        documents,
    )

    unmatched = find_unmatched_citations(
        answer,
        documents,
    )

    unmatched_set = set(unmatched)

    matched_tokens = [
        token
        for token in tokens
        if token not in unmatched_set
    ]

    claim_attributions = attach_source_ids_to_claims(
        answer,
        documents,
    )

    return CitationExtractionResult(
        cited_sources=cited_docs,
        cited_doc_ids=cited_ids,
        citation_tokens=tokens,
        matched_tokens=matched_tokens,
        unmatched_citations=unmatched,
        claim_attributions=claim_attributions,
    )


def assess_evidence_sufficiency(
    retrieved_count: int,
    assembled_documents: Sequence[RetrievedDocument],
    *,
    filtered_out_count: int = 0,
    language: str | None = None,
) -> AbstentionDecision:
    """Determine whether retrieved evidence is available after filtering."""
    message = get_abstention_message(language)

    if retrieved_count <= 0:
        return AbstentionDecision(
            is_abstained=True,
            reason="no_context_documents",
            message=message,
            evidence_sufficient=False,
        )

    if not assembled_documents:
        reason: AbstentionReason = (
            "insufficient_similarity"
            if filtered_out_count > 0
            else "no_context_documents"
        )

        return AbstentionDecision(
            is_abstained=True,
            reason=reason,
            message=message,
            evidence_sufficient=False,
        )

    return AbstentionDecision(
        is_abstained=False,
        reason=None,
        message=None,
        evidence_sufficient=True,
    )


def enforce_citations_and_abstention(
    answer: str,
    assembled_documents: Sequence[RetrievedDocument],
    *,
    retrieved_count: int,
    filtered_out_count: int = 0,
    abstention_message: str | None = None,
    language: str | None = None,
) -> GroundedOutputDecision:
    """Validate evidence availability, abstention, and claim citations."""
    effective_abstention_message = (
        abstention_message
        if abstention_message is not None
        else get_abstention_message(language)
    )

    sufficiency = assess_evidence_sufficiency(
        retrieved_count,
        assembled_documents,
        filtered_out_count=filtered_out_count,
        language=language,
    )

    if sufficiency.is_abstained:
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason=sufficiency.reason,
            sources=[],
            cited_doc_ids=[],
        )

    if not isinstance(answer, str) or not answer.strip():
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason="empty_answer",
            sources=[],
            cited_doc_ids=[],
        )

    analysis = analyze_citations_and_claims(
        answer,
        assembled_documents,
    )

    if detect_abstention(answer):
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason="llm_abstention",
            sources=[],
            cited_doc_ids=[],
            claim_attributions=analysis.claim_attributions,
            citation_tokens=analysis.citation_tokens,
            unmatched_citations=analysis.unmatched_citations,
        )

    if not analysis.cited_sources:
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason="no_matching_citation",
            sources=[],
            cited_doc_ids=[],
            claim_attributions=analysis.claim_attributions,
            citation_tokens=analysis.citation_tokens,
            unmatched_citations=analysis.unmatched_citations,
        )

    if analysis.unmatched_citations:
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason="unmatched_citation",
            sources=[],
            cited_doc_ids=[],
            claim_attributions=analysis.claim_attributions,
            citation_tokens=analysis.citation_tokens,
            unmatched_citations=analysis.unmatched_citations,
        )

    # Reject the complete answer if at least one claim has no matched source.
    ungrounded_claims = [
    attribution
    for attribution in analysis.claim_attributions
    if (
        not attribution.is_grounded
        and not _is_non_factual_transition(attribution.claim)
    )
    ]

    if ungrounded_claims:
        return GroundedOutputDecision(
            answer=effective_abstention_message,
            is_abstained=True,
            abstention_reason="ungrounded_claim",
            sources=[],
            cited_doc_ids=[],
            claim_attributions=analysis.claim_attributions,
            citation_tokens=analysis.citation_tokens,
            unmatched_citations=analysis.unmatched_citations,
        )

    return GroundedOutputDecision(
        answer=answer,
        is_abstained=False,
        abstention_reason=None,
        sources=analysis.cited_sources,
        cited_doc_ids=analysis.cited_doc_ids,
        claim_attributions=analysis.claim_attributions,
        citation_tokens=analysis.citation_tokens,
        unmatched_citations=[],
    )
