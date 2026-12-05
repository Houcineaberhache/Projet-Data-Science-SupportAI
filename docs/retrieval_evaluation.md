# Retrieval evaluation (task 6)

> Baseline of the two retrievers before any tuning (page chunks, default BM25 settings). The results of
> the pipeline as it ships, and the tuning that led to it, are in `retrieval_tuning.md`. The test set is
> used for this baseline and for the final checks reported there.

## 1. Method

- **Retrievers:** BM25 (one index per language, French/English preprocessing) and dense
  retrieval (`multilingual-e5-base` vectors in ChromaDB, cosine distance). Both search inside
  the language of the question and return the same result format.
- **Relevance is judged on documents (`doc_id`), not chunks.** Each retriever returns its best
  50 chunks, which are collapsed to distinct documents (first occurrence kept). A document
  counts as relevant if it is in the question's list of acceptable documents.
- **Metrics:** Hit@K (an acceptable document is in the top K), Precision@K (share of the K
  slots filled by acceptable documents), Recall@K (share of acceptable documents found in
  the top K), MRR (mean of 1 / rank of the first acceptable document).
- **Confidence intervals:** 95%, bootstrap with 2000 resamples. Questions are resampled by
  topic (the English and French versions of a dev question form one topic). Differences between
  retrievers are paired. "Clear" means the interval does not contain 0.
- **Dev set** (`dev_set.jsonl`): 50 questions, 25 topics in both languages. Written by the
  retrieval engineer from the FAQ headings and used to choose the embedding model and, in task 7,
  to tune. Labels were spot-checked with text searches.
- **Test set** (`test_set.jsonl`): 106 questions (50 English, 56 French) from the NLP team's
  manual test file. The acceptable documents of a question are the `docs_sources` of its
  intent in `intents.csv` (Data Engineering). Dropped on purpose: 24 Darija questions,
  8 out-of-scope questions, 2 questions about a specific order (answered by the backend API).
  Rebuild with `python -m ml.retrieval.evaluation.build_test_set`.

## 2. Results on the test set (106 questions)

| Retriever | MRR [95% CI] | Hit@1 | Hit@3 | Precision@5 | Recall@5 | Recall@10 | MRR en | MRR fr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BM25 | 0.706 [0.637, 0.772] | 0.575 | 0.821 | 0.325 | 0.564 | 0.761 | 0.722 | 0.693 |
| Dense | 0.859 [0.807, 0.904] | 0.755 | 0.953 | 0.392 | 0.665 | 0.830 | 0.877 | 0.844 |

Paired differences, dense minus BM25: MRR +0.153 [+0.084, +0.222], Hit@1 +0.179
[+0.075, +0.283], Hit@3 +0.132 [+0.047, +0.217], Recall@5 +0.101 [+0.036, +0.166],
Recall@10 +0.069 [+0.007, +0.125]. **All clear.**

Query time (one laptop CPU): BM25 about 1 ms, dense about 130-180 ms including the
embedding of the question.

### MRR per intent

| Intent | Questions | Acceptable docs | BM25 | Dense |
| --- | --- | --- | --- | --- |
| account_privacy | 8 | 3 | 0.729 | 1.000 |
| delivery_issue | 8 | 3 | 0.521 | 0.656 |
| human_support | 8 | 2 | 0.573 | 0.812 |
| order_change_cancel | 9 | 2 | 0.578 | 0.735 |
| order_tracking | 7 | 3 | 0.687 | 0.592 |
| payment_info | 9 | 2 | 0.829 | 0.944 |
| payment_issue | 8 | 2 | 0.806 | 0.875 |
| product_info | 9 | 7 | 0.905 | 0.900 |
| promotion_loyalty | 8 | 2 | 0.692 | 0.875 |
| refund_status | 7 | 2 | 0.532 | 1.000 |
| return_request | 8 | 3 | 0.634 | 0.812 |
| technical_support | 8 | 7 | 0.938 | 1.000 |
| warranty_claim | 9 | 4 | 0.710 | 0.944 |

## 3. Results on the dev set (50 questions)

| Retriever | MRR [95% CI] | Hit@1 | Hit@3 | Precision@5 | Recall@5 | Recall@10 |
| --- | --- | --- | --- | --- | --- | --- |
| BM25 | 0.893 [0.807, 0.962] | 0.840 | 0.940 | 0.336 | 0.827 | 0.927 |
| Dense | 0.942 [0.857, 1.000] | 0.920 | 0.960 | 0.344 | 0.827 | 0.933 |

Every paired difference is not clear (for example MRR +0.049 [-0.009, +0.121]).

## 4. Reading the results

- **Dense retrieval is clearly better than BM25 on independent questions**, on every metric:
  it ranks an acceptable document first for 75% of the questions against 58%.
- **The dev set made BM25 look better than it is** (MRR 0.893 against 0.706). Its questions were
  written from the FAQ headings and share their words. The test questions are short, generic
  and use other words, which is where lexical search loses. Dense retrieval loses less
  (-0.083 MRR against -0.187).
- **The largest dense gains are on vocabulary gaps:** `refund_status` (0.53 to 1.00) and
  `account_privacy` (0.73 to 1.00).
- **Weak spots:** `delivery_issue` (0.66, the "wrong or damaged item" source is a big
  policy page), `order_tracking` (0.59, the only intent where BM25 is ahead, likely because
  many delivery documents are close to it) and `order_change_cancel` (0.74).

## 5. Limits

- Test labels are at intent level. Another document may answer a question as well, so MRR can be
  understated, and the acceptable documents range from 2 to 7 per intent.
- Precision and Recall depend on that number: Precision@5 cannot exceed 0.4 for intents with 2
  documents, Recall@5 cannot exceed 5/7 for the two intents with 7 documents.
- Each intent has only 7 to 9 questions: per-intent numbers are indications, not conclusions.
- Darija questions are not evaluated.
- A single configuration of each retriever: no tuning yet.

## 6. Reproduce

```
python -m ml.retrieval.evaluation.evaluate
python -m ml.retrieval.evaluation.evaluate --questions ml/retrieval/evaluation/test_set.jsonl
```

Outputs: `experiments/retrieval/evaluation_<set>.csv` (summary) and
`evaluation_<set>_questions.csv` (one row per question and retriever).
