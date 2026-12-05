"""Chunking strategies, applied on the chunks produced by the data loader.

page     keep the chunks as extracted (a PDF page is one chunk). Baseline.
section  re-cut the PDF documents (policies, regulatory summaries) at their numbered
         section headings: "1. Parcel damaged on delivery", "2. Wrong item"...
         DOCX sections and FAQ pairs are already small units and are not touched.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Sequence

from .models import Chunk

STRATEGIES = ("page", "section")

# A heading is alone on its line: "2. Wrong item". Capital first letter, no final
# punctuation (list items such as "1. the order number;" are not headings).
_HEADING_RE = re.compile(r"^(\d{1,2})\.[ \t]+([A-Z\u00c0-\u00d6\u00d8-\u00de][^\n]{0,78})$", re.MULTILINE)


def find_headings(text: str) -> list[re.Match]:
    """Numbered headings, which must run 1, 2, 3... in order (list items restart at 1)."""
    accepted: list[re.Match] = []
    expected = 1
    for match in _HEADING_RE.finditer(text):
        title = match.group(2).strip()
        if int(match.group(1)) != expected or title[-1] in ";:,.":
            continue
        accepted.append(match)
        expected += 1
    return accepted


def split_document(pages: Sequence[Chunk]) -> list[Chunk]:
    """Cut the pages of ONE document into sections. Falls back to the pages if no reliable heading."""
    pages = list(pages)
    full, page_starts = "", []
    for chunk in pages:  # pages are joined first: a section (or a table) can run over a page break
        page_starts.append((len(full), chunk.page))
        full += chunk.text.replace("\r\n", "\n").strip() + "\n"

    headings = find_headings(full)
    if len(headings) < 2:
        return pages

    def page_at(offset: int):
        return [p for start, p in page_starts if start <= offset][-1]

    first = pages[0]
    bounds = [0] + [m.start() for m in headings] + [len(full)]
    sections: list[Chunk] = []
    for i in range(len(bounds) - 1):
        text = full[bounds[i]:bounds[i + 1]].strip()
        if not text:
            continue
        if i == 0:  # title, version and scope, before the first heading
            unit_id, section = "s0", first.title
        else:
            match = headings[i - 1]
            unit_id, section = f"s{match.group(1)}", f"{match.group(1)}. {match.group(2).strip()}"
        sections.append(replace(
            first,
            chunk_id=f"{first.doc_id}:{first.language}:{first.format}:{unit_id}:c1",
            unit_type="section", unit_id=unit_id, section=section, page=page_at(bounds[i]),
            text=text, word_count=len(text.split()),
        ))
    return sections


def apply_chunking(chunks: Sequence[Chunk], strategy: str = "page") -> list[Chunk]:
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown chunking strategy {strategy!r}; choose from {STRATEGIES}")
    if strategy == "page":
        return list(chunks)

    pages: dict[tuple[str, str], list[Chunk]] = {}
    for chunk in chunks:
        if chunk.unit_type == "page":
            pages.setdefault((chunk.doc_id, chunk.language), []).append(chunk)

    out: list[Chunk] = []
    done: set[tuple[str, str]] = set()
    for chunk in chunks:
        if chunk.unit_type != "page":
            out.append(chunk)
            continue
        key = (chunk.doc_id, chunk.language)
        if key not in done:
            done.add(key)
            out.extend(split_document(sorted(pages[key], key=lambda c: c.page or 0)))
    return out
