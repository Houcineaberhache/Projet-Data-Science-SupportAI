import re
import zlib

import numpy as np
import pytest

from ml.retrieval.dense_retriever import DenseRetriever
from ml.retrieval.embedding_models import chunk_text
from ml.retrieval.models import Chunk
from ml.retrieval.vector_store import build_collection

SPEC = {"name": "fake/model", "query_prefix": "", "passage_prefix": ""}


class FakeModel:
    """Hashes words into a 64-dimension vector: deterministic and needs no download."""

    def encode(self, texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False):
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                out[i, zlib.crc32(word.encode()) % 64] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms


def make_chunk(doc_id, language, title, text, doc_type="faq"):
    return Chunk(
        chunk_id=f"{doc_id}:{language}:docx:s1:c1", doc_id=doc_id, language=language, chunk_index=1,
        title=title, section=None, page=None, unit_type="section", unit_id="s1", format="docx",
        source_path="x", doc_type=doc_type, category="test", chunking_profile="test",
        version="1.0", effective_date="2026-09-01", text=text, word_count=len(text.split()),
    )


CHUNKS = [
    make_chunk("RET", "en", "Returns", "You can return headphones within 14 days of delivery.", "policy"),
    make_chunk("DEL", "en", "Delivery", "Standard delivery takes 2 to 4 days in Casablanca."),
    make_chunk("WAR", "en", "Warranty", "Smartphones have a 12 month warranty against defects."),
    make_chunk("RET", "fr", "Retours", "Vous disposez de 14 jours pour retourner un casque.", "policy"),
    make_chunk("DEL", "fr", "Livraison", "La livraison standard prend 2 a 4 jours a Casablanca."),
    make_chunk("WAR", "fr", "Garantie", "Les smartphones ont 12 mois de garantie contre les defauts."),
]


@pytest.fixture
def retriever(tmp_path):
    model = FakeModel()
    embeddings = model.encode([chunk_text(c) for c in CHUNKS])
    collection = build_collection(CHUNKS, embeddings, SPEC["name"], path=tmp_path)
    return DenseRetriever(model=model, spec=SPEC, collection=collection)


def test_the_best_chunk_comes_first(retriever):
    results = retriever.search("return headphones", top_k=3, language="en")
    assert results[0].chunk.doc_id == "RET"
    assert results[0].rank == 1


def test_only_the_requested_language_is_returned(retriever):
    for lang in ("en", "fr"):
        results = retriever.search("casablanca livraison delivery", top_k=6, language=lang)
        assert results and all(r.chunk.language == lang for r in results)


def test_top_k_is_respected_and_scores_decrease(retriever):
    results = retriever.search("warranty smartphones", top_k=2, language="en")
    assert len(results) == 2
    scores = [r.score for r in results]
    assert scores == sorted(scores, reverse=True)


def test_metadata_filter(retriever):
    results = retriever.search("return headphones", top_k=3, language="en", filters={"doc_type": ["faq"]})
    assert results and all(r.chunk.doc_type == "faq" for r in results)


def test_invalid_top_k_and_empty_query(retriever):
    with pytest.raises(ValueError):
        retriever.search("anything", top_k=0, language="en")
    assert retriever.search("   ", language="en") == []


def test_results_use_the_common_api_format(retriever):
    result = retriever.search("return headphones", top_k=1, language="en")[0]
    payload = result.to_api_dict()
    assert payload["doc_id"] == "RET" and payload["rank"] == 1
    assert {"doc_name", "snippet", "score", "chunk_id", "language"} <= set(payload)


def test_an_index_built_with_another_model_is_refused(tmp_path):
    model = FakeModel()
    build_collection(CHUNKS, model.encode([chunk_text(c) for c in CHUNKS]), "fake/model", path=tmp_path)
    with pytest.raises(RuntimeError):
        DenseRetriever(model_key="e5-base", path=tmp_path, model=model)  # e5-base != fake/model
