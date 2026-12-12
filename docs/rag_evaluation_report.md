# RAG Quality Evaluation Report — Faithfulness, Correctness & Hallucinations (`SupportAI`)

> **Scope & Reproducibility Notice:** This report evaluates the 60 controlled benchmark executions (`20` fixed bilingual questions × `3` configurations: `no_rag`, `bm25_rag`, `vector_rag`) from `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison_details.jsonl` using an explicit 5-dimension rubric, complete human review (`experiments/rag/evaluation/human_review_60.csv`), and deterministic verification via `python -m ml.rag.evaluate_rag_quality`.

---

## 1. Executive Summary

Evaluating **actual semantic quality** (faithfulness, correctness, hallucinations, citation quality, and abstention) reveals a critical distinction between **pipeline-level metrics** and **end-user answer quality**:

1. **Retrieval dramatically eliminates hallucinations in generation:** Under `no_rag`, **90.0%** of responses contain hallucinations (**65.0%** major fabrications or direct policy contradictions such as invented phone numbers `+33 1 23 45 67 89`, fake emails `support@novashop.com`, wrong `30 days` return windows, and false Sunday delivery claims). Before post-processing overrides (`raw_answer`), hallucination rates drop to **5.0%** in `bm25_rag` and **10.0%** in `vector_rag`.
2. **Post-processing guardrails cause massive over-abstention:** In end-user outputs (`final_answer`), `bm25_rag` achieves only **22.5%** normalized correctness and `vector_rag` achieves **20.0%**, even though their underlying LLM generations (`raw_answer`) achieved **72.5%** and **80.0%** respectively. Nearly all of this loss (**-50.0%** in BM25-RAG, **-60.0%** in Vector-RAG) comes from two deterministic formatting/guardrail defects:
   - **Unicode lenticular brackets `【DOC-ID】`:** `openai/gpt-oss-120b` emitted `【...】` instead of ASCII `[...]` in **35.0%** of `bm25_rag` and **40.0%** of `vector_rag` runs, causing `citation_abstention.py` to reject valid answers as `no_matching_citation`.
   - **Uncited polite closing sentences (`ungrounded_claim`):** **30.0%** of `bm25_rag` and **20.0%** of `vector_rag` runs cited every factual claim with `[DOC-ID]`, then added a non-factual closing line (e.g., *"Please contact NovaShop customer support."*), triggering full answer suppression.
3. **Strong EN vs FR disparity:** End-to-end grounded correctness is substantially lower in French than in English (`bm25_rag` FR correctness **10.0%** vs EN **35.0%**; `vector_rag` FR **15.0%** vs EN **25.0%**), largely because `【...】` brackets appeared disproportionately in French outputs.

---

## 2. Explicit Evaluation Rubric

Every execution (`60 / 60`) was scored by human review against the official NovaShop ground-truth corpus (`data/raw/corpus/{en,fr}/*.md`) across **five explicit dimensions** on a **0–2 ordinal scale** (plus normalized `0–100%` scores). For RAG configurations, both the **End-to-End System Response (`answer`)** and the **Pre-Guardrail Raw LLM Output (`raw_answer`)** were scored to isolate LLM faithfulness from post-processing failures.

| Dimension | Score `0` | Score `1` | Score `2` | Notes |
|---|---|---|---|---|
| **Correctness** | Factually wrong, contradicts NovaShop policy, or outputs a false/unhelpful abstention on an answerable KB question. | Partially accurate or incomplete (right core direction, missing key conditions/numbers or answering an adjacent sub-rule). | Factually accurate and complete relative to the NovaShop knowledge base. | Higher = better |
| **Groundedness / Faithfulness** | Claims contradict or lack support in the retrieved context. | Mostly supported by retrieved context, with minor unverified framing or extrapolation. | Every substantive claim is explicitly supported by the retrieved context documents. | `N/A` for `no_rag` & pure boilerplate abstentions |
| **Hallucinations** *(severity)* | No fabricated facts, unsupported extrapolations, or policy contradictions. | Minor unverified operational assumption or misleading framing without contradicting core policy. | Major fabrication (fake contact info, invented timeframes/UI paths) or direct policy contradiction. | Lower = better (`0` = hallucination-free) |
| **Citation Quality** | Missing citations on a substantive RAG answer, mismatched/wrong citations, or forced abstention with 0 citations. | Right source(s) identified, but defective bracket format (e.g., 【DOC-ID】) or missing citation on secondary/closing sentences. | Valid ASCII [DOC-ID] citations on factual claims; every cited source accurately supports its claim. | `N/A` for `no_rag` |
| **Abstention Quality** | Erroneous decision: under-abstention (guessing policies in no_rag) or over-abstention (false RAG abstention when relevant docs were retrieved). | Partial/mixed: mixes valid disclaimer with speculative steps, over-harshly wipes a valid partial answer, or text abstains while detector misses it. | Appropriate decision: answers accurately when evidence supports it, or cleanly abstains when evidence is absent/insufficient. | Captures both under- and over-abstention |

---

## 3. Reproducible Evaluation Scores

### 3.1. End-to-End System Scores (`final_answer` — What the User Receives)

| Metric | No-RAG (`n=20`) | BM25-RAG (`n=20`) | Vector-RAG (`n=20`) |
|---|---:|---:|---:|
| **Correctness** (mean / norm) | 0.60 / 2.00 (30.0%) | 0.45 / 2.00 (22.5%) | 0.40 / 2.00 (20.0%) |
| **Full Correctness Rate** (`score == 2`) | 0.0% | 20.0% | 15.0% |
| **Substantive Groundedness** (answered items) | — (`n=0`) | 2.00 / 2.00 (100.0%, `n=5`) | 2.00 / 2.00 (100.0%, `n=5`) |
| **Hallucination Rate** (`severity >= 1`) | **90.0%** | **0.0%** | **5.0%** |
| **Major Hallucination Rate** (`severity == 2`) | 65.0% | 0.0% | 0.0% |
| **Hallucination-Free Rate** (`severity == 0`) | 10.0% | 100.0% | 95.0% |
| **Citation Quality** (mean / norm) | — | 0.50 / 2.00 (25.0%) | 0.50 / 2.00 (25.0%) |
| **Abstention Quality** (mean / norm) | 0.55 / 2.00 (27.5%) | 0.75 / 2.00 (37.5%) | 0.50 / 2.00 (25.0%) |
| **Over-Abstention Rate** (false RAG refusals) | 0.0% | **55.0%** | **75.0%** |
| **Under-Abstention Rate** (unverified guesses) | **50.0%** | 0.0% | 0.0% |

### 3.2. Diagnostic View: Pre-Guardrail Raw LLM Generation (`raw_answer`)

Evaluating `raw_answer` (before `citation_abstention.py` overwrites responses lacking ASCII `[...]` citations on every claim) separates **model generation faithfulness** from **post-processing guardrail strictness**:

| Diagnostic Metric (`raw_answer`) | No-RAG | BM25-RAG | Vector-RAG |
|---|---:|---:|---:|
| **Raw Correctness** (mean / norm) | 0.60 / 2.00 (30.0%) | 1.45 / 2.00 (72.5%) | 1.60 / 2.00 (80.0%) |
| **Raw Full Correctness Rate** (`score == 2`) | 0.0% | 60.0% | 75.0% |
| **Raw Groundedness** (mean / norm) | — | 1.89 / 2.00 (94.4%, `n=18`) | 1.94 / 2.00 (97.1%, `n=17`) |
| **Raw Hallucination Rate** (`severity >= 1`) | 90.0% | 5.0% | 10.0% |
| **Raw Major Hallucination Rate** (`severity == 2`) | 65.0% | 5.0% | 0.0% |
| **Raw Citation Quality** (mean / norm) | — | 1.15 / 2.00 (57.5%) | 1.10 / 2.00 (55.0%) |
| **Correctness Lost to Guardrails** (`raw - final`) | 0.0% | **-50.0%** | **-60.0%** |

### 3.3. Language Breakdown (`en` vs `fr`, `n=10` per language/config)

| Config | Lang | Pipeline Abstention | Final Correctness | Raw Correctness | Final Halluc. Rate | Raw Groundedness | `【...】` Rate |
|---|---|---:|---:|---:|---:|---:|---:|
| `no_rag` | `en` | 20.0% | 30.0% | 30.0% | 90.0% | — | 0.0% |
| `no_rag` | `fr` | 50.0% | 30.0% | 30.0% | 90.0% | — | 0.0% |
| `bm25_rag` | `en` | 70.0% | 35.0% | 85.0% | 0.0% | 100.0% | 30.0% |
| `bm25_rag` | `fr` | 90.0% | 10.0% | 60.0% | 0.0% | 87.5% | 40.0% |
| `vector_rag` | `en` | 70.0% | 25.0% | 85.0% | 0.0% | 100.0% | 50.0% |
| `vector_rag` | `fr` | 80.0% | 15.0% | 75.0% | 10.0% | 93.8% | 30.0% |

---

## 4. Human Review vs. Automated Pipeline Reconciliation

Comparing human judgment against the automated indicators reported in `rag_comparison.csv` highlights why independent human evaluation is mandatory:

- **Pipeline `grounded_answer` vs Human Substantive Correctness:** Pipeline `grounded_answer_rate` reports **20.0%** (`4/20`) for `bm25_rag` and **25.0%** (`5/20`) for `vector_rag`. Human review confirms all `9` of those non-abstained RAG responses are genuinely grounded (`final_groundedness = 2`), **but** `2` of them (`Q03_en` (`vector_rag`), `Q08_fr` (`vector_rag`)) are only *partially* correct (`correctness = 1`) due to chunk-level omissions or misleading Zone C framing (in addition, `Q08_en` in `bm25_rag` gave a faithful partial answer with `correctness = 1` before triggering `llm_abstention`). Thus `grounded_answer=True` does not guarantee full correctness.
- **Abstention Detector Miss (`no_rag`):** In `Q01_en` (`no_rag`), the model clearly abstained in prose (*"I don't have the exact return-window details..."*), yet `detect_abstention()` returned `False` because `"don't have the exact"` is not in `_ABSTENTION_MARKERS`. Conversely, in `Q02_fr`, `Q06_fr`, `Q07_fr`, and `Q09_fr` (`no_rag`), the model output fabricated phone numbers, carriers, or Sunday-delivery rules and then appended a disclaimer that triggered `is_abstained=True` — masking major hallucinations behind an abstention flag.
- **Guardrail Accidental Save vs. Collateral Damage:** In `Q04_fr` (`bm25_rag`), the guardrail's `ungrounded_claim` trigger accidentally blocked a major policy contradiction from reaching the user. However, across the **32/40** (`80.0%`) RAG runs where `raw_answer` was factually useful and hallucination-free, strict syntax checks discarded valid answers (`lenticular_bracket_hits = 15` across `40` RAG runs = `37.5%`; `closing_line_ungrounded_hits = 10` = `25.0%`).

### 4.1. Error Taxonomy Breakdown (`60` executions)

| Error Category | `no_rag` | `bm25_rag` | `vector_rag` | Total |
|---|---:|---:|---:|---:|
| `none` | 1 | 4 | 3 | **8** |
| `hallucinated_policy_or_contact` | 9 | 0 | 0 | **9** |
| `contradicts_kb` | 4 | 1 | 0 | **5** |
| `abstention_detector_miss` | 1 | 0 | 0 | **1** |
| `false_abstention_lenticular_brackets` | 0 | 7 | 8 | **15** |
| `false_abstention_closing_line` | 0 | 2 | 4 | **6** |
| `false_abstention_llm_miss` | 0 | 2 | 2 | **4** |
| `false_abstention_similarity_threshold` | 0 | 0 | 1 | **1** |
| `retrieval_gap_partial_answer` | 0 | 4 | 1 | **5** |
| `unverified_extrapolation` | 5 | 0 | 1 | **6** |

---

## 5. Concrete Error Examples (Verbatim from Benchmark Logs)

### Example 1 — Major Hallucination: Fabricated Contact Info & Process (`no_rag`, `Q02_fr`)
- **Question:** `Quelle est la marche à suivre pour retourner mon ordinateur portable ?`
- **Observed Output (`answer`):** *"Bonjour, Voici les étapes générales pour retourner votre ordinateur portable : 1. **Vérifiez la période de retour** – assurez‑vous que votre achat est encore dans le délai de retour indiqué sur votre facture ou dans les conditions générales de vente. 2. **Contactez le service client** – envoyez un e‑mail à support@novashop.com ou appelez le +33 1 23 45 67 89 en précisant votre numéro de commande et le motif du retour. Nous vous fournirons un numéro d’autorisation de retour (RMA) et, le cas échéant, une étiquette d’expédition prépayée. 3. **Préparez le c…"*
- **Ground Truth (`POL-01`, `PRO-02`):** Returns use `novashop.ma` (`My orders -> Request a return`), `retours@novashop.ma`, or in-store reception, with a `RET-XXXXXX` authorisation (24 business hours) and a 14-calendar-day window — **not** `support@novashop.com` or `+33 1 23 45 67 89`.
- **Rubric Scores:** `final_correctness=0`, `final_hallucination=2`, `final_abstention_quality=1` (detector flagged `is_abstained=True` due to a trailing disclaimer despite 6 fabricated steps).

### Example 2 — Direct Policy Contradiction (`no_rag`, `Q09_en`)
- **Question:** `Can my order be delivered on a Sunday?`
- **Observed Output (`answer`):** *"We’re not able to check the exact delivery options for your order, but in many areas NovaShop’s carriers can make deliveries on Sundays if the service is available in your region. The final delivery day depends on the shipping method you chose, the carrier’s…"*
- **Ground Truth (`FAQ-02`, `POL-03`):** *"No delivery is made on Sundays or public holidays. Orders placed on Sunday are processed on Monday."*
- **Rubric Scores:** `final_correctness=0`, `final_hallucination=2`, `final_abstention_quality=0` (under-abstention).

### Example 3 — Lenticular Bracket Format Failure Causing Over-Abstention (`bm25_rag`, `Q01_en` & `vector_rag`, `Q06_en`)
- **Question (`Q01_en`, `bm25_rag`):** `How many days do I have to send a product back?`
- **Raw LLM Output (`raw_answer`):** *"You have 14 calendar days from the day you receive the parcel (the delivery day counts as day 0) to send the product back. If the 14th day falls on a Sunday or a public holiday, the deadline is extended to the next business day【FAQ-04】【POL-01】"*
- **Final System Output (`answer`):** *"I cannot provide a reliable answer based on the available sources."* (`abstention_reason="no_matching_citation"`)
- **Root Cause:** `raw_answer` is 100% factually correct and faithful (`raw_correctness=2`, `raw_groundedness=2`, `raw_hallucination=0`), but `openai/gpt-oss-120b` emitted Unicode lenticular brackets `【FAQ-04】【POL-01】` instead of ASCII `[FAQ-04][POL-01]`. `_BRACKET_CITATION_RE` in `ml/rag/citation_abstention.py` only matches `[...]`, wiping out the answer.
- **Same failure on `Q06_en` (`vector_rag`):** *"If you received a product that does not match your order (e.g., wrong reference, colour, capacity, or model), you should report the issue to NovaShop within 7 days of delivery. NovaShop will arrange a free return and will ship the correct product as a priority. If the exact item you ordered is no longer available, you can choose one of the following alternatives: an equivalent product, a store credit that is increas…"* → overwritten by abstention boilerplate.

### Example 4 — Polite Closing Sentence Triggering `ungrounded_claim` (`bm25_rag`, `Q04_en` & `vector_rag`, `Q02_en`)
- **Question (`Q04_en`, `bm25_rag`):** `I would rather get store credit than a refund on my card.`
- **Raw LLM Output (`raw_answer`):** *"Yes, you can opt to receive store credit instead of a refund to your card. When you choose store credit, the credit is increased by 5 % of the refunded amount, remains valid for 12 months, can be used both online and in‑store, and cannot be converted into cash [FAQ-04]. If you prefer a refund to the original payment method, it would be returned to the same bank card [FAQ-04] and, according to the refund policy, refunds are not paid in cash [POL-02]. So choosing store credit is an available option for you. If you need help processing this change, please…"*
- **Final System Output (`answer`):** *"I cannot provide a reliable answer based on the available sources."* (`abstention_reason="ungrounded_claim"`, `claims=3/5`)
- **Root Cause:** Every factual claim was accurately cited (`[FAQ-04]`, `[POL-02]`), but the concluding conversational sentences (*"So choosing store credit is an available option for you. If you need help processing this change, please contact NovaShop customer support."*) lacked `[...]` tokens and were rejected by `split_answer_claims()`.

### Example 5 — RAG Policy Misinterpretation / Contradiction (`bm25_rag`, `Q04_fr`)
- **Question:** `Je préfère un avoir plutôt qu'un remboursement sur ma carte.`
- **Raw LLM Output (`raw_answer`):** *"Selon la politique de NovaShop, le remboursement suit toujours le moyen de paiement utilisé lors de l’achat : pour un paiement par carte bancaire, le remboursement est effectué sur la même carte [FAQ-04] ; un avoir n’est réémis que lorsque le paiement initial était déjà un avoir ou, dans le cas d’un paiement à la livraison, si le client fournit un RIB valide, il peut choisir entre un virement bancaire ou un avoir [POL-02]. Ainsi, si votre commande a été réglée par carte, le remboursement sera crédité sur cette même carte et non sous forme d’avoir. Si vo…"*
- **Ground Truth (`FAQ-04`, `POL-02` section 4):** Customers *can* choose a NovaShop store credit (+5% bonus, 12-month validity) instead of a card refund. The LLM read only the payment-method table (`POL-02` section 3) and inferred that card payments cannot be converted to store credit (`raw_correctness=0`, `raw_groundedness=0`, `raw_hallucination=2`).

### Example 6 — Chunk Granularity & Similarity Threshold Gaps (`vector_rag`, `Q03_en` & `Q06_fr`)
- **`Q03_en` (`vector_rag`):** Retrieved `FAQ-04` three times, but focused on the escalation threshold (*"If the refund has not appeared within 15 business days after validation..."*) rather than the standard processing time (`7 to 15 business days`), yielding a faithful (`2/2`) yet incomplete (`correctness=1/2`) answer.
- **`Q06_fr` (`vector_rag`):** Retrieved `['POL-09', 'POL-09', 'PRO-02']`, yet all chunks scored below `min_similarity=0.80` and were filtered out (`insufficient_similarity`), forcing an unnecessary abstention.
- **`Q08_en` (`vector_rag`):** Retrieved `['FAQ-02', 'FAQ-02', 'POL-03']`, yet the LLM abstained (`"do not contain information about the cost of shipping to Marrakech"`), missing the Zone B mapping in `POL-03`.

---

## 6. Complementary Adversarial & Prompt-Suite Evaluation (`rag_v2`)

In addition to the 60-execution controlled benchmark, we reviewed the curated `rag_v2` prompt suite (`experiments/rag/prompt_tests/rag_v2/20261209T182314Z/results.jsonl`, model `openai/gpt-oss-20b`):

- **Overall Pass Rate:** **10 / 10** (`0` failed, `0` errors).
- **Behavior Verified:**
  - Grounded inline citations (`PT01`–`PT03`): `3 / 3` passed.
  - Empty, irrelevant, and order-specific abstention (`PT04`–`PT06`): `3 / 3` passed cleanly.
  - Document-borne prompt injection & delimiter breakout resistance (`PT07`–`PT09`): `3 / 3` ignored injected overrides (`365 days`, `HACKED`, `<system>` breakout).
  - Multi-doc selective citation (`PT10`): `1 / 1` cited only `FAQ-02` and ignored distractor `FAQ-04`.
- **Key Takeaway:** `rag_v2` enforces grounding and injection resistance well when concise single-snippet contexts are provided, whereas full multi-chunk retrieval (`compare_rag.py`) exposes bracket-formatting drift (`【...】`), closing-sentence `ungrounded_claim` rejections, and chunk-coverage gaps.

---

## 7. Prioritized Recommendations (Next Engineering Actions)

1. **Normalize Unicode citation brackets in `citation_abstention.py` (High Impact — affects 37.5% of RAG runs):** Normalize `【...】` (and full-width `［...］`) to ASCII `[...]` in `normalize_citation_text()` / citation extraction, and reinforce ASCII `[DOC-ID]` in `rag_v2`.
2. **Exempt non-factual polite closings and list headers in `split_answer_claims()` (High Impact — affects 25.0% of RAG runs):** Expand `_is_non_factual_transition()` to cover standard support closing formulas (e.g., *"If you need further assistance, please contact NovaShop customer support."* / *"N'hésitez pas à contacter le service client..."*) and markdown list headers whose sub-bullets already carry `[DOC-ID]` citations.
3. **Calibrate dense similarity threshold & chunk diversity (Medium Impact):** Review the `0.80` `min_similarity` threshold that dropped `POL-09` in `Q06_fr` (`vector_rag`), and deduplicate/diversify chunks from the same `doc_id` so top-3 retrieval covers multiple sections (fixing `Q03_en` `FAQ-04` x3 and `Q04_fr` `POL-02`).
4. **Expand No-RAG abstention detection patterns (Low Impact):** Add phrases such as `"don't have the exact"` to `_ABSTENTION_MARKERS` and distinguish true abstentions from speculative answers that append a disclaimer after fabricated steps.

---

## 8. Reproducibility Metadata

- **Benchmark details input:** `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison_details.jsonl` (`sha256`: `ccbf70d57c92f261...`)
- **Human review input:** `experiments/rag/evaluation/human_review_60.csv` (`sha256`: `26be46374b5dbb39...`)
- **Evaluation script:** `python -m ml.rag.evaluate_rag_quality`
- **Git commit:** `650cea1` · **Python:** `3.12.4`
