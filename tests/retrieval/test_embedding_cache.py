import numpy as np

from ml.retrieval import embedding_models as em
from ml.retrieval.models import Chunk

SPEC = {"name": "fake/model", "query_prefix": "", "passage_prefix": ""}


class CountingModel:
    def __init__(self):
        self.encoded = []

    def encode(self, texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False):
        self.encoded.extend(texts)
        return np.array([[float(len(t)), 1.0] for t in texts], dtype=np.float32)


def chunk(i):
    text = f"text {i}"
    return Chunk(
        chunk_id=f"D:{i}", doc_id="D", language="en", chunk_index=1, title="T", section=None, page=None,
        unit_type="section", unit_id=f"s{i}", format="docx", source_path="x", doc_type="faq",
        category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text=text, word_count=2,
    )


def test_texts_are_encoded_only_once(tmp_path):
    old = em.CACHE_DIR
    em.CACHE_DIR = tmp_path
    try:
        model = CountingModel()
        first, seconds = em.encode_passages(model, SPEC, [chunk(1), chunk(2)])
        assert seconds is not None and len(model.encoded) == 2

        second, seconds = em.encode_passages(model, SPEC, [chunk(1), chunk(2)])
        assert seconds is None and len(model.encoded) == 2  # nothing encoded again
        assert np.array_equal(first, second)

        third, _ = em.encode_passages(model, SPEC, [chunk(2), chunk(3), chunk(1)])
        assert len(model.encoded) == 3  # only the new text was encoded
        assert np.array_equal(third[0], first[1]) and np.array_equal(third[2], first[0])
    finally:
        em.CACHE_DIR = old
