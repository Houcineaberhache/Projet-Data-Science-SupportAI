import pytest

from ml.retrieval.hybrid_retriever import HybridRetriever
from ml.retrieval.models import Chunk
from ml.retrieval.results import SearchResult


def chunk(name: str) -> Chunk:
    return Chunk(
        chunk_id=f"{name}:en:docx:s1:c1", doc_id=name, language="en", chunk_index=1, title="t", section=None,
        page=None, unit_type="section", unit_id="s1", format="docx", source_path="x", doc_type="faq",
        category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text="text", word_count=1,
    )


class Fixed:
    """A retriever that always returns the same ranking and records how it was called."""

    def __init__(self, names):
        self.names, self.calls, self.resolved = names, [], 0

    def resolve_language(self, query, language="auto"):
        self.resolved += 1
        return "en" if language == "auto" else language

    def search(self, query, top_k=5, language="auto", filters=None):
        self.calls.append({"top_k": top_k, "language": language, "filters": filters})
        return [SearchResult(rank=i, score=1.0, chunk=chunk(n)) for i, n in enumerate(self.names[:top_k], 1)]


def test_a_chunk_ranked_well_by_both_retrievers_wins():
    hybrid = HybridRetriever([Fixed(["x", "y"]), Fixed(["y", "z"])])
    results = hybrid.search("q", top_k=3)
    assert [r.chunk.doc_id for r in results] == ["y", "x", "z"]
    assert results[0].rank == 1 and results[0].score == pytest.approx(1 / 61 + 1 / 62)


def test_weights_change_the_balance():
    first, second = Fixed(["z"]), Fixed(["x"])
    assert HybridRetriever([first, second]).search("q", top_k=1)[0].chunk.doc_id == "x"  # tie: by chunk id
    assert HybridRetriever([first, second], weights=[3.0, 1.0]).search("q", top_k=1)[0].chunk.doc_id == "z"


def test_language_is_decided_once_and_filters_are_passed_on():
    a, b = Fixed(["x"]), Fixed(["y"])
    HybridRetriever([a, b], candidates=7).search("q", language="auto", filters={"doc_type": ["faq"]})
    assert a.resolved == 1 and b.resolved == 0
    for retriever in (a, b):
        assert retriever.calls[0] == {"top_k": 7, "language": "en", "filters": {"doc_type": ["faq"]}}


def test_top_k_and_invalid_arguments():
    hybrid = HybridRetriever([Fixed(["a", "b", "c", "d"])])
    assert len(hybrid.search("q", top_k=2)) == 2
    with pytest.raises(ValueError):
        hybrid.search("q", top_k=0)
    with pytest.raises(ValueError):
        HybridRetriever([])
    with pytest.raises(ValueError):
        HybridRetriever([Fixed(["a"])], weights=[1.0, 2.0])


def test_max_score_is_the_score_of_a_chunk_ranked_first_by_everyone():
    hybrid = HybridRetriever([Fixed(["x"]), Fixed(["x"])], weights=[3.0, 1.0], k=60)
    assert hybrid.max_score == pytest.approx(4 / 61)
    assert hybrid.search("q", top_k=1)[0].score == pytest.approx(hybrid.max_score)
