import csv
import json
import tempfile
from pathlib import Path

import pytest

from ml.retrieval.data_loader import load_chunks

BOILERPLATE_TEXT = (
    "Product guide \u2014 Smartphones\n\n"
    "R\u00e9f\u00e9rence CAT-99 \u00b7 version 1.0 \u00b7 entr\u00e9e en vigueur 2026-09-01 \u00b7 NovaShop\n\n"
    "Document fictif \u2014 NovaShop est une soci\u00e9t\u00e9 imaginaire.\n\n"
    "This page presents the smartphone range."
)


def record(doc_id, unit_id, text, needs_ocr=False, fmt="docx", unit_type="section"):
    return {
        "doc_id": doc_id, "language": "en", "format": fmt, "category": "product_guides",
        "title": "Product guide", "source_path": "x",
        "record_id": f"{doc_id}:en:{fmt}:{unit_id}", "unit_type": unit_type,
        "unit_id": unit_id, "page": None, "section": "Intro", "text": text,
        "needs_ocr": needs_ocr,
    }


def write_files(tmp, records):
    tmp = Path(tmp)
    columns = ["doc_id", "record_type", "language", "doc_type", "version",
               "effective_date", "chunking_profile", "index_in_rag"]
    base = {"language": "en", "doc_type": "catalogue", "version": "1.0",
            "effective_date": "2026-09-01", "chunking_profile": "catalogue_section"}
    rows = [
        {**base, "doc_id": "CAT-99", "record_type": "knowledge_base_document", "index_in_rag": "yes"},
        {**base, "doc_id": "EXT-01", "record_type": "external_reference", "index_in_rag": "no"},
    ]
    manifest = tmp / "source_manifest.csv"
    with open(manifest, "w", encoding="utf-8-sig", newline="") as f:  # BOM like the real file
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    jsonl = tmp / "documents.jsonl"
    jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
    return jsonl, manifest


def test_faq_records_with_qa_pair_unit_type_are_accepted():
    with tempfile.TemporaryDirectory() as tmp:
        jsonl, manifest = write_files(tmp, [
            record("CAT-99", "FAQ-99-Q01", "How do I return an item?", fmt="json", unit_type="qa_pair"),
        ])
        chunks, report = load_chunks(jsonl, manifest)
    assert report.chunks == 1 and chunks[0].unit_type == "qa_pair"


def test_invalid_records_are_reported_when_not_strict():
    with tempfile.TemporaryDirectory() as tmp:
        jsonl, manifest = write_files(tmp, [
            record("CAT-99", "s1", "this valid text has enough words to be kept"),
            record("CAT-99", "s2", "this other text has a bad unit type", unit_type="bogus"),
        ])
        with pytest.raises(ValueError):
            load_chunks(jsonl, manifest)  # strict by default
        chunks, report = load_chunks(jsonl, manifest, strict=False)
    assert report.chunks == 1 and report.invalid == 1
    assert "CAT-99:en:docx:s2" in report.invalid_examples[0]


def test_load_chunks_filters_and_cleans():
    with tempfile.TemporaryDirectory() as tmp:
        jsonl, manifest = write_files(tmp, [
            record("CAT-99", "s1", BOILERPLATE_TEXT),
            record("CAT-99", "p1", "scanned page", needs_ocr=True, fmt="pdf"),
            record("EXT-01", "s1", "external reference text"),
        ])
        chunks, report = load_chunks(jsonl, manifest)

    assert report.records_read == 3
    assert report.chunks == 1 and len(chunks) == 1
    assert report.skipped_ocr == 1
    assert report.skipped_not_indexed == 1
    assert report.boilerplate_lines_removed == 2
    assert "fictif" not in chunks[0].text.lower()
    assert "version 1.0" not in chunks[0].text
    assert "smartphone range" in chunks[0].text
    assert chunks[0].chunking_profile == "catalogue_section"


def test_title_only_units_are_dropped():
    from ml.retrieval.data_loader import is_title_only

    title = "Product guide \u2014 Audio (headphones, earbuds, speakers)"
    assert is_title_only(title, title)
    assert is_title_only(title + "\n\nShort.", title)
    assert not is_title_only(title + "\n\nThis page presents the audio range and its conditions of sale.", title)
    assert not is_title_only("How do I create an account?\n\nGo to the account page and choose Create.", "FAQ")

    with tempfile.TemporaryDirectory() as tmp:
        jsonl, manifest = write_files(tmp, [
            {**record("CAT-99", "s1", "Product guide"), "title": "Product guide"},
            record("CAT-99", "s2", "1. Available ranges\n\nSeveral models are available from 1 299 MAD."),
        ])
        chunks, report = load_chunks(jsonl, manifest)
    assert report.skipped_title_only == 1 and report.chunks == 1
    assert chunks[0].unit_id == "s2"
