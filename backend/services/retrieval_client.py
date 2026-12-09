"""Client for external Retrieval service (BM25 / vector search) with local fallback."""
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

from schemas.retrieval import RetrievalRequest, RetrievalResponse

logger = logging.getLogger(__name__)
TIMEOUT_SECONDS = 3.0
DEFAULT_RETRIEVAL_BASE_URL = "http://retrieval:8000"


def _fallback_retrieve(query: str) -> list[dict]:
    if "return" in query.lower():
        return [{
            "doc_name": "return_policy.pdf",
            "snippet": "Returns are accepted within 14 days of delivery.",
            "score": 0.89,
        }]
    return []


def retrieve_documents(query: str, top_k: int = 3) -> list[dict]:
    """Retrieve relevant documents via external retrieval service or fallback."""
    service_url = os.getenv("RETRIEVAL_SERVICE_URL", "").strip()
    if not service_url:
        return _fallback_retrieve(query)

    try:
        req_obj = RetrievalRequest(query=query, top_k=top_k)
        data = json.dumps(req_obj.model_dump()).encode("utf-8")
        req = urllib.request.Request(
            service_url,
            data=data,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            parsed = RetrievalResponse(**raw)
            return [doc.model_dump() for doc in parsed.results]
    except Exception as exc:
        logger.warning("Retrieval service call to %s failed (%s), using fallback", service_url, exc)
        return _fallback_retrieve(query)


def _retrieval_admin_request(
    method: str,
    path: str,
    timeout: float,
    payload: dict | None = None,
    action: str = "request",
) -> dict | None:
    base_url = os.getenv("RETRIEVAL_BASE_URL", DEFAULT_RETRIEVAL_BASE_URL).strip().rstrip("/")
    if not base_url:
        base_url = DEFAULT_RETRIEVAL_BASE_URL

    headers = {"Accept": "application/json"}
    admin_key = os.getenv("RETRIEVAL_ADMIN_KEY", "").strip()
    if admin_key:
        headers["X-Admin-Key"] = admin_key

    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    try:
        req = urllib.request.Request(
            f"{base_url}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            return raw if isinstance(raw, dict) else None
    except Exception as exc:
        print(f"Warning: retrieval {action} failed ({exc!s})", flush=True)
        return None


def index_document(name: str, text: str) -> dict | None:
    """Index an uploaded document on the retrieval service (best effort, never raises)."""
    return _retrieval_admin_request(
        method="POST",
        path="/index",
        timeout=60.0,
        payload={"doc_name": name, "text": text, "language": "auto"},
        action=f"index for {name!r}",
    )


def delete_indexed_document(name: str) -> dict | None:
    """Remove an uploaded document from the retrieval index (best effort, never raises)."""
    encoded_name = urllib.parse.quote(name, safe="")
    return _retrieval_admin_request(
        method="DELETE",
        path=f"/index/{encoded_name}",
        timeout=15.0,
        action=f"delete for {name!r}",
    )
