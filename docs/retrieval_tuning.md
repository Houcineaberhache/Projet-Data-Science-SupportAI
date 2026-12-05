# Retrieval tuning (task 7)

> Every choice was made on the dev and tuning sets. The test set was used three times in total: the
> baseline in `retrieval_evaluation.md`, a first final check, and a last check of the pipeline as it
> ships (after the title-only cleaning, section 5). No parameter was tuned on it.

## 1. Question sets

| Set | File | Questions | Origin | Used for |
| --- | --- | --- | --- | --- |
| Dev | `dev_set.jsonl` | 50 (25 topics, EN + FR) | written by the retrieval engineer from the FAQ headings | model choice, first chunking comparison |
| Tuning | `tuning_set.jsonl` | 448 (210 EN, 238 FR) | NLP training questions (`ml/nlp/data/train.csv`), at most 40 per intent, test questions removed | all other tuning |
| Test | `test_set.jsonl` | 106 (50 EN, 56 FR) | NLP manual test questions | final check only |

The dev set was nearly saturated after the chunking change (MRR 0.970), so it could no longer
separate variants. The tuning set leaves room (BM25 0.69, dense 0.78) and its intervals are about
+/- 0.03 wide. For tuning and test questions the acceptable documents are the `docs_sources` of the
intent in `intents.csv`. Metrics are at document level, with 95% bootstrap intervals and paired
differences (see `retrieval_evaluation.md`).

## 2. Experiment 1: cut policy PDFs by section

Before, a policy was two PDF pages (up to 364 words). One question ("wrong item") could not be
answered because its only source, `POL-09`, was diluted in two large chunks.

`chunking.py` re-cuts the 28 PDF documents (policies and regulatory summaries, in both languages)
at their numbered headings (`1. Purpose`, `2. Return window`...). Pages are joined first, because
a table or a section can cross a page break, and a heading must come in order, so that list items
(`1. the order number;`) are never taken for headings. 56 PDF chunks became 284 (the corpus went
from 522 to 750 chunks, the longest chunk from 364 to 186 words).

Dev set, `section` against `page`:

| Retriever | MRR | Hit@3 | Recall@5 | Recall@10 |
| --- | --- | --- | --- | --- |
| BM25, page | 0.893 | 0.940 | 0.827 | 0.927 |
| BM25, section | 0.899 | 0.960 | 0.907 | 0.970 |
| Dense, page | 0.942 | 0.960 | 0.827 | 0.933 |
| Dense, section | 0.970 | 1.000 | 0.977 | 1.000 |

Recall@5 improves clearly for both (BM25 +0.080 [+0.030, +0.140], dense +0.150 [+0.053, +0.263]).
MRR is not clearly better (dense +0.028 [0.000, +0.083]). The "wrong item" question now finds
`POL-09` at rank 1 or 2 in both languages (before: not found in English, rank 9 in French).
**Decision: `section` is the default** (`CHUNKING` in `config.py`).

## 3. Experiment 2: BM25 parameters (tuning set, 48 configurations)

Baseline BM25 (`k1` 1.5, `b` 0.75, title and stemming on): MRR 0.689 [0.656, 0.723].

- **Title in the indexed text:** removing it costs MRR -0.029 [-0.046, -0.012]. Kept.
- **Stemming:** without it Hit@1 is higher (+0.038 [+0.002, +0.074]) but Recall@10 drops from
  0.767 to 0.706. Kept, because coverage matters when another retriever ranks the first place.
- **`b`:** 0.5, 0.75 and 0.9 give the same MRR (0.702 to 0.703).
- **`k1`:** the best configurations all have `k1` = 2.0. Against the baseline: MRR +0.014
  [+0.007, +0.022], Hit@1 +0.020 [+0.007, +0.036]. A small gain, selected among 48 tries.

**Decision: `k1` = 2.0, `b` = 0.75** (only one parameter changed). BM25 alone: MRR 0.703.

## 4. Experiment 3: hybrid retrieval (tuning set)

Reciprocal Rank Fusion of dense and BM25: each chunk gets `weight / (k + rank)` from every list it
appears in. Ranks are used, not scores, because BM25 scores (4 to 16) and cosine scores
(0.78 to 0.88) are not comparable.

| System | MRR [95% CI] | Hit@1 | Hit@3 | Recall@5 |
| --- | --- | --- | --- | --- |
| BM25 alone | 0.703 [0.670, 0.736] | 0.567 | 0.797 | 0.617 |
| Dense alone | 0.780 [0.751, 0.809] | 0.656 | 0.886 | 0.692 |
| Hybrid, equal weights, k 60 | 0.777 [0.749, 0.804] | 0.634 | 0.917 | 0.706 |
| Hybrid, dense x 2, k 10 (best of 15) | 0.794 [0.766, 0.820] | 0.661 | 0.913 | 0.714 |
| Hybrid, dense x 3, k 60 (chosen) | 0.793 [0.765, 0.819] | 0.658 | 0.920 | 0.712 |

- Equal weights are worse than dense alone on the first rank: BM25 is the weaker retriever
  (+0.016 MRR, +0.027 Hit@1 for the weighted version over the plain one, both clear).
- Dense weights 2 to 4 and `k` 10 to 60 all give MRR 0.791 to 0.794: a plateau. The middle was
  chosen (dense weight 3, `k` 60), not the best of 15.
- Against dense alone, the best setting gives Hit@3 +0.027 [+0.007, +0.049] and Recall@5 +0.022
  [+0.006, +0.038] (clear), and MRR +0.013 [-0.002, +0.030] (not clear).

## 5. Experiment 4: drop title-only chunks (data cleaning)

A query on the running service ("How can I return my headphones?") returned, at rank 2, a chunk
holding only the title of the audio product guide. Such a chunk matches any question that mentions
the topic of the title and gives a RAG model nothing to answer with. The loader now drops units with
fewer than 5 words besides the title: 20 units (10 per language), so the corpus is **730 chunks**
(365 per language).

Tuning set, before and after (BM25 and dense barely change; hybrid gains because BM25 no longer
pulls those chunks into the fusion):

| System | MRR before | MRR after | Hit@3 after | Recall@5 after |
| --- | --- | --- | --- | --- |
| BM25 | 0.703 | 0.702 | 0.797 | 0.617 |
| Dense | 0.780 | 0.781 | 0.884 | 0.692 |
| Hybrid (dense x 3, k 60) | 0.793 | 0.803 [0.776, 0.830] | 0.920 | 0.712 |

Hybrid minus dense after the cleaning: MRR +0.022 [+0.005, +0.039], Hit@3 +0.036 [+0.011, +0.062],
Recall@5 +0.020 [+0.002, +0.037] (clear); Hit@1 +0.025 [-0.004, +0.054] and Recall@10 +0.005
[-0.008, +0.018] (not clear). The filter was chosen for its effect on the returned chunks, not by
its score. The start-up of the service also runs a warm-up search, so the first request is as fast
as the others.

## 6. Final check on the test set (106 questions)

Pipeline as it ships: section chunks, title-only chunks dropped, BM25 `k1` 2.0, hybrid dense x 3, `k` 60.

| System | MRR [95% CI] | Hit@1 | Hit@3 | Precision@5 | Recall@5 | Recall@10 | MRR en | MRR fr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Task 6 baseline, BM25 (page chunks) | 0.706 [0.637, 0.772] | 0.575 | 0.821 | 0.325 | 0.564 | 0.761 | 0.722 | 0.693 |
| Task 6 baseline, dense (page chunks) | 0.859 [0.807, 0.904] | 0.755 | 0.953 | 0.392 | 0.665 | 0.830 | 0.877 | 0.844 |
| **BM25** | 0.709 [0.641, 0.773] | 0.566 | 0.830 | 0.338 | 0.595 | 0.764 | 0.744 | 0.678 |
| **Dense** | 0.856 [0.806, 0.903] | 0.745 | 0.962 | 0.413 | 0.731 | 0.868 | 0.887 | 0.829 |
| **Hybrid** | 0.849 [0.798, 0.897] | 0.736 | 0.953 | 0.417 | 0.731 | 0.878 | 0.903 | 0.800 |

A first check made before the title-only cleaning gave the same picture (dense 0.867, hybrid 0.854).

Dense minus BM25: MRR +0.147 [+0.082, +0.211], Hit@1 +0.179 [+0.085, +0.274], Hit@3 +0.132
[+0.047, +0.217], Recall@5 +0.136 [+0.066, +0.206], Recall@10 +0.104 [+0.053, +0.154]: all clear.
Hybrid minus dense: MRR -0.007 [-0.039, +0.023], Hit@1 -0.009 [-0.066, +0.047], Hit@3 -0.009
[-0.047, +0.019], Recall@5 +0.000 [-0.038, +0.040], Recall@10 +0.010 [-0.015, +0.038]: none clear.

MRR per intent:

| Intent | n | BM25 | Dense | Hybrid |
| --- | --- | --- | --- | --- |
| account_privacy | 8 | 0.750 | 1.000 | 0.938 |
| delivery_issue | 8 | 0.625 | 0.792 | 0.812 |
| human_support | 8 | 0.483 | 0.729 | 0.719 |
| order_change_cancel | 9 | 0.599 | 0.741 | 0.731 |
| order_tracking | 7 | 0.786 | 0.586 | 0.536 |
| payment_info | 9 | 0.766 | 0.944 | 0.944 |
| payment_issue | 8 | 0.747 | 0.875 | 0.938 |
| product_info | 9 | 0.897 | 0.895 | 0.895 |
| promotion_loyalty | 8 | 0.760 | 0.906 | 0.938 |
| refund_status | 7 | 0.552 | 1.000 | 1.000 |
| return_request | 8 | 0.649 | 0.812 | 0.812 |
| technical_support | 8 | 0.771 | 0.875 | 0.875 |
| warranty_claim | 9 | 0.790 | 0.944 | 0.870 |

Query time on one laptop CPU varies between runs with the load of the machine: BM25 2 to 5 ms, dense
about 190 to 440 ms, hybrid about 250 to 300 ms (the backend allows 3 s).

## 7. Reading the results

- **Dense retrieval is clearly better than BM25** on independent questions.
- **The tuning mostly improved coverage, not the first rank.** On the test set, dense Recall@5 goes
  from 0.665 to 0.731 and Recall@10 from 0.830 to 0.868, while MRR stays at 0.86 (0.859 to 0.856).
  Baseline and final runs use the same questions but separate runs: these are indications, not tested gains.
- **Document-level metrics reward useless chunks.** BM25 on `technical_support` fell from 0.938 to
  0.771 once the title-only chunks were dropped: a chunk holding only a product guide's title counted
  as a hit for an intent where every product guide is acceptable. The final numbers are the honest ones for RAG.
- **Hybrid against dense alone:** clear gains on the tuning set (MRR +0.022, Hit@3 +0.036), no
  difference on the test set (MRR -0.007 [-0.039, +0.023]). The test interval contains the tuning-set
  estimate, so the two sets are consistent with a small gain of about 0.02 that 106 questions cannot
  resolve.
- **Decision: the default mode is hybrid** (dense weight 3, BM25 weight 1, `k` 60), and the mode stays
  selectable (`bm25`, `dense`, `hybrid`) in the API. Reasons: a modest gain on the larger set, no sign
  of harm on the test set, little cost, and a lexical safety net for exact references (product codes,
  policy numbers), which few of our questions contain. Dense alone is an equally defensible default and
  should be reconsidered with an answer-level evaluation of the RAG pipeline.

## 8. Limits

- Metrics are at document level. They do not tell whether the retrieved chunk contains the answer,
  which is what the section chunking should improve. This needs a chunk-level check or the RAG evaluation.
- Tuning and test labels are at intent level (2 to 7 acceptable documents per question) and each test
  intent has only 7 to 9 questions.
- The tuning set comes from the NLP training data and may be less varied than real customer
  questions. Darija and order-specific questions are not evaluated.
- The BM25 and fusion settings are the best of 48 and 15 tries on the tuning set (before the title-only
  cleaning); the choices were made on plateaus and simple changes to limit that effect.
- The test set was used three times; the choices above were not based on its results.

## 9. Effect on the chunk schema

PDF documents now have `unit_type` `section`, `unit_id` `s0` to `sN` (`s0` is the title and scope)
and chunk ids such as `POL-09:en:pdf:s2:c1`. `section` holds the heading (`2. Wrong item`) and
`page` the page where the section starts. Documents and FAQ pairs are unchanged, except that the 20
units holding only a title are no longer indexed.

## 10. Reproduce

```
python -m ml.retrieval.tune_chunking
python -m ml.retrieval.tune_bm25
python -m ml.retrieval.tune_hybrid
python -m ml.retrieval.evaluation.evaluate --questions ml/retrieval/evaluation/test_set.jsonl --baseline dense
```
