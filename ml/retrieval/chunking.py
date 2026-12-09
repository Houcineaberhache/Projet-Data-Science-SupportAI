"""Chunking strategies, applied on the chunks produced by the data loader.

page     keep the chunks as extracted (a PDF page is one chunk). Baseline.
section  re-cut the PDF documents (policies, regulatory summaries) at their numbered
         section headings: "1. Parcel damaged on delivery", "2. Wrong item"...
         DOCX sections and FAQ pairs are already small units and are not touched.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Optional, Sequence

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


# ---------------------------------------------------------------------------------------------
# Free text (documents uploaded at run time): no page or section information is available.

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def pack_text(text: str, max_words: int = 180) -> list[str]:
    """Cut a text into chunks of about `max_words` words, along its paragraphs.

    Paragraphs (separated by blank lines) are kept together when they fit; a long paragraph is
    cut at sentence ends; a very long sentence is cut by words as a last resort.
    """
    units: list[str] = []
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()):
        if len(paragraph.split()) <= max_words:
            units.append(paragraph)
            continue
        for sentence in _SENTENCE_RE.split(paragraph):
            words = sentence.split()
            if len(words) <= max_words:
                units.append(sentence)
            else:
                units += [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]

    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for unit in units:
        n = len(unit.split())
        if current and size + n > max_words:
            chunks.append("\n\n".join(current))
            current, size = [], 0
        current.append(unit)
        size += n
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def chunk_free_text(text: str, max_words: int = 180) -> list[tuple[Optional[str], str]]:
    """(section heading or None, chunk text) for a text of unknown structure.

    Numbered headings ("1. Purpose") are used when there are at least two, as in our policies;
    otherwise the text is cut along its paragraphs. A section longer than `max_words` gives
    several chunks, each starting with the heading so that no chunk loses its context.
    """
    text = text.replace("\r\n", "\n").strip()
    headings = find_headings(text)
    if len(headings) < 2:
        return [(None, part) for part in pack_text(text, max_words)]

    bounds = [0] + [m.start() for m in headings] + [len(text)]
    out: list[tuple[Optional[str], str]] = []
    for i in range(len(bounds) - 1):
        piece = text[bounds[i]:bounds[i + 1]].strip()
        if not piece:
            continue
        label = None if i == 0 else f"{headings[i - 1].group(1)}. {headings[i - 1].group(2).strip()}"
        for part in pack_text(piece, max_words):
            if label and not part.startswith(label):
                part = f"{label}\n{part}"
            out.append((label, part))
    return out
