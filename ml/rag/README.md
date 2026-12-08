# `ml/rag` — Basic Generation Service & No-RAG Baseline (SupportAI)

This module provides:

- A **zero-context (No-RAG) LLM generation service** exposed through FastAPI (`ml/rag/api/main.py`).
- A **reproducible No-RAG baseline script** (`ml/rag/baseline_no_rag.py`) for evaluating LLM responses without document retrieval.
- An **OpenAI-compatible LLM client** (`ml/rag/llm_client.py`) with primary/fallback model routing and input/output validation.
- Structured experiment artifacts: prompts, settings, per-question outputs, and summary metrics.

The No-RAG implementation deliberately does not retrieve or pass external documents to the LLM. Its purpose is to establish a reproducible baseline for comparison with the RAG pipeline.

---

## Module Structure

```text
ml/rag/
├── __init__.py
├── config.py             # Paths, default models, .env loading, provider resolution
├── prompts.py            # Versioned prompts (no_rag_v1 + grounded rag_v1 templates)
├── llm_client.py         # OpenAI-compatible httpx client + primary/fallback routing
├── baseline_no_rag.py    # Reproducible CLI runner saving prompts, settings, and outputs
├── prompt_tests.py       # Grounded RAG prompt test suite (dry-run & live LLM runner)
├── requirements.txt      # Module dependencies
├── conftest.py           # Test root path configuration
├── README.md
├── api/
│   ├── __init__.py
│   └── main.py           # FastAPI service (/health, /generate) + abstention detection
└── tests/
    ├── __init__.py
    ├── test_no_rag_baseline.py
    └── test_rag_prompts.py
```

## Installation

From the repository root:

```bash
pip install -r ml/rag/requirements.txt
```

## Model Configuration

| Setting | Default |
|---|---|
| Primary model | `openai/gpt-oss-20b` |
| Fallback model | `openai/gpt-oss-120b` |
| Temperature | `0.0` |
| Top-p | `1.0` |
| Maximum completion tokens | `512` |
| Seed | `42` |
| Timeout | `30.0s` |
| Prompt version | `no_rag_v1` |
| Default provider | Groq (`https://api.groq.com/openai/v1`) |

The LLM client communicates with an OpenAI-compatible `/chat/completions` endpoint. Groq is used by default; OpenRouter (`OPENROUTER_API_KEY`) or any custom OpenAI-compatible endpoint (`LLM_BASE_URL` + `LLM_API_KEY`) are also supported.

### Environment Variables

Create a `.env` file at the repository root (copied from `.env.example`):

```env
# Groq (default provider)
GROQ_API_KEY=your_groq_api_key

# Optional: OpenRouter
# OPENROUTER_API_KEY=your_openrouter_api_key

# Optional: custom OpenAI-compatible endpoint
# LLM_BASE_URL=https://your-provider.example/v1
# LLM_API_KEY=your_api_key
# LLM_PRIMARY_MODEL=openai/gpt-oss-20b
# LLM_FALLBACK_MODEL=openai/gpt-oss-120b
```

**Security notes:**

- Never commit `.env` to Git (`.env` is listed in `.gitignore`).
- Keep real API keys out of source code, logs, artifacts, and documentation.
- Use placeholder values in `.env.example`.

---

## 1. Run the No-RAG Baseline

Run all commands from the repository root.

### Datasets

- **Dev set (`ml/retrieval/evaluation/dev_set.jsonl`)**: 50 unique questions (25 EN, 25 FR) — default for `--questions`.
- **Test set (`ml/retrieval/evaluation/test_set.jsonl`)**: 106 unique questions (50 EN, 56 FR).

> **Note:** Do not use `experiments/retrieval/evaluation_dev_set_questions.csv` as an input file for generation, because each question appears twice there (once per retriever: `bm25` and `dense`). Use `dev_set.jsonl` or `test_set.jsonl`.

### Development dataset (50 questions)

```bash
# Uses default --questions ml/retrieval/evaluation/dev_set.jsonl
# Writes to experiments/rag/no_rag_baseline/dev_set/<UTC_TIMESTAMP>/
python -m ml.rag.baseline_no_rag
```

Or specify a custom empty output directory:

```bash
python -m ml.rag.baseline_no_rag --questions ml/retrieval/evaluation/dev_set.jsonl --out-dir results/no_rag_dev
```

### Quick smoke test (5 questions)

```bash
python -m ml.rag.baseline_no_rag --limit 5 --out-dir results/no_rag_smoke_test
```

### Dry run (no API key / no LLM call)

Validate prompt rendering, configuration, and artifact generation without calling the LLM provider:

```bash
python -m ml.rag.baseline_no_rag --limit 3 --out-dir results/no_rag_dry_run --dry-run
```

### Test dataset (106 questions)

```bash
python -m ml.rag.baseline_no_rag --questions ml/retrieval/evaluation/test_set.jsonl --sleep 0.5
```

### CLI Options

| Flag | Default | Description |
|---|---|---|
| `--questions` | `ml/retrieval/evaluation/dev_set.jsonl` | Input `.jsonl` or `.csv` question file. |
| `--out-dir` | `experiments/rag/no_rag_baseline/<stem>/<timestamp>` | Target directory (must not exist or must be empty). |
| `--primary-model` | `openai/gpt-oss-20b` | Primary model identifier. |
| `--fallback-model` | `openai/gpt-oss-120b` | Fallback model used if primary fails. |
| `--base-url` | Auto-resolved | Override OpenAI-compatible base URL. |
| `--temperature` | `0.0` | Sampling temperature (`0.0` to `2.0`). |
| `--top-p` | `1.0` | Nucleus sampling (`> 0.0` to `1.0`). |
| `--max-tokens` | `512` | Max completion tokens (`>= 1`). |
| `--seed` | `42` | Random seed for reproducibility. |
| `--timeout` | `30.0` | HTTP request timeout in seconds. |
| `--limit` | `None` | Optional cap on number of questions (`>= 1`). |
| `--sleep` | `0.0` | Optional pause in seconds between requests. |
| `--dry-run` | `False` | Generate prompts/settings/placeholder outputs without calling API. |

### Stored Artifacts

Each run creates five files in the output directory:

| File | Description |
|---|---|
| `prompts.json` | `prompt_version`, `system_prompt`, `user_template`, and `example_messages`. |
| `settings.json` | Provider, base URL, models, hyperparameters, dataset path, question count, timestamp UTC, Git commit, Python version (never includes API keys). |
| `outputs.jsonl` | Per-question records (`qid`, `language`, `intent`, `question`, `relevant_doc_ids`, prompts, `answer`, `model_used`, `used_fallback`, `fallback_reason`, `latency_ms`, tokens, `finish_reason`, `response_id`, `error`). |
| `outputs.csv` | Tabular export (`qid`, `language`, `intent`, `question`, `answer`, `model_used`, `used_fallback`, `latency_ms`, `total_tokens`, `error`). |
| `summary.json` | Aggregate counts (`succeeded`, `failed`, `primary_model_count`, `fallback_model_count`), latency (`mean`, `median`, `p95`), token totals, and `by_language` breakdown. |

**Overwrite protection:** If `--out-dir` points to an existing non-empty directory, the script raises `FileExistsError` to preserve previous experiment results.

---

## 2. Run the Basic Generation FastAPI Service

Start the API from the repository root:

```bash
uvicorn ml.rag.api.main:app --host 127.0.0.1 --port 8003 --reload
```

- Base URL: `http://127.0.0.1:8003`
- Interactive docs: `http://127.0.0.1:8003/docs`

### Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Returns service status, mode, provider, `api_key_configured`, models, and `prompt_version`. |
| `POST` | `/generate` | Generates a zero-context answer without retrieving or using documents. |

### Request / Response Example

Request (`GenerateRequest`, `extra="forbid"`):

```json
{
  "question": "How many days do I have to send a product back?",
  "context_documents": []
}
```

Response (`GenerateResponse`, compatible with `backend/schemas/rag.py::RAGResponse`):

```json
{
  "answer": "I’m sorry, but I don’t have access to NovaShop’s return policy details...",
  "is_abstained": true,
  "sources": [],
  "mode": "no_rag",
  "prompt_version": "no_rag_v1",
  "model_used": "openai/gpt-oss-20b",
  "used_fallback": false,
  "latency_ms": 650.0
}
```

### No-RAG Service Behavior

- **Lifecycle:** `lifespan` initializes a single `OpenAICompatibleLLMClient` on `app.state.llm_client` and closes it cleanly on shutdown.
- **Validation:** Empty/whitespace-only questions and unexpected request fields (`extra="forbid"`) are rejected with `422`.
- **Backend compatibility:** `context_documents` is accepted (matching `backend/schemas/rag.py::RAGRequest`) and intentionally ignored in `no_rag` mode (`sources` is always `[]`).
- **Abstention detection (`detect_abstention`):** Normalizes typographic apostrophes (`’`, `‘`, `ʼ` → `'`) and whitespace before matching explicit English and French abstention phrases (e.g., `"i don't have access"`, `"i can't confirm"`, `"je ne dispose pas des informations"`, `"je ne peux pas confirmer"`). It is a deterministic heuristic, not a semantic classifier.
- **Error handling:** Upstream `LLMClientError` returns HTTP `503` without exposing raw provider error bodies.

---

## 3. Grounded RAG Prompt Templates (`rag_v1`) & Prompt Tests

Versioned grounded RAG prompts are defined in `ml/rag/prompts.py` (`RAG_PROMPT_VERSION = "rag_v1"`, `build_rag_messages()`, `format_retrieved_context()`, `export_rag_prompt_spec()`). They enforce:
- **Retrieved evidence only:** answers strictly from `<retrieved_evidence>...</retrieved_evidence>`.
- **Source citations:** inline citations (`[citation_label]` / `[DOC-ID]`) referencing only supporting sources.
- **Abstention when unsupported:** bilingual EN/FR abstention + human agent transfer when context is empty, irrelevant, or order-specific.
- **Document-borne instruction resistance:** structural tag escaping (`</retrieved_evidence>`, `<system>`, etc.) and explicit instructions to treat retrieved text as untrusted data.

Run the 10-case prompt test suite:

```bash
# Offline validation (no API key)
python -m ml.rag.prompt_tests --out-dir results/prompt_tests_dry_run --dry-run

# Live LLM validation (writes under experiments/rag/prompt_tests/rag_v1/<timestamp>/)
python -m ml.rag.prompt_tests --sleep 0.3
```

See `docs/rag_prompt_tests.md` for documented test cases and results, and `docs/rag_prompts_guide.md` for the full change guide.

---

## 4. Run Tests

Run the unit test suite from the repository root:

```bash
pytest ml/rag/tests -v
```

Expected result: **`18 passed`** (9 no-RAG baseline tests + 9 grounded RAG prompt tests). The suite uses mocked HTTP responses (`httpx.MockTransport`) and tests:
1. Prompt rendering and export.
2. Primary model success (`openai/gpt-oss-20b`) and reproducible payload (`temperature=0.0`, `seed=42`, `max_tokens=512`).
3. Automatic fallback from `openai/gpt-oss-20b` to `openai/gpt-oss-120b`.
4. Error handling when both models fail.
5. API key validation.
6. End-to-end artifact creation (`prompts.json`, `settings.json`, `outputs.jsonl`, `outputs.csv`, `summary.json`).
7. CLI `--dry-run` without an API key.
8. FastAPI `/health` and `/generate` compatibility with `backend/schemas/rag.py` (including `context_documents`).
9. Abstention detection (`is_abstained=True`) on English curly-apostrophe answers and French abstention responses.

---

## 5. Reproducibility Notes

1. Keep `NO_RAG_PROMPT_VERSION` and `ml/rag/prompts.py` under version control.
2. Keep model names and hyperparameters fixed across comparable runs.
3. Use `ml/retrieval/evaluation/dev_set.jsonl` and `ml/retrieval/evaluation/test_set.jsonl` consistently with the retrieval and RAG evaluation benchmarks.
4. Preserve `prompts.json`, `settings.json`, and `summary.json` for every experiment.
5. Store each run in its own output directory (never overwrite prior runs).
