# Embedding model selection (retrieval, task 3)

> Status: decision taken on the dev set; to be re-checked with the Task 6 evaluation set.

## 1. Question

Which multilingual embedding model should power dense retrieval for NovaShop
(French and English questions), and does it beat the BM25 baseline?

## 2. Method

- Corpus: 522 chunks (261 French, 261 English) built from `documents.jsonl`
  (see `retrieval_schema.md`). Embedded text = document title + chunk text.
- Dev set: `ml/retrieval/evaluation/dev_set.jsonl`, 50 questions (25 topics, each in
  English and French). Each question lists the acceptable `doc_id`s (1 to 3).
  Labels were drafted from titles and headings, then spot-checked with a text search.
- Search is done inside the language of the question. Metrics are computed at document
  level (see `evaluation/metrics.py`): MRR, Hit@K, Recall@K.
- Run: `python -m ml.retrieval.benchmark_embeddings --show-failures`

## 3. Candidates

| Model | Parameters | Dimensions | Max tokens | Chunks truncated | Download |
| --- | --- | --- | --- | --- | --- |
| `paraphrase-multilingual-MiniLM-L12-v2` | 118M | 384 | 128 | 16.1% | 0.47 GB |
| `multilingual-e5-small` | 118M | 384 | 512 | 0.8% | 0.47 GB |
| `multilingual-e5-base` | 278M | 768 | 512 | 0.8% | 1.1 GB |

`bge-m3` (about 2.3 GB) was not evaluated: too heavy for the team's CPUs and connections.
e5 models need the prefixes `query: ` and `passage: `.

## 4. Results

| System | MRR | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR EN | MRR FR | Query time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BM25 (baseline) | 0.893 | 0.84 | 0.94 | 0.94 | 0.827 | 0.880 | 0.906 | 0.5 ms |
| MiniLM | 0.907 | 0.84 | 0.96 | 0.98 | 0.813 | 0.960 | 0.854 | 25-48 ms |
| e5-small | 0.948 | 0.92 | 0.98 | 0.98 | 0.747 | 1.000 | 0.896 | 27-42 ms |
| e5-base | 0.942 | 0.92 | 0.96 | 0.96 | 0.827 | 0.960 | 0.924 | 81-99 ms |

Corpus encoding time (one-off): MiniLM 33 s, e5-small 73 s, e5-base 143 s.

## 5. Findings

- Dense retrieval ranks the right document first more often than BM25 (Hit@1 0.92 vs 0.84), but on this
  50-question dev set the difference is within the noise. It is confirmed as clear on the independent
  test set (see `retrieval_evaluation.md`). The e5 models are clearly better than MiniLM.
- e5-small and e5-base cannot be separated on quality: with 50 questions one question is
  worth 2 points of Hit@K, and relabelling two questions was enough to change which one
  has the best MRR.
- French is the hard language. MiniLM loses 0.11 MRR from English to French, e5-small 0.10,
  e5-base 0.04. BM25 is competitive in French.
- BM25 has better coverage than e5-small (Recall@5 0.83 vs 0.75): it finds more of the
  acceptable documents, while dense models put the best one first. This motivates
  hybrid retrieval (BM25 + dense).
- Query time is not a constraint: the slowest model answers in about 100 ms, the backend
  timeout is 3 s.

## 6. Error analysis

- Four of the eight failures come from one question ("wrong item", Q06). Its only source
  is `POL-09`, a policy delivered as two whole PDF pages (up to 588 tokens), so the sentence
  about wrong items is diluted. A chunking problem, not a model problem.
- BM25 fails on vocabulary gaps ("get my money back" vs "refund") and on intent
  ("marche a suivre" matched the laptops guide instead of the return procedure).
- MiniLM fails on French questions that e5 handles.

## 7. Decision

- **Default dense model: `intfloat/multilingual-e5-base`.** Quality ties with e5-small,
  but it is the most reliable in French and has the best recall.
- **Fallback: `multilingual-e5-small`** (half the size, 2.5 times faster) if image size or
  CPU becomes a problem.
- **MiniLM is dropped** (weaker in French, truncates 16% of chunks).

## 8. Limits and next steps

- 50 hand-labelled questions, mostly close to FAQ wording: results are indicative.
  Task 6 must use a separate, larger evaluation set, so we do not tune on the dev set.
- Task 4/5: index the chunks in ChromaDB with e5-base; add hybrid retrieval.
- Task 7: split policy and regulation pages (`POL-*`, `REG-*`) by numbered sections, and
  stop adding the title twice in the BM25 text.
