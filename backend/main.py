import hashlib
import hmac
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import jwt
import psycopg2
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from psycopg2.extras import Json
from pydantic import BaseModel
from services import (
    classify_intent,
    delete_indexed_document,
    generate_rag_answer,
    index_document,
    search_documents,
)

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_JWT_EXPIRY_HOURS = 24


def _get_jwt_secret() -> str:
    return os.getenv("JWT_SECRET", "dev-secret-change-in-production")


def _hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"{salt.hex()}:{digest.hex()}"


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        salt_hex, expected_hex = password_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(actual, expected)


def _create_token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "email": user["email"],
        "role": user["role"],
        "iat": now,
        "exp": now + timedelta(hours=_JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm="HS256")


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for space in ("\u00a0", "\u202f", "\u2009", "\u2007", "\u2008"):
        text = text.replace(space, " ")
    for invisible in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"):
        text = text.replace(invisible, "")
    for ligature, replacement in (("\ufb01", "fi"), ("\ufb02", "fl")):
        text = text.replace(ligature, replacement)
    kept = [char for char in text if char in "\n\t" or ord(char) >= 32]
    text = "".join(kept)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".txt":
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return clean_text(f.read())
    elif ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(file_path)
        pages = []
        for page in reader.pages:
            try:
                t = page.extract_text() or ""
                if t:
                    pages.append(t)
            except Exception:
                continue
        return clean_text("\n\n".join(pages))
    elif ext == ".docx":
        with zipfile.ZipFile(file_path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
        body = root.find(f"{W_NS}body")
        if body is None:
            return ""
        elements = []
        for child in body:
            if child.tag == f"{W_NS}p":
                t = "".join(node.text or "" for node in child.iter(f"{W_NS}t")).strip()
                if t:
                    elements.append(t)
            elif child.tag == f"{W_NS}tbl":
                for row in child.iter(f"{W_NS}tr"):
                    cells = ["".join(node.text or "" for node in cell.iter(f"{W_NS}t")).strip() for cell in row.iter(f"{W_NS}tc")]
                    elements.append(" | ".join(cells))
        return clean_text("\n\n".join(elements))
    return ""


def get_conn():
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg2.connect(url)
    return psycopg2.connect(
        host="localhost",
        port=5433,
        dbname="supportai_db",
        user="postgres",
        password="postgres",
    )


@contextmanager
def get_db(commit: bool = False):
    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor()
        yield cur
        if commit:
            conn.commit()
    finally:
        if cur is not None:
            cur.close()
        conn.close()


def _ensure_schema() -> None:
    with get_db(commit=True) as cur:
        cur.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS intent VARCHAR(50)")
        cur.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS indexed BOOLEAN NOT NULL DEFAULT FALSE")


def _seed_admin_user() -> None:
    admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "")
    if not admin_email or not admin_password:
        return
    password_hash = _hash_password(admin_password)
    with get_db(commit=True) as cur:
        cur.execute("SELECT id FROM users WHERE email = %s", (admin_email,))
        if cur.fetchone() is None:
            cur.execute(
                "INSERT INTO users (name, email, password_hash, role)"
                " VALUES (%s, %s, %s, 'admin') ON CONFLICT (email) DO NOTHING",
                ("Admin", admin_email, password_hash),
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _ensure_schema()
    _seed_admin_user()
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization:
        raise HTTPException(status_code=401, detail="Not authenticated")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = parts[1].strip()
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    with get_db() as cur:
        cur.execute(
            "SELECT id, name, email, role FROM users WHERE id = %s",
            (user_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="User not found")
    return {
        "id": row[0],
        "name": row[1],
        "email": row[2],
        "role": row[3],
    }


def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


@app.get("/health")
def health():
    try:
        with get_db() as cur:
            cur.execute("SELECT 1")
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Database unreachable: {e!s}")


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/auth/register")
def register(req: RegisterRequest):
    name = req.name.strip()
    email = req.email.strip().lower()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Valid email is required")
    if len(req.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    password_hash = _hash_password(req.password)
    with get_db(commit=True) as cur:
        cur.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cur.fetchone() is not None:
            raise HTTPException(status_code=409, detail="Email already registered")
        try:
            cur.execute(
                "INSERT INTO users (name, email, password_hash, role)"
                " VALUES (%s, %s, %s, 'client') RETURNING id, name, email, role",
                (name, email, password_hash),
            )
            row = cur.fetchone()
        except psycopg2.IntegrityError:
            raise HTTPException(status_code=409, detail="Email already registered")

    user = {
        "id": row[0],
        "name": row[1],
        "email": row[2],
        "role": row[3],
    }
    return {"token": _create_token(user), "user": user}


@app.post("/api/auth/login")
def login(req: LoginRequest):
    email = req.email.strip().lower()
    with get_db() as cur:
        cur.execute(
            "SELECT id, name, email, password_hash, role FROM users WHERE email = %s",
            (email,),
        )
        row = cur.fetchone()
    if row is None or not _verify_password(req.password, row[3]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    user = {
        "id": row[0],
        "name": row[1],
        "email": row[2],
        "role": row[4],
    }
    return {"token": _create_token(user), "user": user}


@app.get("/api/auth/me")
def me(current_user: dict = Depends(get_current_user)):
    return current_user


# ---------------------------------------------------------------------------
# Chat and conversation endpoints
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str
    conversation_id: int | None = None


def _generate_chat_reply(
    message: str,
) -> tuple[str, list, str | None, bool]:
    intent = None
    try:
        intent_res = classify_intent(message)
        if isinstance(intent_res, dict) and not intent_res.get("is_fallback"):
            raw_intent = intent_res.get("intent")
            if isinstance(raw_intent, str) and raw_intent.strip():
                intent = raw_intent.strip()[:50]
    except Exception as exc:
        print(f"Warning: intent classification failed ({exc!s}), intent not saved", flush=True)
        intent = None

    try:
        docs = search_documents(message)
    except Exception as exc:
        return (
            f"Unable to retrieve documents from the knowledge base: {exc!s}",
            [],
            intent,
            True,
        )

    rag = generate_rag_answer(message, docs)

    return (
            rag.get("answer", ""),
            rag.get("sources", []),
            intent,
            bool(rag.get("is_abstained", False)),
    )

@app.post("/api/chat")
def chat(req: ChatRequest, current_user: dict = Depends(get_current_user)):
    with get_db(commit=True) as cur:
        if req.conversation_id is not None:
            cur.execute(
                "SELECT id FROM conversations WHERE id = %s AND user_id = %s",
                (req.conversation_id, current_user["id"]),
            )
            if cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            conv_id = req.conversation_id
        else:
            cur.execute(
                "INSERT INTO conversations (user_id, title) VALUES (%s, %s) RETURNING id",
                (current_user["id"], req.message[:40]),
            )
            conv_id = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO messages (conversation_id, role, text, sources)"
            " VALUES (%s, 'user', %s, %s) RETURNING id",
            (conv_id, req.message, Json([])),
        )
        user_msg_id = cur.fetchone()[0]

    answer, sources, intent, is_abstained = _generate_chat_reply(req.message)

    with get_db(commit=True) as cur:
        if intent is not None:
            cur.execute(
                "UPDATE messages SET intent = %s WHERE id = %s",
                (intent, user_msg_id),
            )
        cur.execute(
            "INSERT INTO messages (conversation_id, role, text, sources)"
            " VALUES (%s, 'bot', %s, %s)",
            (conv_id, answer, Json(sources)),
        )

    return {
        "answer": answer,
        "sources": sources,
        "conversation_id": conv_id,
        "is_abstained": is_abstained,
    }


@app.get("/api/conversations")
def list_conversations(current_user: dict = Depends(get_current_user)):
    with get_db() as cur:
        cur.execute(
            "SELECT id, title, created_at FROM conversations"
            " WHERE user_id = %s ORDER BY created_at DESC, id DESC",
            (current_user["id"],),
        )
        rows = cur.fetchall()
    return [
        {
            "id": row[0],
            "title": row[1],
            "created_at": row[2].isoformat() if row[2] else None,
        }
        for row in rows
    ]


@app.get("/api/conversations/{conversation_id}/messages")
def get_conversation_messages(conversation_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as cur:
        cur.execute(
            "SELECT id FROM conversations WHERE id = %s AND user_id = %s",
            (conversation_id, current_user["id"]),
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        cur.execute(
            "SELECT role, text, sources, created_at FROM messages"
            " WHERE conversation_id = %s ORDER BY id ASC",
            (conversation_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "role": row[0],
            "text": row[1],
            "sources": row[2] if row[2] is not None else [],
            "created_at": row[3].isoformat() if row[3] else None,
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Document admin endpoints
# ---------------------------------------------------------------------------

@app.get("/api/admin/stats")
def admin_stats(current_user: dict = Depends(require_admin)):
    with get_db() as cur:
        cur.execute(
            "SELECT intent, COUNT(*) AS cnt"
            " FROM messages"
            " WHERE role = 'user' AND intent IS NOT NULL"
            " GROUP BY intent"
            " ORDER BY cnt DESC, intent ASC"
        )
        rows = cur.fetchall()
    total = sum(row[1] for row in rows)
    intents = [
        {
            "intent": row[0],
            "count": row[1],
            "percentage": round(row[1] * 100.0 / total, 1),
        }
        for row in rows
    ]
    return {"total": total, "intents": intents}


@app.get("/api/admin/documents")
def list_documents(current_user: dict = Depends(require_admin)):
    with get_db() as cur:
        cur.execute(
            "SELECT id, title, uploaded_at, COALESCE(LENGTH(content), 0), indexed"
            " FROM documents ORDER BY uploaded_at DESC, id DESC"
        )
        rows = cur.fetchall()
    return [
        {
            "id": row[0],
            "title": row[1],
            "uploaded_at": row[2].isoformat() if row[2] else None,
            "text_length": row[3],
            "indexed": bool(row[4]),
        }
        for row in rows
    ]


@app.delete("/api/admin/documents/{doc_id}")
def delete_document(doc_id: int, current_user: dict = Depends(require_admin)):
    with get_db(commit=True) as cur:
        cur.execute(
            "DELETE FROM documents WHERE id = %s RETURNING title",
            (doc_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    title = row[0]
    delete_indexed_document(title)
    return {"deleted": True, "title": title}


@app.post("/api/admin/upload")
def upload(file: UploadFile = File(...), current_user: dict = Depends(require_admin)):
    name = os.path.basename(file.filename or "")
    ext = os.path.splitext(name)[1].lower()
    if ext not in {".pdf", ".txt", ".docx"}:
        raise HTTPException(400, "Only PDF, TXT, DOCX allowed")

    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    try:
        shutil.copyfileobj(file.file, tmp)
        tmp.close()
        content = extract_text(tmp.name)
    finally:
        if os.path.exists(tmp.name):
            try:
                os.remove(tmp.name)
            except OSError:
                pass

    with get_db(commit=True) as cur:
        cur.execute(
            "SELECT id FROM documents WHERE title = %s ORDER BY id DESC LIMIT 1",
            (name,),
        )
        existing = cur.fetchone()
        if existing is not None:
            doc_id = existing[0]
            cur.execute(
                "UPDATE documents SET content = %s, chunks_count = 0, indexed = FALSE,"
                " uploaded_at = NOW() WHERE id = %s",
                (content, doc_id),
            )
        else:
            cur.execute(
                "INSERT INTO documents (title, content, chunks_count, indexed)"
                " VALUES (%s, %s, 0, FALSE) RETURNING id",
                (name, content),
            )
            doc_id = cur.fetchone()[0]

    chunks_count = 0
    indexed = False
    if content:
        idx_res = index_document(name, content)
        if isinstance(idx_res, dict):
            chunks_count = int(idx_res.get("chunks_added", 0) or 0)
            indexed = True
            with get_db(commit=True) as cur:
                cur.execute(
                    "UPDATE documents SET chunks_count = %s, indexed = TRUE WHERE id = %s",
                    (chunks_count, doc_id),
                )

    return {
        "document_id": doc_id,
        "title": name,
        "chunks_count": chunks_count,
        "indexed": indexed,
    }
