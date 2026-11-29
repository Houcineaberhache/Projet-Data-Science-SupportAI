# Retrieval schema and API contract (v0.1)

> ClickUp task: *Design chunk and vector metadata schema*.
> Status: **proposed**, to be reviewed by Data Engineering, RAG and Full-Stack.

## 1. Scope and source

- Index only the 74 documents with `index_in_rag = yes` in `data/source_manifest.csv`.
  The 7 `external_reference` rows are never indexed.
- Chunks are built from `data/processed/extracted/documents.jsonl` (one record per
  PDF page, DOCX section or FAQ pair), joined to `data/source_manifest.csv` on
  `(doc_id, language)`.
- Records with `needs_ocr = true` are skipped and counted in the build report.
- Open question: raw Markdown vs extracted JSONL as the chunk source. Start with the
  JSONL (the official hand-off) and compare both in the chunking experiments.

## 2. Chunk schema

| Field | Type | Origin | Purpose |
| --- | --- | --- | --- |
| `chunk_id` | str | `record_id` + `:c{n}` | Unique id in BM25 and ChromaDB |
| `doc_id` | str | extraction record | Same in FR and EN: acts as the translation group |
| `language` | `fr` / `en` | extraction record | Language filter |
| `chunk_index` | int >= 1 | chunker | 1 when the extraction unit is kept whole |
| `title` | str | extraction record | Citation |
| `section` | str / null | extraction record | Citation (DOCX) |
| `page` | int / null | extraction record | Citation (PDF) |
| `unit_type` | `page` / `section` / `qa_pair` | extraction record | Granularity |
| `unit_id` | str | extraction record | `p1`, `s3`, `FAQ-01-Q01` |
| `format` | str | extraction record | Source format |
| `source_path` | str | extraction record | Traceability |
| `doc_type` | str | manifest | Filter (policy, faq...) |
| `category` | str | extraction record | Filter |
| `chunking_profile` | str | manifest | Expected chunking strategy |
| `version`, `effective_date` | str | manifest | Freshness |
| `text` | str | extraction record (cleaned) | Content indexed by BM25 and embedded |
| `word_count` | int | computed | Analysis |

Reference implementation: `ml/retrieval/models.py`.

## 3. Identifiers and language rules

- `chunk_id = {doc_id}:{language}:{format}:{unit_id}:c{chunk_index}`,
  for example `CAT-01:en:docx:s1:c1` or `FAQ-01:en:json:FAQ-01-Q01:c1`.
  It extends the existing `record_id`.
- `doc_id` is identical in both languages, so it is the translation group.
- **Evaluation relevance is defined at `doc_id` level.** Retrieving the FR or the EN
  version of the right document counts as a hit.
- Stricter chunk-level relevance is possible only where units align across languages
  (DOCX sections, FAQ items). PDF pages are not guaranteed to align.
- At query time the language is detected from the query (`language: "auto"`) and used
  as a filter, so FR and EN twins never compete for the same Top-K slots.

## 4. Chunk text preparation

- Read every file as UTF-8. Normalize Unicode to NFC.
- Remove boilerplate from the first unit of each document (reference/version line and the
  fictional-company disclaimer), pending confirmation by Data Engineering.
- FAQ pairs are indexed as question followed by answer. Tables are kept as text.

## 5. ChromaDB constraints

- One collection, `novashop_kb`, cosine distance, ids = `chunk_id`.
- Metadata must be flat (str, int, float, bool). `None` fields are dropped.
  Depending on the Chroma version, lists and nulls may be rejected.
- The index never contains customer or order data.
- The index folder is rebuilt by script and is not committed.

## 6. API contract (v1, backward compatible)

`POST /retrieve`

The existing client (`backend/services/retrieval_client.py`) sends only
`query` and `top_k`, and reads `results[].doc_name`, `snippet`, `score`.
All new fields are optional, so the current backend keeps working.

Request:

```json
{
  "query": "Comment retourner mes écouteurs ?",
  "top_k": 3,
  "language": "auto",
  "mode": "hybrid",
  "filters": {"doc_type": ["policy", "faq"]}
}
```

Response:

```json
{
  "query": "Comment retourner mes écouteurs ?",
  "language_used": "fr",
  "mode": "hybrid",
  "results": [
    {
      "doc_name": "POL-01 · Politique de retours",
      "snippet": "...",
      "score": 0.83,
      "rank": 1,
      "chunk_id": "POL-01:fr:pdf:p1:c1",
      "doc_id": "POL-01",
      "title": "Politique de retours",
      "section": null,
      "page": 1,
      "language": "fr",
      "doc_type": "policy"
    }
  ]
}
```

Notes:
- Scores of BM25, dense and hybrid (RRF) are on different scales. Consumers should rely
  on `rank`, not on score thresholds.
- The backend calls the service with a 3 second timeout. Models and indexes are loaded
  at startup, never per request.

## 7. Open questions

1. Data Engineering: is `documents.jsonl` the intended source for indexing?
2. Data Engineering: the French boilerplate line also appears in the first unit of
   English documents. Intentional?
3. Full-Stack / RAG: can `backend/schemas/retrieval.py` get the optional fields above,
   and what should `doc_name` contain?
4. Data Engineering: `docs/data_schema.md` documents `unit_type = qa` and unit ids like `q7`,
   but `documents.jsonl` contains `qa_pair` and ids like `FAQ-01-Q01`. Which one is
   the reference? (The loader accepts both `qa` and `qa_pair`.)
