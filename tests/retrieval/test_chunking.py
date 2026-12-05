import pytest

from ml.retrieval.chunking import apply_chunking, find_headings, split_document
from ml.retrieval.models import Chunk

PAGE_1 = """Damaged, wrong or missing item

Version: 1.0 \u00b7 Effective date: 1 September 2026
This document covers incidents occurring at delivery or before receipt.
1. Parcel damaged on delivery
The customer must refuse the parcel if the packaging is visibly torn.
If the customer accepts the parcel, they have 48 hours to report the damage to support, with:
1. the order number;
2. at least three photos (packaging, label, product);
3. a description of the damage.
After 48 hours, the damage is presumed to have occurred after delivery.
2. Wrong item
If the delivered product does not match the order, the customer must report it within 7 days.
3. Missing item
A missing item must be reported within 48 hours of delivery.
4. Parcel not received
Three outcomes are possible:
Investigation outcome | Proposed solution
Parcel found | Immediate reshipment, fees waived
Parcel lost, carrier responsibility | Replacement or full refund"""

PAGE_2 = """Parcel delivered to another address by customer error | Reshipment charged 39 MAD
5. Fraud and false claims
Every loss or damage report is verified.
6. Dead on arrival (DOA)
A defect noticed within 48 hours is handled as a priority.
7. Refund of fees
All fees are borne by NovaShop.
8. Escalation
A case unresolved after 5 business days is escalated."""


def page_chunk(doc_id, language, page, text, unit_type="page", fmt="pdf"):
    return Chunk(
        chunk_id=f"{doc_id}:{language}:{fmt}:p{page}:c1", doc_id=doc_id, language=language, chunk_index=1,
        title="Damaged, wrong or missing item", section=None, page=page, unit_type=unit_type,
        unit_id=f"p{page}", format=fmt, source_path="x", doc_type="policy", category="policies",
        chunking_profile="policy_clause", version="1.0", effective_date="2026-09-01",
        text=text, word_count=len(text.split()),
    )


PAGES = [page_chunk("POL-09", "en", 1, PAGE_1), page_chunk("POL-09", "en", 2, PAGE_2)]


def test_list_items_are_not_headings():
    headings = find_headings(PAGE_1 + "\n" + PAGE_2)
    assert [m.group(1) for m in headings] == ["1", "2", "3", "4", "5", "6", "7", "8"]


def test_a_document_is_cut_into_its_numbered_sections():
    sections = split_document(PAGES)
    assert [c.unit_id for c in sections] == ["s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"]
    by_unit = {c.unit_id: c for c in sections}
    assert by_unit["s2"].section == "2. Wrong item"
    assert "within 7 days" in by_unit["s2"].text and "Missing item" not in by_unit["s2"].text
    assert by_unit["s0"].section == "Damaged, wrong or missing item"
    assert all(c.unit_type == "section" and c.doc_id == "POL-09" for c in sections)
    assert len({c.chunk_id for c in sections}) == len(sections)


def test_a_table_split_by_a_page_break_is_put_back_together():
    section_4 = {c.unit_id: c for c in split_document(PAGES)}["s4"]
    assert "Parcel found" in section_4.text
    assert "customer error | Reshipment charged 39 MAD" in section_4.text


def test_each_section_keeps_the_page_where_it_starts():
    pages = {c.unit_id: c.page for c in split_document(PAGES)}
    assert pages["s1"] == 1 and pages["s4"] == 1 and pages["s5"] == 2 and pages["s8"] == 2


def test_a_document_without_headings_is_left_unchanged():
    plain = [page_chunk("REG-09", "en", 1, "Just a paragraph.\nAnd another one without any heading.")]
    assert split_document(plain) == plain


def test_accented_french_headings():
    text = "Titre\n1. \u00c9ligibilit\u00e9 du retour\nLe client dispose de 14 jours.\n2. D\u00e9lais\nRemboursement sous 7 jours."
    sections = split_document([page_chunk("POL-01", "fr", 1, text)])
    assert [c.section for c in sections][1:] == ["1. \u00c9ligibilit\u00e9 du retour", "2. D\u00e9lais"]


def test_apply_chunking_only_touches_pdf_pages_and_keeps_the_order():
    faq = page_chunk("FAQ-01", "en", 1, "A question and its answer.", unit_type="qa_pair", fmt="json")
    result = apply_chunking([faq] + PAGES, "section")
    assert result[0] == faq
    assert len(result) == 10
    assert apply_chunking([faq] + PAGES, "page") == [faq] + PAGES


def test_unknown_strategy():
    with pytest.raises(ValueError):
        apply_chunking(PAGES, "paragraph")
