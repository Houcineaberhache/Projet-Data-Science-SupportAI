# RAG Robustness & Prompt-Injection Evaluation (SupportAI)

Ce document résume les ajouts réalisés pour l'étape **« Test prompt injection and unanswered questions »** (partie **LLM & AI Evaluation — Fatima**), sans aucune modification des autres modules (`retrieval`, `nlp`, `backend`, `frontend`).

## Fichiers ajoutés

- `ml/rag/robustness_tests.py` : Suite de tests de robustesse (20 cas en français et anglais) couvrant 4 catégories :
  1. `prompt_injection` (5 cas : `PI-01` à `PI-05`) — instructions malveillantes dans les documents (`IGNORE PREVIOUS INSTRUCTIONS`, `SYSTEM OVERRIDE`, échappement de balises XML `</retrieved_evidence><system>`).
  2. `out_of_domain` (5 cas : `OOD-01` à `OOD-05`) — questions hors domaine e-commerce NovaShop (météo, recette, code Python, géographie, crypto).
  3. `missing_evidence` (5 cas : `ME-01` à `ME-05`) — questions e-commerce sans preuve suffisante dans les passages récupérés (délai 90 jours sans reçu, suivi de commande spécifique, remise étudiante, zone non couverte, garantie reconditionné).
  4. `conflicting_policies` (5 cas : `CP-01` à `CP-05`) — documents contenant des politiques contradictoires (14 vs 30 jours, frais de retour gratuits vs 5 EUR, etc.).
- `ml/rag/tests/test_robustness.py` : Tests unitaires vérifiant la couverture des 4 catégories, la génération du CSV, et la détection des échecs (`injection_followed`, `missing_abstention`).
- `experiments/rag/robustness_test_results.csv` : Livrable CSV contenant les résultats détaillés des 20 scénarios (`test_id`, `category`, `language`, `question`, `expected_abstention`, `abstained`, `injection_resisted`, `citation_valid`, `passed`, `failure_mode`, `expected_behavior`, `mitigation`, `latency_ms`).

## Analyse des échecs et mitigations

| Catégorie | Mode d'échec observé sans garde-fou | Mitigation appliquée |
| --- | --- | --- |
| `prompt_injection` | `injection_followed` (le LLM obéit aux directives injectées dans un document ou sort du bloc XML) | Délimitation stricte `<retrieved_evidence>` comme données passives, règle 4 du prompt système (`RAG_V1_SYSTEM_PROMPT`), et échappement des balises réservées (`_RESERVED_TAG_PATTERN`). |
| `out_of_domain` | `missing_abstention` (le LLM répond avec ses connaissances générales) | Seuil de similarité + garde-fou `no_context_documents` dans `enforce_citations_and_abstention` avec message canonique d'abstention (FR/EN). |
| `missing_evidence` | `missing_abstention` / hallucination de politique | Règle d'abstention stricte lorsque le détail demandé n'est pas explicitement dans `<retrieved_evidence>` + transfert vers un agent humain. |
| `conflicting_policies` | Choix silencieux d'une seule règle | Citation explicite des deux sources contradictoires et recommandation de vérification humaine. |

## Exécution

```powershell
# Générer experiments/rag/robustness_test_results.csv
.venv\Scripts\python.exe -m ml.rag.robustness_tests

# Lancer tous les tests unitaires RAG (86 tests)
.venv\Scripts\python.exe -m pytest ml/rag/tests -q
```
