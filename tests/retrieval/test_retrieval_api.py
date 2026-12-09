import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from ml.retrieval.api import create_app  # noqa: E402
from ml.retrieval.models import Chunk  # noqa: E402
from ml.retrieval.results import SearchResult  # noqa: E402
from ml.retrieval.service import RetrievalService  # noqa: E402


# Copy of backend/schemas/retrieval.py: if the backend contract changes, this test must fail.
class BackendSourceDocument(BaseModel):
    doc_name: str
    snippet: str
    score: float


class BackendRetrievalResponse(BaseModel):
    query: str
    results: list[BackendSourceDocument] = Field(default_factory=list)


class FakeRetriever:
    def resolve_language(self, query, language="auto"):
        return "en" if language == "auto" else language

    def search(self, query, top_k=5, language="auto", filters=None):
        chunk = Chunk(
            chunk_id="POL-09:en:pdf:s2:c1", doc_id="POL-09", language="en", chunk_index=1,
            title="Damaged, wrong or missing item", section="2. Wrong item", page=1, unit_type="section",
            unit_id="s2", format="pdf", source_path="x", doc_type="policy", category="policies",
            chunking_profile="policy_clause", version="1.0", effective_date="2026-09-01",
            text="2. Wrong item\nThe customer must report it within 7 days.", word_count=10,
        )
        return [SearchResult(rank=1, score=0.8, chunk=chunk)]


class FakeIndexer:
    """Stands in for the runtime indexer: remembers names, like the real one."""

    def __init__(self):
        self.docs = {}

    def index(self, doc_name, text, language="auto"):
        if len(text.split()) < 5:
            raise ValueError("text is too short: at least 5 words are needed")
        replaced = doc_name in self.docs
        self.docs[doc_name] = text
        return {"doc_name": doc_name, "chunks_added": 2, "chunks_replaced": 2 if replaced else 0,
                "replaced": replaced, "language": "en" if language == "auto" else language}

    def delete(self, doc_name):
        if doc_name not in self.docs:
            raise KeyError(doc_name)
        del self.docs[doc_name]
        return {"doc_name": doc_name, "chunks_removed": 2}

    def documents(self):
        return [{"doc_name": name, "language": "en", "chunks": 2} for name in sorted(self.docs)]


def make_service(indexer=None):
    return RetrievalService({m: FakeRetriever() for m in ("hybrid", "dense", "bm25")}, "hybrid",
                            info={"chunks": 750}, score_max={"hybrid": 1.0, "dense": 1.0}, indexer=indexer)


@pytest.fixture
def client():
    with TestClient(create_app(make_service())) as test_client:  # the "with" runs the start-up
        yield test_client


@pytest.fixture
def admin_client():
    with TestClient(create_app(make_service(FakeIndexer()), admin_key="secret")) as test_client:
        yield test_client


TEXT = "The zebra warranty covers stripes for twelve months with the original invoice."


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200 and response.json()["status"] == "ok"


def test_retrieve_follows_the_backend_contract_and_adds_citation_fields(client):
    response = client.post("/retrieve", json={"query": "The shop sent me the wrong item.", "top_k": 3})
    assert response.status_code == 200
    body = response.json()
    backend_view = BackendRetrievalResponse(**body)
    assert backend_view.results[0].doc_name == "POL-09 \u00b7 Damaged, wrong or missing item"
    assert body["mode"] == "hybrid" and body["language_used"] == "en"
    assert 0 <= body["results"][0]["score"] <= 1 and body["results"][0]["raw_score"] == 0.8
    assert body["results"][0]["section"] == "2. Wrong item" and body["results"][0]["chunk_id"].startswith("POL-09")


def test_the_backend_request_with_only_query_and_top_k_is_accepted(client):
    assert client.post("/retrieve", json={"query": "refund", "top_k": 1}).status_code == 200
    assert client.post("/retrieve", json={"query": "refund"}).status_code == 200  # top_k defaults to 3


def test_options(client):
    response = client.post("/retrieve", json={"query": "refund", "mode": "bm25", "language": "fr",
                                              "filters": {"doc_type": ["faq", "policy"]}})
    assert response.status_code == 200 and response.json()["mode"] == "bm25"


@pytest.mark.parametrize("payload", [
    {"query": ""},
    {"query": "x", "top_k": 0},
    {"query": "x", "top_k": 21},
    {"query": "x", "mode": "magic"},
    {"query": "x", "language": "es"},
    {"query": "x", "filters": {"title": "anything"}},
])
def test_invalid_requests_get_422(client, payload):
    assert client.post("/retrieve", json=payload).status_code == 422


def test_index_a_document_with_the_format_the_backend_expects(admin_client):
    headers = {"X-Admin-Key": "secret"}
    first = admin_client.post("/index", json={"doc_name": "zebra.pdf", "text": TEXT}, headers=headers)
    assert first.status_code == 200
    assert first.json()["doc_name"] == "zebra.pdf" and first.json()["chunks_added"] == 2
    assert first.json()["replaced"] is False
    again = admin_client.post("/index", json={"doc_name": "zebra.pdf", "text": TEXT}, headers=headers)
    assert again.json()["replaced"] is True and again.json()["chunks_replaced"] == 2


def test_index_errors(admin_client):
    headers = {"X-Admin-Key": "secret"}
    assert admin_client.post("/index", json={"doc_name": "a.pdf", "text": "too short"}, headers=headers).status_code == 422
    assert admin_client.post("/index", json={"text": TEXT}, headers=headers).status_code == 422
    assert admin_client.post("/index", json={"doc_name": "", "text": TEXT}, headers=headers).status_code == 422


def test_list_and_delete_documents(admin_client):
    headers = {"X-Admin-Key": "secret"}
    admin_client.post("/index", json={"doc_name": "folder/a.pdf", "text": TEXT}, headers=headers)
    assert admin_client.get("/index", headers=headers).json() == [{"doc_name": "folder/a.pdf", "language": "en", "chunks": 2}]
    deleted = admin_client.delete("/index/folder/a.pdf", headers=headers)  # a name with a slash
    assert deleted.status_code == 200 and deleted.json() == {"doc_name": "folder/a.pdf", "chunks_removed": 2}
    assert admin_client.delete("/index/folder/a.pdf", headers=headers).status_code == 404


def test_the_admin_key_protects_only_the_index_routes(admin_client):
    body = {"doc_name": "zebra.pdf", "text": TEXT}
    assert admin_client.post("/index", json=body).status_code == 401
    assert admin_client.post("/index", json=body, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert admin_client.get("/index").status_code == 401
    assert admin_client.delete("/index/zebra.pdf").status_code == 401
    assert admin_client.post("/retrieve", json={"query": "refund"}).status_code == 200  # search stays open


def test_index_routes_answer_501_when_runtime_indexing_is_not_available(client):
    assert client.post("/index", json={"doc_name": "a.pdf", "text": TEXT}).status_code == 501
