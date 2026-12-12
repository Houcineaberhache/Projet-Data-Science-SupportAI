# Guide — Comparaison No-RAG, BM25-RAG et Vector-RAG (`ml/rag`)

Ce guide décrit l'implémentation et les résultats de la tâche **Compare no-RAG, BM25-RAG and vector-RAG**.

**Objectif :** comparer trois configurations de génération de réponses, dans des conditions expérimentales contrôlées, afin d'observer leurs différences en matière de couverture documentaire, de citations, d'abstention, de latence et de consommation de tokens.

**Livrable principal :** `rag_comparison.csv`

**Périmètre des modifications :** `ml/rag/`, `experiments/rag/` et `docs/`. Aucune modification n'est apportée aux dossiers d'équipe suivants : `backend/`, `frontend/`, `mcp/`, `ml/nlp/`, `ml/retrieval/`, `scripts/`, `data/` et `tests/`.

---

## 1. Protocole expérimental contrôlé

L'objectif est de comparer les trois configurations sur les mêmes questions fixes et avec les mêmes paramètres de génération (`GenerationSettings`).

| Configuration | Mode de récupération | Prompt |
| --- | --- | --- |
| `no_rag` | Aucun contexte documentaire (`none`) | `no_rag_v1` |
| `bm25_rag` | Recherche lexicale BM25 (`mode="bm25"`, `top_k=3`) | `rag_v2` |
| `vector_rag` | Recherche vectorielle dense (`mode="dense"`, `top_k=3`) | `rag_v2` |

L'option CLI `--include-hybrid` permet également d'ajouter `hybrid_rag` avec `mode="hybrid"`. Cette configuration n'est pas incluse dans le benchmark principal présenté ici.

### 1.1 Paramètres du benchmark réel du 12/12/2026

- Jeu de questions fixe : `experiments/rag/comparison/dev_set/dev_set_20q_after_citation_fixes.jsonl`.
- Nombre de questions : 20.
- Configurations comparées : `no_rag`, `bm25_rag`, `vector_rag`.
- Nombre total d'exécutions : 60.
- Modèle principal : `openai/gpt-oss-120b`.
- Modèle de secours : `openai/gpt-oss-120b`.
- Provider : Groq.
- Température : `0`.
- `top_p` : `1`.
- `max_tokens` : `1024`.
- Seed : `42`.
- Timeout : `60` secondes.
- `top_k` : `3`.
- Seuil de similarité : `0.80`.

Les trois configurations utilisent les mêmes paramètres de génération. Le mode de récupération et le prompt sont les principales différences expérimentales.

### 1.2 Gestion des retries

Deux mécanismes de retry sont à distinguer :

**Retry externe de `compare_rag.py` :**
- `--max-retries 0`
- `--retry-wait 0`

Ces paramètres désactivent les nouvelles tentatives du wrapper de comparaison pour ce benchmark.

**Retry interne du client LLM (`llm_client.py`) :**
- Maximum de 3 tentatives.
- Attente initiale de 2 secondes.
- Backoff exponentiel.
- Attente maximale de 30 secondes.
- Jitter de 0 à 1 seconde.
- Prise en charge de `Retry-After` au format numérique et HTTP-date.

Les retries internes restent actifs même lorsque `--max-retries 0` est utilisé.

---

## 2. Fichiers ajoutés et modifiés

| Fichier | Rôle |
| --- | --- |
| `ml/rag/compare_rag.py` | Orchestrateur CLI et fonction `run_rag_comparison()` exécutant les trois configurations sur les mêmes questions et paramètres. Gère les erreurs transitoires et l'export des résultats. |
| `ml/rag/tests/test_compare_rag.py` | Tests unitaires et CLI vérifiant le comportement de la comparaison, les métriques, les paramètres et le mode `--dry-run`. |
| `ml/rag/llm_client.py` | Client LLM avec gestion des retries internes et de l'en-tête `Retry-After`. |
| `ml/rag/tests/test_no_rag_baseline.py` | Tests du client et du comportement de génération sans RAG. |
| `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison.csv` | Résultats agrégés du benchmark réel du 12/12/2026. |
| `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison_details.jsonl` | Détails des résultats pour chaque question et chaque configuration. |
| `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison_questions.csv` | Résultats détaillés question par question. |
| `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/settings.json` | Paramètres de reproductibilité de l'exécution. |
| `experiments/rag/comparison/controlled_120b_retry3_20q_20261212/summary.json` | Résumé structuré des métriques par configuration. |
| `docs/rag_comparison_guide.md` | Présent guide. |

### 2.1 Artefacts générés par exécution

Chaque exécution dans `experiments/rag/comparison/<dataset>/<UTC_TIMESTAMP>/` produit :

1. `rag_comparison.csv` : tableau comparatif agrégé, avec une ligne par configuration.
2. `rag_comparison_questions.csv` : résultats détaillés pour chaque question et chaque configuration.
3. `rag_comparison_details.jsonl` : enregistrements complets comprenant les réponses, sources, IDs récupérés, latences, tokens et erreurs.
4. `settings.json` : paramètres de reproductibilité, sans clé API.
5. `summary.json` : résumé structuré des résultats.

L'option `--no-canonical-csv` désactive la copie vers le CSV canonique. Dans ce cas, les résultats restent disponibles dans le dossier de l'exécution.

---

## 3. Métriques de comparaison

Les métriques de cette étape servent à comparer le comportement opérationnel des trois configurations. Elles ne constituent pas, à elles seules, une évaluation indépendante de la qualité factuelle des réponses.

### 3.1 Réponses et couverture

- `answer_rate` : proportion de résultats comptabilisés comme des réponses.
- `abstention_rate` : proportion de réponses classées comme abstentions.
- `grounded_answer_rate` : proportion de réponses classées comme ancrées selon la logique du pipeline.
- `retrieval_hit_rate` : proportion de questions pour lesquelles au moins un document pertinent a été récupéré.
- `retrieval_recall_at_k` : couverture des documents pertinents dans les `k` documents récupérés.
- `claim_grounding_rate` : indicateur de rattachement des affirmations aux sources, selon le mécanisme `attach_source_ids_to_claims`.
- `grounded_rate_en` et `grounded_rate_fr` : indicateurs de grounding ventilés par langue.

### 3.2 Citations

- `citation_rate` : proportion de réponses contenant au moins une citation.
- `citation_hit_rate` : proportion de réponses citant au moins un document présent dans `relevant_doc_ids`.
- `citation_precision` : proportion des documents cités qui sont pertinents.
- `citation_recall` : couverture des documents pertinents par les citations.
- `avg_citations_per_answer` : nombre moyen de citations par réponse.
- `avg_sources_returned` : nombre moyen de sources retournées.
- `citation_hit_rate_en` et `citation_hit_rate_fr` : résultats ventilés par langue.

### 3.3 Performance et consommation

- `mean_retrieval_ms` : temps moyen de récupération.
- `mean_generation_ms` : temps moyen de génération.
- `mean_latency_ms` : latence moyenne mesurée par le pipeline.
- `median_latency_ms` : latence médiane.
- `p95_latency_ms` : 95e percentile de latence.
- `mean_total_tokens` : nombre moyen de tokens.
- `total_tokens_sum` : nombre total de tokens.
- `fallback_rate` : proportion de résultats ayant utilisé le modèle de secours.

**Important :** les métriques de grounding et de citations sont des indicateurs techniques calculés par le pipeline. Elles ne permettent pas de conclure seules qu'une réponse est correcte, fidèle à toutes ses sources ou exempte d'hallucinations.

---

## 4. Commandes d'exécution

### 4.1 Test hors ligne (`--dry-run`)

Ce mode vérifie le fonctionnement de l'orchestrateur et de la génération des artefacts, sans constituer un benchmark réel de la qualité des modèles.

```bash
python -m ml.rag.compare_rag --dry-run --limit 5 --out-dir results/rag_comparison_dry
```

Les métriques issues du mode `--dry-run` ne doivent pas être présentées comme des résultats expérimentaux réels.

### 4.2 Exécution réelle

Prérequis :
- Service Retrieval disponible si nécessaire à l'exécution des configurations RAG.
- Clé API du fournisseur LLM configurée dans `.env`.
- Jeu de questions annoté disponible.

Exemple de commande pour reproduire le benchmark du 12/12/2026 :

```bash
python -m ml.rag.compare_rag --questions experiments/rag/comparison/dev_set/dev_set_20q_after_citation_fixes.jsonl --out-dir experiments/rag/comparison/controlled_120b_retry3_20q_20261212 --no-canonical-csv --primary-model openai/gpt-oss-120b --fallback-model openai/gpt-oss-120b --temperature 0 --top-p 1 --seed 42 --max-retries 0 --retry-wait 0 --sleep 2 --timeout 60
```

Cette commande correspond à l'exécution réelle utilisée pour les résultats présentés ci-dessous.

---

## 5. Résultats du benchmark réel du 12/12/2026

Le benchmark comprend 20 questions fixes exécutées sur les trois configurations, soit 60 exécutions.

**Résultat global : 60 réussites et 0 échec final.**

| Métrique | No-RAG | BM25-RAG | Vector-RAG |
| --- | ---: | ---: | ---: |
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

*Les tirets indiquent une métrique non applicable ou non renseignée pour la configuration concernée.*

### 5.1 Interprétation des résultats

**Couverture documentaire**

- `no_rag` ne récupère aucun document, ce qui est normal puisqu'il n'utilise pas de système de récupération.
- `bm25_rag` obtient un `retrieval_hit_rate` de 0.95.
- `vector_rag` obtient un `retrieval_hit_rate` de 1.00.

Vector-RAG récupère donc au moins un document pertinent pour davantage de questions que BM25-RAG. En revanche, BM25 obtient un `retrieval_recall_at_k` légèrement supérieur : 0.70 contre 0.6917.

**Abstention et grounding**

- No-RAG : 35 % d'abstentions.
- BM25-RAG : 80 % d'abstentions.
- Vector-RAG : 75 % d'abstentions.

Les taux élevés d'abstention des configurations RAG montrent que la récupération de documents ne garantit pas automatiquement la production d'une réponse exploitable et suffisamment ancrée.

Les résultats sont également influencés par les mécanismes de validation et d'abstention du pipeline.

**Citations**

- BM25-RAG obtient un `citation_hit_rate` de 0.20.
- Vector-RAG obtient un `citation_hit_rate` de 0.25.
- No-RAG ne dispose pas de citations documentaires.

Ces résultats montrent que la présence de documents récupérés ne garantit pas qu'ils seront correctement cités dans la réponse.

**Latence**

- No-RAG : environ 854 ms.
- BM25-RAG : environ 1534 ms.
- Vector-RAG : environ 3659 ms.

BM25-RAG présente la latence moyenne la plus faible parmi les deux configurations RAG. Vector-RAG présente une génération nettement plus lente dans cette exécution.

**Consommation de tokens**

Les configurations RAG consomment davantage de tokens que No-RAG, ce qui est cohérent avec l'ajout de contexte documentaire dans les prompts.

### 5.2 Limites d'interprétation

Ces résultats doivent être interprétés dans le contexte précis de ce benchmark :

- Le jeu contient 20 questions seulement.
- Les résultats dépendent du modèle, du fournisseur et des paramètres utilisés.
- Les métriques de grounding et de citations sont calculées automatiquement.
- Le benchmark ne comporte pas encore de notation humaine indépendante de chaque réponse.
- Le benchmark ne constitue pas une mesure complète de la faithfulness, de la correctness ou des hallucinations.

Il ne faut donc pas conclure que Vector-RAG est globalement plus fiable que BM25-RAG uniquement à partir de son taux de récupération documentaire.

---

## 6. Tests et validation technique

Les tests du dossier `ml/rag/tests/` ont été exécutés après les modifications du client LLM et des tests associés.

Commande :

```bash
pytest -q ml/rag/tests
```

Résultat obtenu :

```text
77 passed in 2.67s
```

Ce résultat confirme que les tests présents dans ce dossier passent. Il ne remplace pas une évaluation indépendante de la qualité des réponses.

---

## 7. Conclusion de la tâche

La tâche **Compare no-RAG, BM25-RAG and vector-RAG** est réalisée.

Les trois configurations ont été exécutées sur les mêmes 20 questions et avec les mêmes paramètres de génération.

Le benchmark a produit :
- 60 exécutions réussies.
- 0 échec final.
- Un CSV comparatif agrégé.
- Des résultats détaillés par question.
- Un fichier de paramètres reproductibles.
- Un résumé JSON.

**Livrable principal :**

`experiments/rag/comparison/controlled_120b_retry3_20q_20261212/rag_comparison.csv`

---

## 8. Distinction avec la prochaine tâche : évaluation de la qualité des réponses

La tâche actuelle et la prochaine tâche sont deux étapes distinctes du projet.

### Tâche 1 — Comparaison des architectures (ce guide)

**Compare no-RAG, BM25-RAG and vector-RAG**

Objectif : comparer les architectures et leur comportement opérationnel.

Livrable :

`rag_comparison.csv`

### Tâche 2 — Évaluation de la fiabilité des réponses (à réaliser séparément)

**Evaluate faithfulness, correctness and hallucinations**

Objectif : évaluer la qualité réelle des réponses générées, notamment :

| Critère | Question d'évaluation |
| --- | --- |
| Correctness | La réponse est-elle factuellement correcte ? |
| Faithfulness | Les affirmations sont-elles fidèles aux documents sources ? |
| Hallucinations | La réponse contient-elle des informations inventées ou non justifiées ? |
| Citation quality | Les citations soutiennent-elles réellement les affirmations ? |
| Abstention | Le système s'abstient-il correctement lorsque les informations sont insuffisantes ? |

Cette deuxième tâche nécessitera une grille d'évaluation explicite, des exemples d'erreurs, des scores reproductibles et une validation humaine.

**Livrable prévu :** `rag_evaluation_report.md`.

Les résultats du présent benchmark pourront servir de base pour sélectionner les réponses à évaluer, mais les scores de la deuxième tâche devront être calculés séparément.

**Conclusion générale :** la comparaison des trois architectures est terminée. L'évaluation indépendante de la faithfulness, de la correctness et des hallucinations constitue la prochaine étape du projet.