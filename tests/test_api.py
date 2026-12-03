import os
import uuid

import pytest
import requests

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@supportai.local")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin1234")


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register_client(name: str = "Test Client") -> tuple[str, dict]:
    email = f"client_{uuid.uuid4().hex}@example.com"
    resp = requests.post(
        f"{BACKEND_URL}/api/auth/register",
        json={"name": name, "email": email, "password": "password123"},
    )
    assert resp.status_code == 200
    data = resp.json()
    return data["token"], data["user"]


@pytest.fixture(scope="module")
def client_token() -> str:
    token, _ = _register_client("Chat Test Client")
    return token


@pytest.fixture(scope="module")
def admin_token() -> str:
    resp = requests.post(
        f"{BACKEND_URL}/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert resp.status_code == 200
    return resp.json()["token"]


def test_health():
    """1. GET /health returns ok."""
    resp = requests.get(f"{BACKEND_URL}/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("status") == "ok"


def test_get_order_found():
    """2. GET /api/orders/ORD001 returns 200 with order_id, status, estimated_delivery."""
    resp = requests.get(f"{BACKEND_URL}/api/orders/ORD001")
    assert resp.status_code == 200
    data = resp.json()
    assert "order_id" in data
    assert "status" in data
    assert "estimated_delivery" in data
    assert data["order_id"] == "ORD001"


def test_get_order_not_found():
    """3. GET /api/orders/ORD999 returns 404 with not found detail."""
    resp = requests.get(f"{BACKEND_URL}/api/orders/ORD999")
    assert resp.status_code == 404
    data = resp.json()
    assert "detail" in data
    assert "not found" in data["detail"].lower()


def test_chat_without_token_returns_401():
    """POST /api/chat without a token returns 401."""
    resp = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": "Can I return my product?"},
    )
    assert resp.status_code == 401


def test_chat_order_tracking_with_id(client_token: str):
    """4. POST /api/chat with 'Where is my order ORD001?' returns the order status in the answer."""
    order_resp = requests.get(f"{BACKEND_URL}/api/orders/ORD001")
    assert order_resp.status_code == 200
    order_status = order_resp.json()["status"]

    chat_resp = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": "Where is my order ORD001?"},
        headers=_auth_headers(client_token),
    )
    assert chat_resp.status_code == 200
    data = chat_resp.json()
    assert "answer" in data
    assert order_status.lower() in data["answer"].lower()
    assert "sources" in data
    assert isinstance(data.get("conversation_id"), int)


def test_chat_order_tracking_without_id(client_token: str):
    """5. POST /api/chat with 'Where is my order?' asks for an order ID."""
    resp = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": "Where is my order?"},
        headers=_auth_headers(client_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "answer" in data
    assert "order id" in data["answer"].lower()
    assert isinstance(data.get("conversation_id"), int)


def test_chat_policy_question(client_token: str):
    """6. POST /api/chat with a policy question returns answer and sources (with doc_name, snippet, score)."""
    resp = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": "Can I return my product?"},
        headers=_auth_headers(client_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "answer" in data
    assert isinstance(data["answer"], str)
    assert len(data["answer"].strip()) > 0

    assert "sources" in data
    assert isinstance(data["sources"], list)
    for source in data["sources"]:
        assert "doc_name" in source
        assert "snippet" in source
        assert "score" in source
    assert isinstance(data.get("conversation_id"), int)


def test_admin_upload_txt(admin_token: str):
    """7. POST /api/admin/upload with admin token and a small .txt file succeeds and returns document_id."""
    files = {
        "file": ("test_doc.txt", b"This is a small test document content.", "text/plain")
    }
    resp = requests.post(
        f"{BACKEND_URL}/api/admin/upload",
        files=files,
        headers=_auth_headers(admin_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "document_id" in data
    assert data.get("title") == "test_doc.txt"


def test_admin_upload_unsupported_type(admin_token: str):
    """Upload route rejects unsupported file types with 400."""
    files = {
        "file": ("test_image.png", b"\x89PNG\r\n\x1a\nfakeimage", "image/png")
    }
    resp = requests.post(
        f"{BACKEND_URL}/api/admin/upload",
        files=files,
        headers=_auth_headers(admin_token),
    )
    assert resp.status_code == 400
    data = resp.json()
    assert "detail" in data
    assert "Only PDF, TXT, DOCX allowed" in data["detail"]


def test_admin_upload_client_forbidden(client_token: str):
    """POST /api/admin/upload with a client token returns 403."""
    files = {
        "file": ("client_doc.txt", b"Unauthorized upload attempt.", "text/plain")
    }
    resp = requests.post(
        f"{BACKEND_URL}/api/admin/upload",
        files=files,
        headers=_auth_headers(client_token),
    )
    assert resp.status_code == 403


def test_admin_upload_without_token_returns_401():
    """POST /api/admin/upload without a token returns 401."""
    files = {
        "file": ("anon_doc.txt", b"Unauthenticated upload attempt.", "text/plain")
    }
    resp = requests.post(f"{BACKEND_URL}/api/admin/upload", files=files)
    assert resp.status_code == 401


def test_conversations_messages_order_and_user_isolation():
    """Two chats in one conversation appear in order, and another user gets 404."""
    user1_token, _ = _register_client("User One")
    user2_token, _ = _register_client("User Two")

    msg1 = "Can I return my product?"
    msg2 = "Where is my order ORD001?"

    r1 = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": msg1},
        headers=_auth_headers(user1_token),
    )
    assert r1.status_code == 200
    conv_id = r1.json()["conversation_id"]

    r2 = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": msg2, "conversation_id": conv_id},
        headers=_auth_headers(user1_token),
    )
    assert r2.status_code == 200
    assert r2.json()["conversation_id"] == conv_id

    convs_resp = requests.get(
        f"{BACKEND_URL}/api/conversations",
        headers=_auth_headers(user1_token),
    )
    assert convs_resp.status_code == 200
    convs = convs_resp.json()
    assert any(c["id"] == conv_id and c["title"] == msg1[:40] for c in convs)

    msgs_resp = requests.get(
        f"{BACKEND_URL}/api/conversations/{conv_id}/messages",
        headers=_auth_headers(user1_token),
    )
    assert msgs_resp.status_code == 200
    msgs = msgs_resp.json()
    assert len(msgs) == 4
    assert [m["role"] for m in msgs] == ["user", "bot", "user", "bot"]
    assert msgs[0]["text"] == msg1
    assert msgs[2]["text"] == msg2
    for m in msgs:
        assert "sources" in m
        assert "created_at" in m

    other_msgs_resp = requests.get(
        f"{BACKEND_URL}/api/conversations/{conv_id}/messages",
        headers=_auth_headers(user2_token),
    )
    assert other_msgs_resp.status_code == 404

    other_chat_resp = requests.post(
        f"{BACKEND_URL}/api/chat",
        json={"message": "Trying to hijack", "conversation_id": conv_id},
        headers=_auth_headers(user2_token),
    )
    assert other_chat_resp.status_code == 404
