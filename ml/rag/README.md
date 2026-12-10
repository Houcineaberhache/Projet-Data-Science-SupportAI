# `ml/rag` — End-to-End RAG & No-RAG Generation Service (SupportAI)

## Overview

The `ml/rag` module provides an end-to-end generation service for SupportAI, supporting both retrieval-augmented generation (RAG) and zero-context (No-RAG) generation.

Its main responsibilities are:

- **End-to-end RAG generation:** Connects document retrieval (`ml/retrieval`) to context assembly, grounded LLM generation, citation handling, and abstention.
- **No-RAG generation:** Provides a zero-context LLM generation endpoint and a reproducible baseline for comparison against RAG.
- **LLM integration:** Uses an OpenAI-compatible client with primary/fallback model routing.
- **Prompt management:** Provides versioned prompts for grounded RAG and No-RAG generation.
- **Citation attribution:** Extracts and validates document citations and associates source IDs with individual answer claims.
- **Evidence-based abstention:** Returns a clear abstention response when the available evidence is missing or insufficient.
- **Evaluation and reproducibility:** Provides CLI tools for sample queries, prompt validation, and experiment artifact generation.

The module exposes two FastAPI generation endpoints:

- `POST /rag`: retrieves relevant documents and generates a grounded answer with citation attribution.
- `POST /generate`: generates an answer without document retrieval.

---

## Module Structure

```text
ml/rag/
├── __init__.py
├── config.py                  # Configuration, paths, provider resolution and defaults
├── prompts.py                 # Versioned RAG and No-RAG prompt templates
├── llm_client.py              # OpenAI-compatible HTTP client and model fallback
├── retriever_client.py        # HTTP and in-process retrieval clients
├── citation_abstention.py     # Citation matching, claim attribution and abstention
├── pipeline.py                # Context assembly and end-to-end RAG orchestration
├── baseline_no_rag.py         # Reproducible No-RAG baseline runner
├── prompt_tests.py             # Grounded RAG prompt validation CLI
├── rag_runner.py               # End-to-end RAG sample query runner
├── Dockerfile                  # RAG FastAPI service container
├── requirements.txt            # Module dependencies
├── conftest.py                 # Test configuration
├── README.md
├── api/
│   ├── __init__.py
│   └── main.py                 # FastAPI endpoints: /health, /generate and /rag
└── tests/
    ├── __init__.py
    ├── test_citation_abstention.py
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
| No-RAG maximum completion tokens | `512` |
| RAG maximum completion tokens | `1024` |
| Seed | `42` |
| Timeout | `30.0s` |
| No-RAG prompt version | `no_rag_v1` |
| Grounded RAG prompt version | `rag_v2` |
| Default provider | Groq |
| Default provider URL | `https://api.groq.com/openai/v1` |
| Minimum retrieval similarity | `0.80` |

The RAG completion-token limit is configurable through `RAG_MAX_TOKENS`. Its default value is `1024`, defined by `DEFAULT_RAG_MAX_TOKENS`.

The No-RAG baseline retains the `GenerationSettings` default of `512` tokens to preserve its existing behavior.

These values are defaults and can be overridden through the supported configuration options.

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

# Optional: RAG completion-token limit
# RAG_MAX_TOKENS=1024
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
| `POST` | `/rag` | Retrieves documents, assembles context, generates a grounded answer, and returns citations and claim attributions |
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
  "context_chars": 1200,
  "context_truncated": false,
  "cited_doc_ids": ["FAQ-04"],
  "claim_attributions": [
    {
      "claim": "You have 14 calendar days from receipt of the parcel to return a product [FAQ-04].",
      "source_ids": ["FAQ-04"],
      "citation_tokens": ["FAQ-04"],
      "unmatched_citations": [],
      "is_grounded": true
    }
  ],
  "model_used": "openai/gpt-oss-20b",
  "used_fallback": false,
  "retrieval_latency_ms": 14.5,
  "generation_latency_ms": 580.0,
  "latency_ms": 595.2
}
```

The values above illustrate the response structure. Actual scores, model selection, token usage, and latency depend on the execution.

The `claim_attributions` field associates each answer claim with its matched source IDs and citation tokens.

`is_grounded` represents the citation-validation result. A matched citation confirms that the referenced source was recognized; it does not independently prove semantic entailment between the source content and the claim.

### RAG behavior

The RAG pipeline performs the following operations:

1. Receives the user question.
2. Calls the Retrieval service or accepts supplied context documents.
3. Filters retrieved documents according to the configured similarity threshold.
4. Assembles the supporting context.
5. Builds the grounded RAG prompt.
6. Calls the LLM client.
7. Extracts and validates source citations.
8. Associates source IDs with individual answer claims.
9. Evaluates evidence sufficiency and detects abstention conditions.
10. Returns the answer, sources, claim attributions, and generation metadata.

When the available evidence is insufficient, the pipeline abstains instead of returning an unsupported answer as reliable.

---

## 4. Citation and Abstention Module

The citation and abstention implementation is maintained in:

```text
ml/rag/citation_abstention.py
```

### Main responsibilities

- **Citation normalization:** Normalizes Unicode text, typographic apostrophes, and Unicode hyphens to improve citation matching.
- **Citation extraction:** Extracts bracketed citations, including combined citations such as `[POL-01, POL-02]`.
- **Source matching:** Matches citation tokens against available document identifiers and citation labels.
- **Claim attribution:** Associates recognized source IDs with individual answer claims.
- **Evidence sufficiency:** Distinguishes missing retrieval context from documents filtered out because of insufficient similarity.
- **Abstention detection:** Detects explicit English and French abstention expressions.
- **Citation enforcement:** Rejects answers containing missing or unrecognized citations according to the module's validation rules.

### Main data models

| Model | Responsibility |
|---|---|
| `ClaimAttribution` | Stores a claim, its source IDs, citation tokens, unmatched citations, and grounding status |
| `CitationExtractionResult` | Stores extracted citations, matched sources, unmatched citations, and claim attributions |
| `AbstentionDecision` | Stores the abstention decision, reason, message, and evidence sufficiency |
| `GroundedOutputDecision` | Consolidates the final answer, citation information, and abstention result |

### Main functions

| Function | Responsibility |
|---|---|
| `normalize_citation_text(value)` | Normalizes citation text and Unicode variants |
| `match_document_citation(bracket_text, doc)` | Matches a citation against a document |
| `attach_source_ids_to_claims(answer, documents)` | Associates source IDs with answer claims |
| `extract_cited_sources(answer, documents)` | Extracts and resolves cited sources |
| `find_unmatched_citations(answer, documents)` | Finds citations that cannot be matched |
| `assess_evidence_sufficiency(...)` | Evaluates whether the retrieved evidence is sufficient |
| `detect_abstention(answer)` | Detects explicit abstention expressions |
| `enforce_citations_and_abstention(...)` | Applies citation validation and abstention rules |

**Important limitation:** Citation matching is an identifier-validation mechanism. It does not replace semantic verification that a source actually supports a claim.

For more details, see:

```text
docs/citation_abstention_guide.md
```

---

## 5. Grounded RAG Prompts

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
- **Source citations:** Citations must reference available supporting documents.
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

## 6. Sample Query Runner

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

The runner can be used to inspect generated answers, citations, claim attributions, model selection, and execution metadata.

---

## 7. No-RAG Service Behavior

The No-RAG endpoint provides generation without retrieval context.

Its behavior includes:

- **Lifecycle management:** Initializes an LLM client during application startup and closes it during shutdown.
- **Input validation:** Rejects empty questions and unexpected request fields.
- **Backend compatibility:** Accepts the supported request schema, including `context_documents`, while ignoring context in No-RAG mode.
- **No-RAG sources:** Always returns an empty `sources` list.
- **Abstention detection:** Uses deterministic phrase matching for supported English and French abstention expressions.
- **Error handling:** Returns HTTP `503` for upstream LLM client errors without exposing raw provider error bodies.

The No-RAG abstention detector is a heuristic based on explicit language patterns. It should not be considered a semantic classifier.

The RAG pipeline has separate evidence-based abstention logic.

---

## 8. Response Schema and Backend Integration

The RAG pipeline response exposes structured information to the application.

Important fields include:

| Field | Description |
|---|---|
| `answer` | Generated answer |
| `is_abstained` | Indicates whether the system abstained |
| `sources` | Retrieved supporting documents and citation metadata |
| `cited_doc_ids` | IDs of recognized cited documents |
| `claim_attributions` | Source attribution information for individual answer claims |
| `mode` | Generation mode, such as `rag` |
| `prompt_version` | Prompt version used |
| `retrieval_mode` | Retrieval strategy used |
| `language_used` | Language used for the response |
| `retrieved_count` | Number of retrieved documents |
| `filtered_out_count` | Number of documents filtered out |
| `model_used` | Model that generated the answer |
| `used_fallback` | Indicates whether fallback routing was used |
| `retrieval_latency_ms` | Retrieval execution time |
| `generation_latency_ms` | Generation execution time |
| `latency_ms` | Total execution time |

The `RAGPipelineResponse` schema also exposes context and token-usage metadata.

### Backend integration note

The main Backend's `/api/chat` response is a separate application-level contract. It may expose a reduced response, for example:

```json
{
  "answer": "Generated answer",
  "sources": [],
  "conversation_id": 123,
  "is_abstained": false
}
```

The service-specific RAG response contains additional retrieval, generation, and citation-attribution metadata.

**Compatibility requirement:** If the Backend validates the RAG response with a Pydantic model configured with `extra="forbid"`, that model must declare `claim_attributions` or explicitly handle the additional field. The presence of this property in the RAG OpenAPI schema does not by itself prove that the Backend accepts it.

---

## 9. Automated Tests

Run the dedicated citation and abstention tests from the repository root:

```bash
python -m pytest -v ml/rag/tests/test_citation_abstention.py
```

Latest recorded result:

```text
19 passed
```

The dedicated tests cover:

1. Unicode hyphen and citation normalization.
2. Citation matching and source ID resolution.
3. Combined multi-source citations.
4. Attribution across multiple claims.
5. Sentence-boundary handling.
6. Supported queries through the pipeline and API.
7. Evidence sufficiency evaluation.
8. English and French abstention detection.
9. Missing citations.
10. Fabricated or unmatched citations.
11. Unsupported queries and abstention behavior.

### Full RAG test suite

Run:

```bash
python -m pytest -q ml/rag/tests
```

### Full project test suite

Run from the repository root:

```bash
python -m pytest -q
```

Latest recorded full-suite result:

```text
192 passed, 3 skipped in 36.49s
```

No test failures were reported in this execution.

The three skipped tests were not executed and should not be counted as passing tests.

### Python compilation check

The following modified Python files were also compiled successfully:

```bash
python -m py_compile ml/rag/pipeline.py ml/rag/api/main.py
```

### OpenAPI schema verification

The presence of the new field was checked with:

```bash
python -c "from ml.rag.api.main import app; print(app.openapi()['components']['schemas']['RAGPipelineResponse']['properties'].keys())"
```

The output included:

```text
'claim_attributions'
```

This confirms that FastAPI exposes the field in the `RAGPipelineResponse` OpenAPI schema.

---

## 10. Reproducibility and Experiment Management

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

## 11. Expected Deliverables and Implementation Status

The `ml/rag` module provides the following deliverables:

- End-to-end RAG generation service.
- No-RAG generation endpoint.
- Reproducible No-RAG baseline runner.
- OpenAI-compatible LLM client with fallback routing.
- Versioned grounded RAG prompts.
- Citation extraction and validation.
- Source ID attribution at claim level.
- Evidence-based abstention handling.
- Sample query and prompt evaluation tools.
- Automated tests for core generation behavior.

### Validation summary

| Validation | Result |
|---|---|
| Dedicated citation and abstention tests | 19 passed |
| Full project test suite | 192 passed, 3 skipped |
| Python compilation check | Passed |
| OpenAPI schema verification | `claim_attributions` present |

**Implementation status:** The citation and abstention module (`ml/rag/citation_abstention.py`) is integrated into the RAG pipeline. Claim-level source attribution is exposed through `RAGPipelineResponse`. The latest recorded full-project validation completed with 192 passing tests and 3 skipped tests.

The compatibility of the new response field with the Backend's strict response schema should be confirmed separately before declaring the inter-service contract fully compatible.