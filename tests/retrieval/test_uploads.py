import re
import threading
import zlib

import numpy as np
import pytest

from ml.retrieval.bm25_retriever import BM25Retriever
from ml.retrieval.chunking import chunk_free_text, pack_text
from ml.retrieval.dense_retriever import DenseRetriever
from ml.retrieval.embedding_models import chunk_text, embed_chunks
from ml.retrieval.models import Chunk
from ml.retrieval.uploads import RuntimeIndexer, UploadStore, clean_name, make_upload_chunks, upload_doc_id
from ml.retrieval.vector_store import build_collection

SPEC = {"name": "fake/model", "query_prefix": "", "passage_prefix": ""}


class FakeModel:
    """Hashes words into 64 dimensions: deterministic, no download."""

    def encode(self, texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False):
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                out[i, zlib.crc32(word.encode()) % 64] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms


def base_chunk(doc_id, text):
    return Chunk(
        chunk_id=f"{doc_id}:en:docx:s1:c1", doc_id=doc_id, language="en", chunk_index=1, title=f"Title {doc_id}",
        section=None, page=None, unit_type="section", unit_id="s1", format="docx", source_path="x",
        doc_type="faq", category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text=text, word_count=len(text.split()),
    )


NAMES = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
BASE = [base_chunk(f"B{i}", f"corpus {w} about orders and delivery times {w}") for i, w in enumerate(NAMES)]
ZEBRA = "The zebra warranty covers stripes for twelve months. Claims need the original invoice and the serial number."
LION = "The lion policy says nothing about stripes but mentions manes, roaring and savannah visits every summer."


def make_indexer(tmp_path):
    model = FakeModel()
    base_collection = build_collection(BASE, model.encode([chunk_text(c) for c in BASE]), SPEC["name"],
                                       path=tmp_path / "base")
    store = UploadStore(tmp_path / "uploads", SPEC["name"])
    bm25 = BM25Retriever(BASE + store.chunks())
    dense = DenseRetriever(model=model, spec=SPEC, collection=base_collection,
                           extra_collection=store.collection, warmup=False)
    lock = threading.Lock()
    indexer = RuntimeIndexer(store, bm25, BASE, lambda chunks, guard: embed_chunks(model, SPEC, chunks, guard=guard), lock)
    return indexer, store, bm25, dense


def test_pack_text_keeps_paragraphs_together_and_respects_the_size():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(6))
    chunks = pack_text(text, max_words=100)
    assert len(chunks) == 3 and all(len(c.split()) <= 100 for c in chunks)
    assert chunks[0].count("Paragraph") == 2


def test_pack_text_cuts_long_paragraphs_at_sentences_and_long_sentences_by_words():
    sentences = ". ".join(f"Sentence {i} " + "x " * 30 for i in range(10)) + "."
    pieces = pack_text(sentences, max_words=80)
    assert len(pieces) > 1 and all(len(p.split()) <= 80 for p in pieces)
    one_huge_sentence = "word " * 500
    assert all(len(p.split()) <= 100 for p in pack_text(one_huge_sentence, max_words=100))
    assert pack_text("   ") == []


def test_chunk_free_text_uses_numbered_headings_when_there_are_some():
    text = "Intro line.\n1. Scope\nThis covers repairs.\n2. Limits\nNo coverage for water damage.\nSee section 2."
    parts = chunk_free_text(text, max_words=50)
    assert [label for label, _ in parts] == [None, "1. Scope", "2. Limits"]
    assert parts[2][1].startswith("2. Limits") and "water damage" in parts[2][1]
    assert chunk_free_text("No headings here, only a sentence.")[0][0] is None


def test_make_upload_chunks_follow_the_corpus_format():
    chunks = make_upload_chunks("garantie 2027.pdf", ZEBRA, "en", today="2026-12-07")
    first = chunks[0]
    assert first.doc_id == "upload:garantie 2027.pdf" == upload_doc_id("garantie 2027.pdf")
    assert first.title == "garantie 2027.pdf" and first.doc_type == "upload" and first.format == "text"
    assert first.chunk_id == "upload:garantie 2027.pdf:en:text:s1:c1" and first.effective_date == "2026-12-07"
    assert first.to_dict()["language"] == "en"
    assert first.chroma_metadata()["doc_type"] == "upload"


def test_clean_name():
    assert clean_name("  report.pdf ") == "report.pdf"
    for bad in ("", "   ", "x" * 201):
        with pytest.raises(ValueError):
            clean_name(bad)


def test_an_uploaded_document_is_found_by_bm25_and_by_dense_search(tmp_path):
    indexer, store, bm25, dense = make_indexer(tmp_path)
    answer = indexer.index("zebra.pdf", ZEBRA, "en")
    assert answer["chunks_added"] >= 1 and answer["replaced"] is False and answer["language"] == "en"

    assert bm25.search("zebra warranty stripes", top_k=1, language="en")[0].chunk.doc_id == "upload:zebra.pdf"
    top = dense.search("zebra warranty stripes", top_k=1, language="en")[0]
    assert top.chunk.doc_id == "upload:zebra.pdf" and top.to_api_dict()["doc_name"] == "zebra.pdf"
    # the corpus is still found
    assert dense.search("corpus charlie orders delivery", top_k=1, language="en")[0].chunk.doc_id == "B2"


def test_uploading_again_with_the_same_name_replaces_the_document(tmp_path):
    indexer, store, bm25, dense = make_indexer(tmp_path)
    indexer.index("animals.pdf", ZEBRA, "en")
    second = indexer.index("animals.pdf", LION, "en")
    assert second["replaced"] is True and second["chunks_replaced"] >= 1
    assert len(store.chunks()) == second["chunks_added"]  # no duplicate, nothing left of the old version
    assert not bm25.search("zebra stripes invoice", top_k=3, language="en") or all(
        "zebra" not in r.chunk.text for r in bm25.search("zebra stripes invoice", top_k=3, language="en"))
    assert bm25.search("lion manes savannah", top_k=1, language="en")[0].chunk.doc_id == "upload:animals.pdf"


def test_delete_removes_the_document_from_both_indexes(tmp_path):
    indexer, store, bm25, dense = make_indexer(tmp_path)
    indexer.index("zebra.pdf", ZEBRA, "en")
    assert indexer.documents() == [{"doc_name": "zebra.pdf", "language": "en", "chunks": 1}]
    removed = indexer.delete("zebra.pdf")
    assert removed == {"doc_name": "zebra.pdf", "chunks_removed": 1}
    assert indexer.documents() == []
    assert all(r.chunk.doc_type != "upload" for r in bm25.search("zebra warranty", top_k=3, language="en"))
    assert all(r.chunk.doc_type != "upload" for r in dense.search("zebra warranty", top_k=3, language="en"))
    with pytest.raises(KeyError):
        indexer.delete("zebra.pdf")


def test_uploads_survive_a_restart(tmp_path):
    indexer, store, bm25, dense = make_indexer(tmp_path)
    indexer.index("zebra.pdf", ZEBRA, "en")
    reopened = UploadStore(tmp_path / "uploads", SPEC["name"])  # what happens when the container restarts
    assert [c.doc_id for c in reopened.chunks()] == ["upload:zebra.pdf"]
    with pytest.raises(RuntimeError):
        UploadStore(tmp_path / "uploads", "another/model")  # vectors of another model are refused


def test_invalid_uploads_are_rejected(tmp_path):
    indexer, *_ = make_indexer(tmp_path)
    for kwargs in ({"doc_name": "", "text": ZEBRA, "language": "en"},
                   {"doc_name": "a.pdf", "text": "too short", "language": "en"},
                   {"doc_name": "a.pdf", "text": "word " * 100_001, "language": "en"},
                   {"doc_name": "a.pdf", "text": ZEBRA, "language": "ar"}):
        with pytest.raises(ValueError):
            indexer.index(**kwargs)
