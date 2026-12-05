# Retrieval API

The retrieval service answers one question: given a customer question, which chunks of the NovaShop
knowledge base are the best sources? It is called by the backend and by the RAG module. It never
returns private customer data: the index only holds the knowledge base.

## Run it

From the repository root, with the virtual environment active and the index built
(`python -m ml.retrieval.build_index`):

```
uvicorn ml.retrieval.api:app --port 8003
```

Start-up loads the corpus, the BM25 index, the embedding model and the vector index (about 15 to 20 s),
then runs one French and one English search per mode as a warm-up. Requests are served once everything
is ready, so no request pays for loading.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RETRIEVAL_MODE` | `hybrid` | mode used when a request does not choose one |
| `RETRIEVAL_CHROMA_PATH` | `ml/retrieval/.chroma` | folder of the vector index |
| `RETRIEVAL_CHUNKING` | `section` | how chunks are cut; must match the index |

## `POST /retrieve`

Request (only `query` is required; the backend sends `query` and `top_k`):

```json
{
  "query": "How can I return my headphones?",
  "top_k": 3,
  "language": "auto",
  "mode": "hybrid",
  "filters": {"doc_type": ["faq", "policy"]}
}
```

| Field | Values | Notes |
| --- | --- | --- |
| `query` | 1 to 1000 characters | French or English |
| `top_k` | 1 to 20, default 3 | number of chunks returned |
| `language` | `auto`, `fr`, `en` | `auto` detects the language of the question. Search is done inside that language only |
| `mode` | `hybrid`, `dense`, `bm25` | default: `RETRIEVAL_MODE` |
| `filters` | `doc_type`, `category`, `doc_id`, `format` | a value or a list of values |

Response:

```json
{
  "query": "How can I return my headphones?",
  "mode": "hybrid",
  "language_used": "en",
  "latency_ms": 231.4,
  "results": [
    {
      "doc_name": "PRO-02 · How to return a product, step by step",
      "snippet": "2. Opening the request ...",
      "score": 0.0488,
      "rank": 1,
      "chunk_id": "PRO-02:en:docx:s2:c1",
      "doc_id": "PRO-02",
      "title": "How to return a product, step by step",
      "section": "2. Opening the request",
      "page": null,
      "language": "en",
      "doc_type": "procedure"
    }
  ]
}
```

- **Backend contract.** `doc_name`, `snippet` and `score` are the fields of
  `backend/schemas/retrieval.py`; the other fields are additions and are ignored by the current
  backend. `tests/retrieval/test_retrieval_api.py` contains a copy of that contract and fails if it breaks.
- **For the RAG module.** Use `snippet` (the full text of the chunk) as context. Cite with
  `doc_name`, `section` (DOCX and PDF documents) or the question (FAQ), and `page` when present.
- **Scores.** They depend on the mode (BM25 about 4 to 16, dense cosine about 0.78 to 0.88, hybrid
  about 0.01 to 0.05). Rely on `rank`, never on a score threshold.
- **Errors.** An invalid body, an unknown mode, language or filter field gives HTTP 422 with an
  explanation. A question with no match gives an empty `results` list.

## `GET /health`

```json
{"status": "ok", "default_mode": "hybrid", "modes": ["bm25", "dense", "hybrid"],
 "chunks": 730, "chunking": "section", "embedding_model": "e5-base"}
```

## Speed

One search at a time, on a laptop CPU: BM25 a few ms, dense about 200 to 400 ms, hybrid about
250 to 400 ms (embedding the question is most of it; it varies with the load of the machine).
The backend waits 3 s at most.

## Docker

The build context is the repository root (the service needs `data/` and `ml/retrieval/`):

```
docker build -f ml/retrieval/Dockerfile -t supportai-retrieval .
docker run --rm -p 8003:8000 supportai-retrieval
```

The image downloads the embedding model (about 1.1 GB) and builds the vector index at build time,
like the NLP service trains its model. The running container is offline and needs about 2 GB of RAM.
For `docker-compose.yml`, add this service next to `nlp`, and give the backend its address:

```yaml
  retrieval:
    build:
      context: .
      dockerfile: ml/retrieval/Dockerfile
    container_name: supportai_retrieval
    restart: always
    ports:
      - "${RETRIEVAL_PORT:-8003}:8000"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 60s
    networks:
      - supportai_network
```

```yaml
      RETRIEVAL_SERVICE_URL: ${RETRIEVAL_SERVICE_URL:-http://retrieval:8000/retrieve}
```

## Calling it from Python

```python
import json, urllib.request

request = urllib.request.Request(
    "http://localhost:8003/retrieve",
    data=json.dumps({"query": "Comment suivre ma commande ?", "top_k": 3}).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=3) as response:
    for hit in json.loads(response.read())["results"]:
        print(hit["rank"], hit["doc_name"], hit["section"])
```
