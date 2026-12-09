"""Chunk schema for the retrieval module (ClickUp task 1).

A Chunk is the unit that is indexed by BM25 and by ChromaDB. It is built from
one extraction record (data/processed/extracted/documents.jsonl) joined with
its manifest row (data/source_manifest.csv).

Standard library only, so it runs anywhere. The API contract (Pydantic) lives
in backend/schemas/retrieval.py and is not duplicated here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

LANGUAGES = ("fr", "en")
FORMATS = ("pdf", "docx", "json", "jsonl", "csv", "text")  # "text": documents uploaded at run time
# docs/data_schema.md says "qa", but the real extraction output uses "qa_pair".
# Both are accepted.
UNIT_TYPES = ("page", "section", "qa", "qa_pair")


@dataclass(frozen=True)
class Chunk:
    # Identity
    chunk_id: str          # "{record_id}:c{chunk_index}", unique across the index
    doc_id: str            # identical in FR and EN -> acts as the translation group
    language: str          # "fr" | "en"
    chunk_index: int       # 1 when the extraction unit is kept whole

    # Provenance (for citations and traceability)
    title: str
    section: Optional[str]
    page: Optional[int]
    unit_type: str         # "page" | "section" | "qa_pair"
    unit_id: str           # "p1", "s3", "FAQ-01-Q01"...
    format: str            # source format of the deliverable
    source_path: str

    # Filtering and analysis
    doc_type: str          # e.g. "policy", "faq"
    category: str          # e.g. "policies", "faq"
    chunking_profile: str  # e.g. "policy_clause", "qa_pair"
    version: str
    effective_date: str

    # Content
    text: str
    word_count: int

    def __post_init__(self) -> None:
        if self.language not in LANGUAGES:
            raise ValueError(f"{self.chunk_id}: bad language {self.language!r}")
        if self.format not in FORMATS:
            raise ValueError(f"{self.chunk_id}: bad format {self.format!r}")
        if self.unit_type not in UNIT_TYPES:
            raise ValueError(f"{self.chunk_id}: bad unit_type {self.unit_type!r}")
        if self.chunk_index < 1:
            raise ValueError(f"{self.chunk_id}: chunk_index must be >= 1")
        if not self.text.strip():
            raise ValueError(f"{self.chunk_id}: empty text")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def chroma_metadata(self) -> dict[str, str | int | float | bool]:
        """Metadata stored next to the vector in ChromaDB.

        Chroma only accepts flat str/int/float/bool values, so None fields are
        dropped and the text is stored separately as the document.
        """
        data = self.to_dict()
        data.pop("text")
        return {k: v for k, v in data.items() if v is not None}


def make_chunk_id(record_id: str, chunk_index: int = 1) -> str:
    return f"{record_id}:c{chunk_index}"


def chunk_from_record(
    record: dict[str, Any],
    manifest_row: dict[str, Any],
    chunk_index: int = 1,
    text: Optional[str] = None,
) -> Chunk:
    """Build a Chunk from an extraction record and its manifest row.

    `text` lets a chunker pass a cleaned or split version of record["text"].
    """
    body = record["text"] if text is None else text
    return Chunk(
        chunk_id=make_chunk_id(record["record_id"], chunk_index),
        doc_id=record["doc_id"],
        language=record["language"],
        chunk_index=chunk_index,
        title=record["title"],
        section=record.get("section"),
        page=record.get("page"),
        unit_type=record["unit_type"],
        unit_id=record["unit_id"],
        format=record["format"],
        source_path=record["source_path"],
        doc_type=manifest_row["doc_type"],
        category=record["category"],
        chunking_profile=manifest_row["chunking_profile"],
        version=manifest_row["version"],
        effective_date=manifest_row["effective_date"],
        text=body,
        word_count=len(body.split()),
    )
