# Guide des modifications et ajouts — Évaluation de la qualité RAG (`ml/rag`)

Ce guide récapitule l'ensemble des fichiers ajoutés et modifiés pour réaliser la tâche **Evaluate faithfulness, correctness and hallucinations** (`Use explicit rubric for correctness, groundedness, hallucinations, citation quality, and abstention; include human review. Acceptance: reproducible scores and error examples. Expected deliverable: rag_evaluation_report.md`).

**Périmètre strict respecté :** seules les parties **`ml/rag/`**, **`experiments/rag/`** et **`docs/`** ont été ajoutées ou mises à jour. **Aucune modification** n'a été apportée aux dossiers des autres membres de l'équipe (`backend/`, `frontend/`, `mcp/`, `ml/nlp/`, `ml/retrieval/`, `scripts/`, `data/`, `tests/`), ni au code du pipeline RAG déjà validé (`citation_abstention.py`, `prompts.py`, `pipeline.py`, `compare_rag.py`).

---

## 1. Fichiers ajoutés et modifiés

### 1.1. Fichiers ajoutés (12)

| Fichier | Rôle |
|---|---|
| `experiments/rag/evaluation/human_review_60.csv` | Grille d'annotation humaine complète des **60 exécutions** (`20` questions × `3` configurations : `no_rag`, `bm25_rag`, `vector_rag`) issues de `controlled_120b_retry3_20q_20261212`, évaluant à la fois la réponse finale (`final_*`) et la génération brute avant garde-fou (`raw_*`), avec taxonomie d'erreurs et notes justificatives vérifiées sur le corpus `data/raw/corpus/`. |
| `ml/rag/evaluate_rag_quality.py` | Module et CLI reproductible (`python -m ml.rag.evaluate_rag_quality`) qui valide les annotations via Pydantic (`HumanReviewRecord`), exécute des diagnostics déterministes (`【...】`, phrases de clôture sans citation, sur-/sous-abstention), agrège les scores par configuration et par langue, et génère les artefacts ainsi que `rag_evaluation_report.md`. |
| `ml/rag/tests/test_evaluate_rag_quality.py` | Suite de **6 tests unitaires et CLI** couvrant la validation stricte du schéma de la grille, la détection de doublons/écarts de clés, les diagnostics automatiques, la reproductibilité exacte entre deux exécutions sur les 60 items réels, et l'exécution CLI hors ligne. |
| `docs/rag_evaluation_report.md` | **Livrable principal attendu (`rag_evaluation_report.md`)** : grille explicite 0–2, scores reproductibles (`final_answer` vs `raw_answer` et ventilation EN/FR), réconciliation métriques pipeline vs revue humaine, taxonomie d'erreurs, 6 exemples d'erreurs verbatim, synthèse `rag_v2` et recommandations priorisées. |
| `docs/rag_evaluation_guide.md` | Présent guide récapitulant les ajouts, modifications, commandes de reproduction et résultats de tests. |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/summary.json` | Résumé JSON structuré des scores agrégés, empreintes SHA-256 des entrées, ventilation par langue, taxonomie d'erreurs et synthèse `prompt_tests`. |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/scores_by_config.csv` | Tableau CSV des scores et taux par configuration (`no_rag`, `bm25_rag`, `vector_rag`). |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/scores_by_language.csv` | Tableau CSV des scores ventilés par configuration et par langue (`en`, `fr`). |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/error_breakdown.csv` | Répartition CSV des catégories d'erreurs sur les 60 exécutions. |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/evaluated_items.jsonl` | Export JSONL détaillé combinant les 60 enregistrements du benchmark, les notes humaines et les indicateurs diagnostiques par item. |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/settings.json` | Métadonnées de reproductibilité (chemins d'entrée, commit Git, version Python, horodatage UTC). |
| `experiments/rag/evaluation/controlled_120b_retry3_20q_20261212/rag_evaluation_report.md` | Copie générée du rapport dans le dossier d'expérience horodaté/nommé. |

### 1.2. Fichier modifié (1)

| Fichier | Nature de la modification |
|---|---|
| `ml/rag/README.md` | Mise à jour de l'arborescence (`evaluate_rag_quality.py`, `test_evaluate_rag_quality.py`), du résultat de la suite de tests (`83 passed`) et du statut de la **Task 2** avec les chemins du livrable et de la commande de reproduction. |

---

## 2. Grille d'évaluation explicite (5 dimensions)

Chaque réponse est évaluée sur une échelle ordinale `0–2` (et normalisée `0–100%`) par rapport au corpus de vérité terrain (`data/raw/corpus/{en,fr}/*.md`) :

1. **Correctness (`0–2`)** : exactitude factuelle et complétude par rapport aux politiques NovaShop (`0` = faux/contradiction ou fausse abstention sur question couverte ; `1` = partiel/incomplet ; `2` = exact et complet).
2. **Groundedness / Faithfulness (`0–2`, `N/A` pour `no_rag` et abstentions pures)** : fidélité stricte des affirmations aux documents récupérés.
3. **Hallucinations (`0–2` sévérité, `0` = sans hallucination)** : `0` = aucune invention ; `1` = extrapolation mineure non vérifiée ; `2` = fabrication majeure (ex. faux téléphone/email) ou contradiction directe du corpus.
4. **Citation Quality (`0–2`, `N/A` pour `no_rag`)** : `2` = citations `[DOC-ID]` ASCII valides et pertinentes ; `1` = bonne source mais format `【...】` défectueux ou phrase de clôture non citée ; `0` = citations absentes, erronées ou abstention forcée.
5. **Abstention Quality (`0–2`)** : mesure la justesse de la décision d'abstention (`0` = sous-abstention en `no_rag` ou sur-abstention en RAG ; `1` = mixte/partiel ; `2` = décision appropriée).

---

## 3. Principaux résultats obtenus

| Configuration | Final Correctness | Raw Correctness (`raw_answer`) | Final Halluc. Rate | Raw Halluc. Rate | Raw Groundedness | Over-Abstention Rate |
|---|---:|---:|---:|---:|---:|---:|
| `no_rag` (`n=20`) | 30.0% (`0.60/2`) | 30.0% (`0.60/2`) | **90.0%** (65.0% maj.) | 90.0% | — | 0.0% (50.0% under-abst.) |
| `bm25_rag` (`n=20`) | 22.5% (`0.45/2`) | **72.5%** (`1.45/2`) | **0.0%** | **5.0%** | **94.4%** (`n=18`) | **55.0%** |
| `vector_rag` (`n=20`) | 20.0% (`0.40/2`) | **80.0%** (`1.60/2`) | **5.0%** (0.0% maj.) | **10.0%** | **97.1%** (`n=17`) | **75.0%** |

- **Constat majeur :** La recherche documentaire réduit massivement les hallucinations (de **90.0%** en `no_rag` à **5.0%–10.0%** en génération brute RAG), mais le post-traitement `citation_abstention.py` supprime **55%–75%** des réponses RAG à cause de deux défauts techniques identifiés et documentés avec exemples verbatim dans `docs/rag_evaluation_report.md` :
  1. Crochets lenticulaires Unicode `【DOC-ID】` au lieu de `[DOC-ID]` (`15/40` exécutions RAG = **37.5%**).
  2. Phrases de clôture conversationnelles non citées déclenchant `ungrounded_claim` (`10/40` exécutions RAG = **25.0%**).

---

## 4. Commandes de reproduction et de vérification

Depuis la racine du dépôt :

```bash
# 1. Reproduire tous les scores et régénérer le rapport + artefacts CSV/JSON
python -m ml.rag.evaluate_rag_quality

# 2. Exécuter toute la suite de tests RAG (incluant la reproductibilité de l'évaluation)
python -m pytest -q ml/rag/tests

# 3. Vérifier qu'aucun dossier d'un autre membre d'équipe n'a été modifié
git status
```

**Résultat observé après les dernières modifications :**
- `python -m pytest -q ml/rag/tests` : **83 passed in 2.00s**
- `python -m ml.rag.evaluate_rag_quality` : code de sortie `0`, `60/60` items validés et agrégés sans erreur.
