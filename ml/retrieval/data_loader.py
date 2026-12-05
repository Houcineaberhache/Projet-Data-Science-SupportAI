"""Build Chunk objects from the Data Engineering outputs.

Reads data/processed/extracted/documents.jsonl and joins every record with its
row in data/source_manifest.csv on (doc_id, language).
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .chunking import apply_chunking
from .config import CHUNKING, DOCUMENTS_JSONL, SOURCE_MANIFEST
from .models import Chunk, chunk_from_record

# Lines repeated at the top of documents. They carry no answer and would make
# the first chunk of every document look alike.
_BOILERPLATE = [
    # "Reference CAT-01 · version 1.0 · effective date ... · NovaShop"
    re.compile(r"^[ \t]*R[\u00e9e]f[\u00e9e]rence[ \t]+[A-Z]{2,4}-\d+.*\bversion\b.*$",
               re.IGNORECASE | re.MULTILINE),
    # "Document fictif - NovaShop est une societe imaginaire ..."
    re.compile(r"^[ \t]*(Document fictif|Fictional document|Fictitious document)\b.*$",
               re.IGNORECASE | re.MULTILINE),
]


@dataclass
class LoadReport:
    records_read: int = 0
    chunks: int = 0
    skipped_not_indexed: int = 0
    skipped_ocr: int = 0
    skipped_empty: int = 0
    skipped_title_only: int = 0
    boilerplate_lines_removed: int = 0
    invalid: int = 0
    chunking: str = "page"
    invalid_examples: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return (
            f"records read: {self.records_read} | chunks: {self.chunks} | "
            f"not indexed: {self.skipped_not_indexed} | needs OCR: {self.skipped_ocr} | "
            f"empty after cleaning: {self.skipped_empty} | title only: {self.skipped_title_only} | "
            f"boilerplate lines removed: {self.boilerplate_lines_removed} | "
            f"invalid: {self.invalid} | chunking: {self.chunking}"
        )


def clean_text(text: str) -> tuple[str, int]:
    """Remove boilerplate lines. Returns (clean text, number of lines removed)."""
    removed = 0
    for pattern in _BOILERPLATE:
        text, n = pattern.subn("", text)
        removed += n
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, removed


def is_title_only(text: str, title: str, min_words: int = 5) -> bool:
    """A unit that holds nothing but the document title (or a heading and a few words).

    Such a chunk matches any question that mentions the product or topic of the title, and
    gives a RAG model nothing to answer with.
    """
    return len(text.replace(title, " ").split()) < min_words


def load_manifest(path: Path = SOURCE_MANIFEST) -> dict[tuple[str, str], dict[str, Any]]:
    """Manifest rows to index, keyed by (doc_id, language)."""
    # utf-8-sig: the manifest starts with a BOM
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {
            (row["doc_id"], row["language"]): row
            for row in csv.DictReader(f)
            if row["record_type"] == "knowledge_base_document"
            and row["index_in_rag"].strip().lower() == "yes"
        }


def load_chunks(
    jsonl_path: Path = DOCUMENTS_JSONL,
    manifest_path: Path = SOURCE_MANIFEST,
    strict: bool = True,
    chunking: Optional[str] = None,
) -> tuple[list[Chunk], LoadReport]:
    """Load all indexable chunks.

    strict=True stops at the first invalid record. strict=False skips invalid
    records and lists them in the report, to see every problem at once.
    `chunking` is "page" or "section" (default: config.CHUNKING).
    """
    manifest = load_manifest(manifest_path)
    report = LoadReport()
    chunks: list[Chunk] = []

    with open(jsonl_path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            record = json.loads(line)
            report.records_read += 1

            row = manifest.get((record["doc_id"], record["language"]))
            if row is None:
                report.skipped_not_indexed += 1
                continue
            if record.get("needs_ocr"):
                report.skipped_ocr += 1
                continue

            text, removed = clean_text(record["text"])
            report.boilerplate_lines_removed += removed
            if not text:
                report.skipped_empty += 1
                continue

            if is_title_only(text, record["title"]):
                report.skipped_title_only += 1
                continue

            try:
                chunks.append(chunk_from_record(record, row, text=text))
            except (ValueError, KeyError) as exc:
                if strict:
                    raise
                report.invalid += 1
                if len(report.invalid_examples) < 5:
                    report.invalid_examples.append(f"{record.get('record_id')}: {exc}")

    report.chunking = chunking or CHUNKING
    chunks = apply_chunking(chunks, report.chunking)
    report.chunks = len(chunks)
    return chunks, report
