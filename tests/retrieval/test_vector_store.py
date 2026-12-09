import numpy as np
import pytest

from ml.retrieval.models import Chunk
from ml.retrieval.vector_store import (
    build_collection, build_where, chunk_from_stored, open_collection,
    query_collection, verify_index,
)

MODEL = "fake/model-a"


def make_chunks(n: int = 6) -> list[Chunk]:
    chunks = []
    for i in range(n):
        language = "fr" if i % 2 == 0 else "en"
        doc_type = "faq" if i % 3 == 0 else "policy"
        text = f"text number {i} in {language}"
        chunks.append(Chunk(
            chunk_id=f"DOC-{i:02d}:{language}:docx:s{i}:c1", doc_id=f"DOC-{i:02d}", language=language,
            chunk_index=1, title=f"Title {i}", section=None if i % 2 else f"Section {i}", page=None,
            unit_type="section", unit_id=f"s{i}", format="docx", source_path="x",
            doc_type=doc_type, category="test", chunking_profile="test", version="1.0",
            effective_date="2026-09-01", text=text, word_count=len(text.split()),
        ))
    return chunks


def make_embeddings(n: int, dim: int = 16) -> np.ndarray:
    emb = np.random.default_rng(0).normal(size=(n, dim)).astype(np.float32)
    return emb / np.linalg.norm(emb, axis=1, keepdims=True)


def test_build_collection_stores_every_chunk(tmp_path):
    chunks = make_chunks()
    collection = build_collection(chunks, make_embeddings(len(chunks)), MODEL, path=tmp_path)
    assert collection.count() == len(chunks)


def test_rebuild_replaces_the_previous_index(tmp_path):
    build_collection(make_chunks(6), make_embeddings(6), MODEL, path=tmp_path)
    collection = build_collection(make_chunks(4), make_embeddings(4), MODEL, path=tmp_path)
    assert collection.count() == 4


def test_duplicate_chunk_ids_are_rejected(tmp_path):
    chunks = make_chunks(3)
    with pytest.raises(ValueError):
        build_collection(chunks + [chunks[0]], make_embeddings(4), MODEL, path=tmp_path)


def test_a_chunk_finds_itself_and_survives_the_round_trip(tmp_path):
    chunks, emb = make_chunks(), make_embeddings(6)
    collection = build_collection(chunks, emb, MODEL, path=tmp_path)
    (best, similarity), *_ = query_collection(collection, emb[1], top_k=3)
    assert best == chunks[1]  # all fields, including the dropped None ones, are restored
    assert similarity == pytest.approx(1.0, abs=1e-3)


def test_language_filter(tmp_path):
    chunks, emb = make_chunks(), make_embeddings(6)
    collection = build_collection(chunks, emb, MODEL, path=tmp_path)
    results = query_collection(collection, emb[0], top_k=6, language="en")
    assert results and all(c.language == "en" for c, _ in results)


def test_metadata_filter_with_language(tmp_path):
    chunks, emb = make_chunks(), make_embeddings(6)
    collection = build_collection(chunks, emb, MODEL, path=tmp_path)
    results = query_collection(collection, emb[0], top_k=6, language="fr", filters={"doc_type": ["faq"]})
    assert results and all(c.language == "fr" and c.doc_type == "faq" for c, _ in results)


def test_build_where():
    assert build_where() is None
    assert build_where("fr") == {"language": "fr"}
    assert build_where("fr", {"doc_type": "faq"}) == {
        "$and": [{"language": "fr"}, {"doc_type": {"$in": ["faq"]}}]
    }


def test_open_collection_checks_the_embedding_model(tmp_path):
    build_collection(make_chunks(), make_embeddings(6), MODEL, path=tmp_path)
    assert open_collection(MODEL, path=tmp_path).count() == 6
    with pytest.raises(RuntimeError):
        open_collection("fake/model-b", path=tmp_path)


def test_open_collection_missing_index_gives_a_helpful_error(tmp_path):
    with pytest.raises(RuntimeError) as error:
        open_collection(MODEL, path=tmp_path)
    assert "build_index" in str(error.value)


def test_verify_index_passes_on_a_good_index(tmp_path):
    chunks, emb = make_chunks(), make_embeddings(6)
    collection = build_collection(chunks, emb, MODEL, path=tmp_path)
    verify_index(collection, chunks, emb)


def test_verify_index_detects_a_missing_vector(tmp_path):
    chunks, emb = make_chunks(), make_embeddings(6)
    collection = build_collection(chunks[:5], emb[:5], MODEL, path=tmp_path)
    with pytest.raises(RuntimeError):
        verify_index(collection, chunks, emb)


def test_chunk_from_stored_restores_missing_optional_fields():
    chunk = make_chunks(2)[1]  # section is None
    assert chunk_from_stored(chunk.chroma_metadata(), chunk.text) == chunk


def test_open_or_create_collection_keeps_its_content_between_openings(tmp_path):
    from ml.retrieval.vector_store import delete_document, list_chunks, open_or_create_collection, upsert_chunks

    chunks, emb = make_chunks(), make_embeddings(6)
    first = open_or_create_collection(MODEL, tmp_path, "uploads_test")
    assert first.count() == 0
    upsert_chunks(first, chunks, emb)
    second = open_or_create_collection(MODEL, tmp_path, "uploads_test")  # a restart
    assert second.count() == 6 and sorted(c.chunk_id for c in list_chunks(second)) == sorted(c.chunk_id for c in chunks)
    with pytest.raises(RuntimeError):
        open_or_create_collection("fake/model-b", tmp_path, "uploads_test")

    assert delete_document(second, chunks[0].doc_id) == 1
    assert second.count() == 5 and delete_document(second, "no-such-doc") == 0
