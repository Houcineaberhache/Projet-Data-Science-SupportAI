import pytest

from ml.retrieval.models import Chunk
from ml.retrieval.results import SearchResult
from ml.retrieval.service import MAX_TOP_K, RetrievalService, clean_filters


def chunk(doc_id: str, section=None, page=None) -> Chunk:
    return Chunk(
        chunk_id=f"{doc_id}:en:pdf:s1:c1", doc_id=doc_id, language="en", chunk_index=1, title=f"Title {doc_id}",
        section=section, page=page, unit_type="section", unit_id="s1", format="pdf", source_path="x",
        doc_type="policy", category="policies", chunking_profile="policy_clause", version="1.0",
        effective_date="2026-09-01", text=f"text of {doc_id}", word_count=4,
    )


class FakeRetriever:
    def __init__(self, label: str):
        self.label, self.calls = label, []

    def resolve_language(self, query, language="auto"):
        return "fr" if language == "auto" else language

    def search(self, query, top_k=5, language="auto", filters=None):
        self.calls.append({"query": query, "top_k": top_k, "language": language, "filters": filters})
        return [SearchResult(rank=1, score=0.5, chunk=chunk(self.label, section="2. Wrong item", page=1))][:top_k]


def make_service(default_mode="hybrid"):
    retrievers = {name: FakeRetriever(name) for name in ("hybrid", "dense", "bm25")}
    return RetrievalService(retrievers, default_mode, info={"chunks": 750}), retrievers


def test_default_mode_and_response_shape():
    service, retrievers = make_service()
    response = service.retrieve("my question")
    assert response["mode"] == "hybrid" and response["query"] == "my question"
    assert response["language_used"] == "fr" and response["latency_ms"] >= 0
    first = response["results"][0]
    assert first["doc_id"] == "hybrid" and first["rank"] == 1 and first["section"] == "2. Wrong item"
    assert {"doc_name", "snippet", "score", "chunk_id", "title", "page", "language", "doc_type"} <= set(first)
    assert retrievers["dense"].calls == [] and len(retrievers["hybrid"].calls) == 1


def test_mode_language_and_filters_are_passed_on():
    service, retrievers = make_service()
    response = service.retrieve("q", top_k=5, language="en", mode="bm25", filters={"doc_type": "faq"})
    assert response["mode"] == "bm25" and response["language_used"] == "en"
    assert retrievers["bm25"].calls[0] == {"query": "q", "top_k": 5, "language": "en",
                                           "filters": {"doc_type": ["faq"]}}


def test_invalid_arguments_are_rejected():
    service, _ = make_service()
    for bad in ({"mode": "magic"}, {"top_k": 0}, {"top_k": MAX_TOP_K + 1}, {"filters": {"title": "x"}},
                {"filters": {"doc_type": []}}, {"filters": {"doc_type": [""]}}):
        with pytest.raises(ValueError):
            service.retrieve("q", **bad)


def test_clean_filters():
    assert clean_filters(None) is None and clean_filters({}) is None
    assert clean_filters({"doc_type": "faq", "category": ["policies", "faq"]}) == {
        "doc_type": ["faq"], "category": ["policies", "faq"]}


def test_health_and_unavailable_default_mode():
    service, _ = make_service("dense")
    health = service.health()
    assert health["status"] == "ok" and health["default_mode"] == "dense"
    assert health["modes"] == ["bm25", "dense", "hybrid"] and health["chunks"] == 750
    with pytest.raises(ValueError):
        RetrievalService({"bm25": FakeRetriever("bm25")}, "hybrid")


def test_warm_up_searches_every_mode_in_both_languages():
    service, retrievers = make_service()
    service.warm_up()
    assert all(len(r.calls) == 2 for r in retrievers.values())


def test_scores_are_scaled_between_0_and_1_and_the_raw_score_is_kept():
    from ml.retrieval.service import scale_score

    assert scale_score(4 / 61, 4 / 61) == 1.0 and scale_score(3 / 61, 4 / 61) == pytest.approx(0.75)
    assert scale_score(0.5, 1.0) == 0.5 and scale_score(1.7, 1.0) == 1.0 and scale_score(-0.2, 1.0) == 0.0
    assert scale_score(8.0) == 0.5 and scale_score(0.0) == 0.0 and 0 < scale_score(16.0) < 1

    retrievers = {name: FakeRetriever(name) for name in ("hybrid", "dense", "bm25")}
    service = RetrievalService(retrievers, "hybrid", score_max={"hybrid": 1.0})
    hybrid_hit = service.retrieve("q")["results"][0]
    assert hybrid_hit["score"] == 0.5 and hybrid_hit["raw_score"] == 0.5  # FakeRetriever scores 0.5
    bm25_hit = service.retrieve("q", mode="bm25")["results"][0]
    assert 0 < bm25_hit["score"] < 1 and bm25_hit["raw_score"] == 0.5


def test_documents_endpoints_need_an_indexer():
    service, _ = make_service()
    with pytest.raises(RuntimeError):
        service.index_document("a.pdf", "some text here that is long enough to be indexed")
    assert "uploads" not in service.health()
