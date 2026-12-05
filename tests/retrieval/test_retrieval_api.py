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


@pytest.fixture
def client():
    service = RetrievalService({m: FakeRetriever() for m in ("hybrid", "dense", "bm25")}, "hybrid",
                               info={"chunks": 750})
    with TestClient(create_app(service)) as test_client:  # the "with" runs the start-up
        yield test_client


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
