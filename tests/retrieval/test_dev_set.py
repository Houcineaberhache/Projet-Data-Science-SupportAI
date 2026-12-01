from collections import Counter

import pytest

from ml.retrieval.benchmark_embeddings import load_dev_set
from ml.retrieval.config import DOCUMENTS_JSONL
from ml.retrieval.data_loader import load_chunks


def test_dev_set_is_well_formed():
    dev = load_dev_set()
    qids = [item["qid"] for item in dev]
    assert len(qids) == len(set(qids))
    counts = Counter(item["language"] for item in dev)
    assert counts["en"] == counts["fr"] > 0


def test_relevant_doc_ids_exist_in_the_corpus():
    if not DOCUMENTS_JSONL.exists():
        pytest.skip("corpus not available")
    chunks, _ = load_chunks(strict=False)
    known = {c.doc_id for c in chunks}
    for item in load_dev_set():
        assert set(item["relevant_doc_ids"]) <= known, item["qid"]
