import json
import os
import urllib.request
import psycopg2
from starlette.requests import Request
from starlette.responses import JSONResponse

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except (ImportError, ModuleNotFoundError):
    from mcp.server.fastmcp import FastMCP

mcp = FastMCP("supportai-mcp")


def get_conn():
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg2.connect(url)
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5433")),
        dbname=os.getenv("POSTGRES_DB", "supportai_db"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", "postgres"),
    )


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@mcp.tool()
def search_documents(query: str) -> list[dict]:
    """Search documents via RETRIEVAL_SERVICE_URL when set, falling back to PostgreSQL ILIKE search."""
    retrieval_url = os.getenv("RETRIEVAL_SERVICE_URL", "").strip()
    if retrieval_url:
        try:
            body = json.dumps({"query": query, "top_k": 3}).encode("utf-8")
            req = urllib.request.Request(
                retrieval_url,
                data=body,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise ValueError("Missing 'results' list in retrieval response")
            results = []

            for item in payload["results"]:
                if not isinstance(item, dict):
                     continue

                if not item.get("doc_name") or item.get("snippet") is None:
                     continue

    # Preserve all metadata returned by Retrieval.
                result = dict(item)

                # Normalize the fields required by the RAG pipeline.
                result["doc_name"] = str(item["doc_name"])
                result["snippet"] = str(item["snippet"])

                # Keep compatibility with consumers expecting "score".
                if "score" not in result and "similarity" in result:
                    result["score"] = result["similarity"]

                results.append(result)

            return results
        except Exception as exc:
            print(f"Warning: retrieval service call failed ({exc!s}), falling back to PostgreSQL", flush=True)

    conn = get_conn()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT title, content FROM documents WHERE content ILIKE %s LIMIT 3",
            (f"%{query}%",),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    results = []
    for title, content in rows:
        text = content or ""
        idx = text.lower().find(query.lower())
        if idx != -1:
            start = max(0, idx - 100)
            end = min(len(text), idx + len(query) + 200)
            snippet = text[start:end].strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(text):
                snippet = snippet + "..."
        else:
            snippet = text[:300].strip()
        # score is a placeholder until the retrieval service is connected.
        results.append({"doc_name": title, "snippet": snippet or text, "score": 1.0})
    return results


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)
