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
      "score": 0.75,
      "raw_score": 0.0492,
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
- **Scores.** `score` is a number between 0 and 1 for display. `raw_score` is what the retriever computed
  (it depends on the mode). How `score` is computed:
  - `hybrid` (default): `raw_score / (sum of the weights / (k + 1))`. The divisor is the score of a chunk
    ranked first by both retrievers (4/61 = 0.0656 with weights 3 and 1 and k = 60), so a chunk ranked first
    by both gets 1.0, a chunk ranked first by dense search only gets about 0.75, one found only by BM25 about 0.25.
  - `dense`: the cosine similarity itself (already between 0 and 1).
  - `bm25`: `raw_score / (raw_score + 8)` (a raw score of 8 shows as 0.5; display scaling only).

  It is **not a probability**: it tells how strongly the retrievers rank a chunk, not how likely it is to hold the
  answer. Do not show it as "x% match" without saying so, do not put a threshold on it, and prefer `rank`.
  Min-max scaling per query is not used: it would always give 1.0 to the first result and 0.0 to the last, even
  when none is relevant.
- **Errors.** An invalid body, an unknown mode, language or filter field gives HTTP 422 with an
  explanation. A question with no match gives an empty `results` list.

## `GET /health`

```json
{"status": "ok", "default_mode": "hybrid", "modes": ["bm25", "dense", "hybrid"],
 "chunks": 730, "chunking": "section", "embedding_model": "e5-base",
 "uploads": {"documents": 0, "chunks": 0}}
```

## Documents uploaded at run time

The corpus is built into the image. Documents added later (for example uploaded from the admin dashboard) are
indexed with these routes. They are searched by `/retrieve` together with the corpus, in the same format
(`doc_type` is `upload`, `doc_name` is the name that was sent).

`POST /index`

```json
{"doc_name": "garantie_2027.pdf", "text": "full text of the document ...", "language": "auto"}
```

```json
{"doc_name": "garantie_2027.pdf", "chunks_added": 12, "chunks_replaced": 0, "replaced": false, "language": "fr"}
```

- `doc_name`: 1 to 200 characters, case-sensitive, the identity of the document. **Sending the same name again
  replaces the previous version** (`replaced: true`, no duplicate).
- `text`: at least 5 words, at most 500 000 characters. The text is cut into chunks of about 180 words along its
  paragraphs (or its numbered headings, if it has some).
- `language`: `auto` (default) detects French or English; a document in another language is refused with a 422 (send
  `fr` or `en` to force it). One language per document: for a bilingual document send two documents. **A question is
  only searched in its own language**, so a French question will not find an English document.
- The call returns when the document is searchable. Indexing takes about 2 seconds per 1 000 words on a laptop CPU
  (a 10-page PDF: about 10 s). Searches keep working meanwhile, a little slower. Call it from a background task.

`GET /index` lists the uploaded documents: `[{"doc_name": "...", "language": "fr", "chunks": 12}]`.

`DELETE /index/{doc_name}` removes a document: `{"doc_name": "...", "chunks_removed": 12}`, or 404 if it does not exist.
For a name with a slash or a space, URL-encode it.

- **Persistence.** Uploaded documents (text and vectors) are stored in `RETRIEVAL_UPLOADS_PATH` (default
  `ml/retrieval/.uploads`, `/data/uploads` in Docker). They survive a restart of the service. In Docker they only survive
  the removal or rebuild of the container if `/data/uploads` is a volume (see below).
- **Protection.** If `RETRIEVAL_ADMIN_KEY` is set, the three `/index` routes need the header `X-Admin-Key: <key>` (401
  otherwise). `/retrieve` stays open. Do not publish the port of the service outside the Docker network without a key.
- **Quality.** The retrieval quality of uploaded documents has not been evaluated; the evaluation numbers concern the
  NovaShop corpus only.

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
    environment:
      RETRIEVAL_ADMIN_KEY: ${RETRIEVAL_ADMIN_KEY:-}
    ports:
      - "${RETRIEVAL_PORT:-8003}:8000"
    volumes:
      - retrieval_uploads:/data/uploads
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

and declare the volume at the bottom of the file:

```yaml
volumes:
  retrieval_uploads:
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
