# `ml/rag` — End-to-End RAG & No-RAG Generation Service (SupportAI)

## Overview

The `ml/rag` module provides an end-to-end generation service for SupportAI, supporting both retrieval-augmented generation (RAG) and zero-context (No-RAG) generation.

Its main responsibilities are:

- **End-to-end RAG generation:** Connects document retrieval (`ml/retrieval`) to context assembly, grounded LLM generation, citation handling, and abstention.
- **No-RAG generation:** Provides a zero-context LLM generation endpoint and a reproducible baseline for comparison against RAG.
- **LLM integration:** Uses an OpenAI-compatible client with primary/fallback model routing.
- **Prompt management:** Provides versioned prompts for grounded RAG and No-RAG generation.
- **Evaluation and reproducibility:** Provides CLI tools for sample queries, prompt validation, and experiment artifact generation.

The module exposes two FastAPI generation endpoints:

- `POST /rag`: retrieves relevant documents and generates a grounded answer.
- `POST /generate`: generates an answer without document retrieval.

---

## Module Structure

```text
ml/rag/
├── __init__.py
├── config.py             # Configuration, paths, provider resolution and defaults
├── prompts.py            # Versioned RAG and No-RAG prompt templates
├── llm_client.py         # OpenAI-compatible HTTP client and model fallback
├── retriever_client.py   # HTTP and in-process retrieval clients
├── pipeline.py           # Context assembly, citations, abstention and RAG pipeline
├── baseline_no_rag.py    # Reproducible No-RAG baseline runner
├── prompt_tests.py       # Grounded RAG prompt validation CLI
├── rag_runner.py         # End-to-end RAG sample query runner
├── Dockerfile            # RAG FastAPI service container
├── requirements.txt      # Module dependencies
├── conftest.py           # Test configuration
├── README.md
├── api/
│   ├── __init__.py
│   └── main.py           # FastAPI endpoints: /health, /generate and /rag
└── tests/
    ├── __init__.py
    ├── test_no_rag_baseline.py
    ├── test_rag_prompt.py
    └── test_rag_service.py
```

---

## Installation

From the repository root:

```bash
pip install -r ml/rag/requirements.txt
```

---

## 1. LLM Configuration

The LLM client communicates with an OpenAI-compatible `/chat/completions` endpoint.

Groq is the default provider. OpenRouter and custom OpenAI-compatible endpoints are also supported through configuration.

### Model configuration

| Setting | Default |
|---|---|
| Primary model | `openai/gpt-oss-20b` |
| Fallback model | `openai/gpt-oss-120b` |
| Temperature | `0.0` |
| Top-p | `1.0` |
| Maximum completion tokens | `512` |
| Seed | `42` |
| Timeout | `30.0s` |
| No-RAG prompt version | `no_rag_v1` |
| Grounded RAG prompt version | `rag_v2` |
| Default provider | Groq |
| Default provider URL | `https://api.groq.com/openai/v1` |
| Minimum retrieval similarity | `0.80` |

The completion-token limit is configurable. It should be validated against the response length required by the application to avoid truncated answers.

### Environment variables

Create a `.env` file at the repository root, using `.env.example` as a template.

```env
# Groq (default provider)
GROQ_API_KEY=your_groq_api_key

# Optional: OpenRouter
# OPENROUTER_API_KEY=your_openrouter_api_key

# Optional: custom OpenAI-compatible endpoint
# LLM_BASE_URL=https://your-provider.example/v1
# LLM_API_KEY=your_api_key

# Optional: model overrides
# LLM_PRIMARY_MODEL=openai/gpt-oss-20b
# LLM_FALLBACK_MODEL=openai/gpt-oss-120b
```

### Security requirements

- Never commit `.env` files or real API keys to Git.
- Never hardcode provider credentials in source code.
- Never include API keys in experiment artifacts, logs, or documentation.
- Use placeholder values in `.env.example`.

---

## 2. No-RAG Baseline

The No-RAG baseline generates answers without retrieving documents.

It provides a reproducible reference for evaluating the impact of retrieval and grounding.

### Datasets

Two evaluation datasets are available:

| Dataset | Questions | Languages |
|---|---:|---|
| `ml/retrieval/evaluation/dev_set.jsonl` | 50 | 25 EN, 25 FR |
| `ml/retrieval/evaluation/test_set.jsonl` | 106 | 50 EN, 56 FR |

Use these JSONL files as generation inputs.

Do not use `experiments/retrieval/evaluation_dev_set_questions.csv` as a generation input because questions are duplicated across retriever configurations.

### Development dataset

Run the default baseline:

```bash
python -m ml.rag.baseline_no_rag
```

The default input is:

```text
ml/retrieval/evaluation/dev_set.jsonl
```

The output is saved under:

```text
experiments/rag/no_rag_baseline/dev_set/<UTC_TIMESTAMP>/
```

### Quick smoke test

```bash
python -m ml.rag.baseline_no_rag --limit 5 --out-dir results/no_rag_smoke_test
```

### Dry run

Validate prompt rendering, configuration, and artifact generation without calling the LLM provider:

```bash
python -m ml.rag.baseline_no_rag --limit 3 --out-dir results/no_rag_dry_run --dry-run
```

### Test dataset

```bash
python -m ml.rag.baseline_no_rag --questions ml/retrieval/evaluation/test_set.jsonl --sleep 0.5
```

### CLI options

| Flag | Description |
|---|---|
| `--questions` | Input `.jsonl` or `.csv` question file |
| `--out-dir` | Output directory |
| `--primary-model` | Primary model identifier |
| `--fallback-model` | Fallback model identifier |
| `--base-url` | Override the resolved provider URL |
| `--temperature` | Sampling temperature |
| `--top-p` | Nucleus sampling parameter |
| `--max-tokens` | Maximum completion tokens |
| `--seed` | Random seed |
| `--timeout` | HTTP request timeout |
| `--limit` | Optional maximum number of questions |
| `--sleep` | Optional delay between requests |
| `--dry-run` | Run without calling the LLM API |

### Generated artifacts

Each experiment produces the following files:

| File | Description |
|---|---|
| `prompts.json` | Prompt version, system prompt, user template, and example messages |
| `settings.json` | Provider, model configuration, hyperparameters, dataset, timestamp, Git commit, and Python version |
| `outputs.jsonl` | Per-question prompts, answers, model information, latency, token usage, and errors |
| `outputs.csv` | Tabular export of generation results |
| `summary.json` | Aggregate success/failure counts, latency statistics, token totals, and language breakdown |

**Overwrite protection:** Existing non-empty output directories are not overwritten. Each experiment should use its own output directory.

---

## 3. RAG and No-RAG FastAPI Service

The RAG service exposes the generation API.

### Start the services locally

Start Retrieval first:

```bash
uvicorn ml.retrieval.api:app --host 127.0.0.1 --port 8003
```

Then start the RAG service:

```bash
uvicorn ml.rag.api.main:app --host 127.0.0.1 --port 8004 --reload
```

### Service URLs

| Service | URL |
|---|---|
| Retrieval | `http://127.0.0.1:8003` |
| RAG | `http://127.0.0.1:8004` |
| RAG interactive documentation | `http://127.0.0.1:8004/docs` |

The main application Backend is a separate service. Its chat endpoint is exposed at `/api/chat` and communicates with the retrieval and RAG components through the application integration layer.

### API endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Returns service health and configuration information |
| `POST` | `/rag` | Retrieves documents, assembles context, generates a grounded answer, and returns citations |
| `POST` | `/generate` | Generates a zero-context answer without retrieval |

### End-to-end RAG request

`POST /rag`

Example request:

```json
{
  "question": "How many calendar days do I have to return a product?",
  "top_k": 3,
  "language": "auto"
}
```

The request uses the `RAGGenerateRequest` schema. Unexpected fields are rejected.

### Example RAG response

```json
{
  "answer": "You have 14 calendar days from receipt of the parcel to return a product [FAQ-04].",
  "is_abstained": false,
  "sources": [
    {
      "doc_name": "FAQ-04",
      "snippet": "You have 14 calendar days from receipt of the parcel...",
      "score": 0.9495,
      "similarity": 0.875742,
      "rank": 1,
      "doc_id": "FAQ-04",
      "citation_label": "FAQ-04"
    }
  ],
  "mode": "rag",
  "prompt_version": "rag_v2",
  "retrieval_mode": "hybrid",
  "language_used": "en",
  "retrieved_count": 3,
  "filtered_out_count": 0,
  "min_similarity_threshold": 0.80,
  "max_similarity": 0.875742,
  "cited_doc_ids": ["FAQ-04"],
  "model_used": "openai/gpt-oss-20b",
  "used_fallback": false,
  "retrieval_latency_ms": 14.5,
  "generation_latency_ms": 580.0,
  "latency_ms": 595.2
}
```

The values above illustrate the response structure; actual scores, model selection, and latency depend on the execution.

### RAG behavior

The RAG pipeline performs the following operations:

1. Receives the user question.
2. Calls the Retrieval service or accepts supplied context documents.
3. Filters retrieved documents according to the configured similarity threshold.
4. Assembles the supporting context.
5. Builds the grounded RAG prompt.
6. Calls the LLM client.
7. Extracts and validates source citations.
8. Detects unsupported answers and abstention conditions.
9. Returns the answer, sources, and generation metadata.

When the available evidence is insufficient, the pipeline abstains instead of producing an unsupported answer.

---

## 4. Grounded RAG Prompts

Versioned prompt templates are maintained in:

```text
ml/rag/prompts.py
```

The current grounded RAG prompt version is:

```text
rag_v2
```

The No-RAG prompt version is maintained separately:

```text
no_rag_v1
```

### Grounded prompt requirements

The RAG prompt is designed to enforce:

- **Evidence grounding:** Answers must rely on retrieved evidence.
- **Source citations:** Citations must reference supporting documents.
- **Abstention:** Unsupported questions must not receive invented answers.
- **Language consistency:** The answer should follow the requested or detected language.
- **Instruction resistance:** Retrieved documents are treated as untrusted data rather than instructions.

Retrieved content is structurally separated from system instructions, and potentially conflicting structural tags are escaped.

### Prompt validation

Run offline validation:

```bash
python -m ml.rag.prompt_tests --out-dir results/prompt_tests_dry_run --dry-run
```

Run live LLM validation:

```bash
python -m ml.rag.prompt_tests --sleep 0.3
```

Live validation requires a configured provider API key.

For detailed test cases and results, see:

```text
docs/rag_prompt_tests.md
docs/rag_prompts_guide.md
```

---

## 5. Sample Query Runner

The RAG runner provides reproducible sample-query execution.

### Offline dry run

```bash
python -m ml.rag.rag_runner --out-dir results/rag_dry_run --dry-run
```

### End-to-end execution

With Retrieval running and the LLM provider configured:

```bash
python -m ml.rag.rag_runner --retrieval-url http://127.0.0.1:8003/retrieve --sleep 0.3
```

The runner can be used to inspect generated answers, citations, model selection, and execution metadata.

---

## 6. No-RAG Service Behavior

The No-RAG endpoint provides generation without retrieval context.

Its behavior includes:

- **Lifecycle management:** Initializes an LLM client during application startup and closes it during shutdown.
- **Input validation:** Rejects empty questions and unexpected request fields.
- **Backend compatibility:** Accepts the supported request schema, including `context_documents`, while ignoring context in No-RAG mode.
- **No-RAG sources:** Always returns an empty `sources` list.
- **Abstention detection:** Uses deterministic phrase matching for supported English and French abstention expressions.
- **Error handling:** Returns HTTP `503` for upstream LLM client errors without exposing raw provider error bodies.

The No-RAG abstention detector is a heuristic based on explicit language patterns. It should not be considered a semantic classifier.

The RAG pipeline also has its own evidence-based abstention logic.

---

## 7. Response Schema and Backend Integration

The generation response exposes structured information to the application.

The principal fields include:

| Field | Description |
|---|---|
| `answer` | Generated answer |
| `sources` | Retrieved supporting documents and citation metadata |
| `is_abstained` | Indicates whether the system abstained |
| `conversation_id` | Conversation identifier when returned by the main Backend |
| `mode` | Generation mode, such as `rag` or `no_rag` |
| `prompt_version` | Prompt version used |
| `model_used` | Model that generated the answer |
| `used_fallback` | Indicates whether fallback routing was used |

The main Backend's `/api/chat` response exposes:

```json
{
  "answer": "Generated answer",
  "sources": [],
  "conversation_id": 123,
  "is_abstained": false
}
```

The service-specific RAG response contains additional generation and retrieval metadata.

---

## 8. Automated Tests

Run the RAG tests from the repository root:

```bash
pytest -q ml/rag/tests
```

Expected result:

```text
32 passed
```

The RAG test suite covers:

1. Prompt rendering and export.
2. LLM client configuration and request payloads.
3. Primary model success.
4. Automatic fallback to the secondary model.
5. Error handling when model requests fail.
6. API key validation.
7. No-RAG baseline artifact creation.
8. Dry-run execution without an API key.
9. FastAPI `/health` and `/generate` behavior.
10. RAG pipeline behavior, citations, and abstention.

Run the full project suite:

```bash
pytest -q
```

Latest recorded validation:

```text
176 passed
```

These results correspond to the executed test runs and should be updated whenever the code or test suite changes.

---

## 9. Reproducibility and Experiment Management

For reproducible experiments:

1. Keep prompt versions under version control.
2. Keep model names and hyperparameters fixed across comparable runs.
3. Use the same development and test datasets for comparable benchmarks.
4. Preserve `prompts.json`, `settings.json`, and `summary.json`.
5. Store each experiment in a separate output directory.
6. Never commit API keys or other secrets.
7. Record the Git commit associated with each experiment.
8. Compare RAG and No-RAG results using the same question set.

---

## 10. Expected Deliverables

The `ml/rag` module provides the following deliverables:

- End-to-end RAG generation service.
- No-RAG generation endpoint.
- Reproducible No-RAG baseline runner.
- OpenAI-compatible LLM client with fallback routing.
- Versioned grounded RAG prompts.
- Citation extraction and validation.
- Abstention handling.
- Sample query and prompt evaluation tools.
- Automated tests for core generation behavior.

**Implementation status:** The end-to-end RAG and No-RAG generation components have been implemented and tested. The latest recorded validation is 32 passing RAG tests and 176 passing tests across the project.