# `ml/rag` — End-to-End RAG & No-RAG Generation Service (SupportAI)

## Overview

The `ml/rag` module provides an end-to-end generation service for SupportAI, supporting both retrieval-augmented generation (RAG) and zero-context (No-RAG) generation.

Its main responsibilities are:

- **End-to-end RAG generation:** Connects document retrieval to context assembly, grounded LLM generation, citation handling, and evidence-based abstention.
- **No-RAG generation:** Provides a zero-context LLM generation endpoint and a reproducible baseline for comparison against RAG.
- **LLM integration:** Uses an OpenAI-compatible client with primary/fallback model routing and retry handling.
- **Prompt management:** Provides versioned prompts for grounded RAG and No-RAG generation.
- **Citation attribution:** Extracts and validates document citations and associates source IDs with individual answer claims.
- **Evidence-based abstention:** Returns an abstention response when the available evidence is missing or insufficient.
- **Experiment reproducibility:** Provides CLI tools for baseline generation, prompt validation, sample queries, and controlled RAG comparisons.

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
├── llm_client.py              # OpenAI-compatible HTTP client, retries and model fallback
├── retriever_client.py        # HTTP and in-process retrieval clients
├── citation_abstention.py     # Citation matching, claim attribution and abstention
├── pipeline.py                # Context assembly and end-to-end RAG orchestration
├── baseline_no_rag.py         # Reproducible No-RAG baseline runner
├── prompt_tests.py            # Grounded RAG prompt validation CLI
├── rag_runner.py              # End-to-end RAG sample query runner
├── compare_rag.py              # Controlled No-RAG / BM25-RAG / Vector-RAG comparison
├── evaluate_rag_quality.py     # Reproducible faithfulness, correctness & hallucination evaluator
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
    ├── test_compare_rag.py
    ├── test_evaluate_rag_quality.py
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

The following values are the defaults defined by `ml/rag/config.py` and the generation configuration.

| Setting | Default |
|---|---|
| Primary model | `openai/gpt-oss-20b` |
| Fallback model | `openai/gpt-oss-120b` |
| Temperature | `0.0` |
| Top-p | `1.0` |
| No-RAG maximum completion tokens | `512` |
| RAG maximum completion tokens | `1024` |
| Seed | `42` |
| Default timeout | `30.0s` |
| No-RAG prompt version | `no_rag_v1` |
| Grounded RAG prompt version | `rag_v2` |
| Default provider | Groq |
| Default provider URL | `https://api.groq.com/openai/v1` |
| Minimum retrieval similarity | `0.80` |

The RAG completion-token limit is configurable through `RAG_MAX_TOKENS`. Its default value is `1024`, defined by `DEFAULT_RAG_MAX_TOKENS`.

The No-RAG baseline retains the `GenerationSettings` default of `512` tokens to preserve its existing behavior.

These values are defaults. Environment variables and CLI arguments can override them for the relevant execution.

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

### Model routing and fallback

The LLM client uses a primary model and can route a request to a fallback model when the primary request fails under the configured fallback conditions.

The default model identifiers are:

- Primary: `openai/gpt-oss-20b`
- Fallback: `openai/gpt-oss-120b`

The actual runtime configuration may differ if environment variables or application-specific settings override these defaults.

The comparison CLI also supports explicit model overrides. Those overrides apply to the benchmark execution and do not, by themselves, change the project's general model configuration.

### Retry handling

The LLM client implements internal retry handling for supported transient errors.

The current internal retry policy includes:

- Maximum of 3 attempts.
- Initial wait of 2 seconds.
- Exponential backoff.
- Maximum wait of 30 seconds.
- Jitter between 0 and 1 second.
- Support for numeric and HTTP-date `Retry-After` values.
- `Retry-After` delays capped at 30 seconds.

The comparison CLI also has a separate retry wrapper for transient errors. Its settings are controlled through `--max-retries` and `--retry-wait`.

These two retry mechanisms are independent. Disabling the comparison wrapper does not disable the internal LLM client retries.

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

When the available evidence is insufficient, the pipeline can abstain instead of presenting an unsupported answer as reliable.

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
- **Citation enforcement:** Applies citation validation and abstention rules.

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
| `assess_evidence_sufficiency(...)` | Evaluates whether retrieved evidence is sufficient |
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
- **Abstention:** Unsupported questions should not receive invented answers.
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

## 7. Controlled No-RAG, BM25-RAG, and Vector-RAG Comparison

The comparison tool is implemented in:

```text
ml/rag/compare_rag.py
```

It evaluates three configurations on the same fixed questions and with the same generation settings:

| Configuration | Retrieval mode | Prompt |
|---|---|---|
| `no_rag` | No document retrieval (`none`) | `no_rag_v1` |
| `bm25_rag` | Lexical BM25 retrieval (`bm25`) | `rag_v2` |
| `vector_rag` | Dense vector retrieval (`dense`) | `rag_v2` |

The optional `--include-hybrid` flag adds `hybrid_rag`. Hybrid retrieval is not part of the main benchmark documented below.

### Dry run

```bash
python -m ml.rag.compare_rag --dry-run --limit 5 --out-dir results/rag_comparison_dry
```

The dry run validates the comparison workflow and artifact generation. It is not a real model-quality benchmark.

### Reproduce the benchmark

The benchmark executed on 12 December 2026 used:

- 20 fixed questions.
- 3 configurations.
- 60 total executions.
- Primary model: `openai/gpt-oss-120b`.
- Fallback model: `openai/gpt-oss-120b`.
- Provider: Groq.
- Temperature: `0`.
- Top-p: `1`.
- Maximum completion tokens: `1024`.
- Seed: `42`.
- Timeout: `60` seconds.
- Retrieval `top_k`: `3`.
- Minimum similarity threshold: `0.80`.

Command:

```bash
python -m ml.rag.compare_rag --questions experiments/rag/comparison/dev_set/dev_set_20q_after_citation_fixes.jsonl --out-dir experiments/rag/comparison/controlled_120b_retry3_20q_20261212 --no-canonical-csv --primary-model openai/gpt-oss-120b --fallback-model openai/gpt-oss-120b --temperature 0 --top-p 1 --seed 42 --max-retries 0 --retry-wait 0 --sleep 2 --timeout 60
```

In this execution, `--max-retries 0` and `--retry-wait 0` disabled the external comparison-wrapper retries. Internal retries in `llm_client.py` remained enabled.

The `--no-canonical-csv` flag prevented the benchmark from copying its output to a canonical CSV location. The results were retained in the timestamped output directory.

### Benchmark results

| Metric | No-RAG | BM25-RAG | Vector-RAG |
|---|---:|---:|---:|
| Succeeded | 20 | 20 | 20 |
| Failed | 0 | 0 | 0 |
| Answer rate | 1.00 | 1.00 | 1.00 |
| Abstention rate | 0.35 | 0.80 | 0.75 |
| Grounded answer rate | 0.00 | 0.20 | 0.25 |
| Retrieval hit rate | 0.00 | 0.95 | 1.00 |
| Retrieval Recall@3 | 0.00 | 0.70 | 0.6917 |
| Citation rate | 0.00 | 0.20 | 0.25 |
| Citation hit rate | 0.00 | 0.20 | 0.25 |
| Citation precision | — | 0.1667 | 0.25 |
| Citation recall | — | 0.1417 | 0.1417 |
| Claim grounding rate | — | 0.3467 | 0.3951 |
| Mean retrieval (ms) | 0.00 | 59.03 | 53.84 |
| Mean generation (ms) | 853.99 | 1446.06 | 3586.07 |
| Mean latency (ms) | 853.99 | 1533.91 | 3659.11 |
| Median latency (ms) | 796.60 | 1067.50 | 3707.86 |
| P95 latency (ms) | 1277.48 | 6085.27 | 7352.41 |
| Mean total tokens | 446.90 | 1244.50 | 1266.45 |

The benchmark completed with **60 successful executions and 0 final failures**.

### Interpretation

- Vector-RAG achieved the highest retrieval hit rate (`1.00`), while BM25-RAG achieved a slightly higher Recall@3 (`0.70` versus `0.6917`).
- BM25-RAG had the lowest mean latency among the two RAG configurations.
- Vector-RAG had a higher mean generation latency in this execution.
- Both RAG configurations had higher abstention rates than No-RAG.
- The citation and grounding metrics are pipeline-generated indicators. They do not independently establish factual correctness or complete faithfulness to the sources.

The benchmark contains only 20 questions. Its results should not be generalized to all questions, datasets, providers, or model configurations.

For the complete protocol, metrics definitions, results, limitations, and interpretation, see:

```text
docs/rag_comparison_guide.md
```

### Comparison artifacts

The benchmark artifacts are stored in:

```text
experiments/rag/comparison/controlled_120b_retry3_20q_20261212/
```

| File | Description |
|---|---|
| `rag_comparison.csv` | Aggregated comparison metrics, one row per configuration |
| `rag_comparison_questions.csv` | Detailed results for each question and configuration |
| `rag_comparison_details.jsonl` | Per-execution records, including answers, sources, retrieval IDs, latency, tokens, and errors |
| `settings.json` | Experiment configuration and reproducibility metadata |
| `summary.json` | Structured aggregate metrics by configuration |

Each new execution can produce the same set of artifacts in its own output directory.

---

## 8. No-RAG Service Behavior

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

## 9. Response Schema and Backend Integration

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

## 10. Automated Tests

Run the RAG test suite from the repository root:

```bash
python -m pytest -q ml/rag/tests
```

### Latest recorded result

```text
83 passed in 2.00s
```

This result corresponds to the test execution including `test_evaluate_rag_quality.py`.

The test suite covers the module's tested generation, prompt, comparison, citation, abstention, and service behavior.

### Python compilation check

Python compilation checks can be run on the modified modules:

```bash
python -m py_compile ml/rag/prompts.py ml/rag/prompt_tests.py ml/rag/tests/test_rag_prompt.py
```

The successful test-suite execution also provides validation of the tested code paths.

**Testing limitation:** Passing automated tests confirms the behavior covered by those tests. It does not establish that every generated answer is factually correct, fully grounded, or free of hallucinations.

---

## 11. Reproducibility and Experiment Management

For reproducible experiments:

1. Keep prompt versions under version control.
2. Keep model names and hyperparameters fixed across comparable runs.
3. Use the same question set for all configurations in a comparison.
4. Preserve `prompts.json`, `settings.json`, and `summary.json` when generated.
5. Store each experiment in a separate output directory.
6. Never commit API keys or other secrets.
7. Record the Git commit associated with each experiment.
8. Distinguish CLI-level retry settings from internal LLM client retries.
9. Interpret automated citation and grounding metrics as technical indicators, not independent human quality scores.

---

## 12. Expected Deliverables and Implementation Status

The `ml/rag` module provides the following capabilities and deliverables:

- End-to-end RAG generation service.
- No-RAG generation endpoint.
- Reproducible No-RAG baseline runner.
- OpenAI-compatible LLM client with primary/fallback routing and internal retry handling.
- Versioned grounded RAG prompts.
- Citation extraction and validation.
- Source ID attribution at claim level.
- Evidence-based abstention handling.
- Sample query and prompt validation tools.
- Controlled No-RAG, BM25-RAG, and Vector-RAG comparison tool.
- Timestamped experiment artifacts and aggregate comparison CSV.

### Validation summary

| Validation | Latest recorded result |
|---|---|
| Full RAG test suite (`pytest -q ml/rag/tests`) | 83 passed |
| Python compilation check | Passed for the listed prompt-related files |
| Controlled comparison benchmark | 60 successful executions, 0 final failures |
| Comparison CSV | Generated in the timestamped experiment directory |
| Quality evaluation (`python -m ml.rag.evaluate_rag_quality`) | 60 human-reviewed items scored & verified |

### Task status

**Task 1 — Compare no-RAG, BM25-RAG and vector-RAG: completed.**

The three configurations were compared on the same 20 questions and with the same generation settings.

Main deliverable:

```text
experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison.csv
```

Detailed protocol and results:

```text
docs/rag_comparison_guide.md
```

**Task 2 — Evaluate faithfulness, correctness and hallucinations: completed.**

An explicit 5-dimension evaluation rubric (correctness, groundedness, hallucinations, citation quality, abstention), 60-item human review, automated guardrail diagnostics, reproducible score tables, and verbatim error examples were executed via:

```bash
python -m ml.rag.evaluate_rag_quality
```

Main deliverable:

```text
docs/rag_evaluation_report.md
```

Reproducible artifacts and guide:

```text
experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/
docs/rag_evaluation_guide.md
```

### Final status

The RAG generation, No-RAG baseline, citation/abstention mechanisms, controlled architecture comparison, and independent quality evaluation (faithfulness, correctness, hallucinations, citation quality, and abstention) are implemented, tested, and documented in this module.