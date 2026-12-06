# Guide des ajouts et vérifications — Basic Generation Service & No-RAG Baseline

Ce document récapitule l'ensemble des fichiers ajoutés et modifiés pour la tâche **Build basic generation service without RAG** (rôle **LLM & AI Evaluation Engineer**), leur architecture dans la version finale du code, ainsi que les étapes pour tout vérifier.

---

## 1. Fichiers ajoutés et modifiés

### Fichier modifié (1)

| Fichier | Rôle de la modification |
|---|---|
| `.env.example` | Documentation des variables d'environnement LLM : `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_PRIMARY_MODEL=openai/gpt-oss-20b` et `LLM_FALLBACK_MODEL=openai/gpt-oss-120b`. |

### Fichiers ajoutés (12)

| Fichier | Rôle |
|---|---|
| `ml/rag/__init__.py` | Déclare `ml/rag` comme package Python. |
| `ml/rag/config.py` | Centralise les chemins (`DEFAULT_DEV_QUESTIONS`, `DEFAULT_TEST_QUESTIONS`, `EXPERIMENTS_DIR`), les modèles par défaut (`openai/gpt-oss-20b` / `openai/gpt-oss-120b`), le chargement de `.env` et `resolve_provider_config()`. |
| `ml/rag/prompts.py` | Définit les prompts No-RAG versionnés (`NO_RAG_PROMPT_VERSION = "no_rag_v1"`), `build_no_rag_messages()` (avec rejet des questions vides) et `export_prompt_spec()`. |
| `ml/rag/llm_client.py` | Implémente `OpenAICompatibleLLMClient` (`httpx`), `GenerationSettings` (`extra="forbid"`), `_validate_messages()`, gestion sécurisée des erreurs HTTP/timeout/JSON et routage automatique Primary → Fallback. |
| `ml/rag/baseline_no_rag.py` | Fournit le CLI `python -m ml.rag.baseline_no_rag` avec validation des arguments (`_validate_run_args`), protection contre l'écrasement (`_make_output_dir`), support `--dry-run` et sauvegarde des 5 artefacts. |
| `ml/rag/api/__init__.py` | Déclare le package de l'API FastAPI. |
| `ml/rag/api/main.py` | Service FastAPI avec `lifespan` (`app.state.llm_client`), endpoints `GET /health` et `POST /generate`, validation stricte de `GenerateRequest` (`extra="forbid"`, `context_documents` accepté et ignoré) et détection d'abstention `detect_abstention()`. |
| `ml/rag/conftest.py` | Ajoute la racine du dépôt au `sys.path` pour exécuter `pytest` directement. |
| `ml/rag/requirements.txt` | Dépendances du module : `fastapi`, `httpx`, `pydantic`, `python-dotenv`, `uvicorn`. |
| `ml/rag/README.md` | Documentation technique et commandes d'utilisation du module `ml/rag`. |
| `ml/rag/tests/__init__.py` | Déclare le package des tests. |
| `ml/rag/tests/test_no_rag_baseline.py` | Suite de **9 tests unitaires** couvrant prompts, client LLM, fallback, erreurs, artefacts baseline, `--dry-run`, contrat backend et détection d'abstention EN/FR. |

---

## 2. Architecture et détails de la version finale

### 2.1. Client LLM — Primary / Fallback (`ml/rag/llm_client.py`)

Le client envoie les requêtes vers l'endpoint OpenAI-compatible `/chat/completions` (Groq par défaut : `https://api.groq.com/openai/v1`).

| Paramètre | Valeur par défaut |
|---|---|
| `primary_model` | `openai/gpt-oss-20b` |
| `fallback_model` | `openai/gpt-oss-120b` |
| `temperature` | `0.0` |
| `top_p` | `1.0` |
| `max_tokens` | `512` |
| `seed` | `42` |
| `timeout_seconds` | `30.0` |

Points clés de la version finale :
- `_validate_messages()` vérifie avant l'envoi que `messages` est non vide, avec des rôles valides et un contenu texte non vide.
- En cas d'échec du modèle principal (`LLMClientError` : HTTP 4xx/5xx, timeout, erreur réseau, JSON invalide, réponse vide), le client bascule automatiquement sur `openai/gpt-oss-120b` et trace `used_fallback` et `fallback_reason`.
- Les erreurs HTTP n'exposent pas le corps brut de réponse du fournisseur afin d'éviter toute fuite d'informations sensibles.

### 2.2. Reproductibilité & Baseline (`ml/rag/prompts.py`, `ml/rag/baseline_no_rag.py`)

- Version du prompt fixée à `NO_RAG_PROMPT_VERSION = "no_rag_v1"`.
- Le prompt système demande au modèle de répondre dans la langue du client (EN ou FR), de ne jamais prétendre avoir consulté la base interne ou les commandes, et d'indiquer explicitement ce qu'il ne peut pas confirmer au lieu d'inventer des règles.
- `baseline_no_rag.py` crée par défaut un sous-dossier horodaté dans `experiments/rag/no_rag_baseline/<dataset>/<YYYYMMDDTHHMMSSZ>/`. Si `--out-dir` est fourni et contient déjà des fichiers, le script lève `FileExistsError` pour ne jamais écraser une expérience existante.
- Chaque question en échec est consignée individuellement dans `outputs.jsonl` (`used_fallback: null`, `error: "..."`) sans interrompre le reste du lot.

### 2.3. Service FastAPI sans RAG (`ml/rag/api/main.py`)

| Méthode | Endpoint | Fonction |
|---|---|---|
| `GET` | `/health` | Statut du service, mode `no_rag`, provider, `api_key_configured`, modèles et `prompt_version`. |
| `POST` | `/generate` | Génère une réponse sans recherche documentaire. |

Détails de la version finale :
- **Cycle de vie (`lifespan`) :** crée `app.state.llm_client` au démarrage et ferme proprement le client HTTP à l'arrêt.
- **Contrat d'entrée (`GenerateRequest`) :** `model_config = ConfigDict(extra="forbid")`, valide que `question` n'est pas uniquement composée d'espaces, et accepte `context_documents: list[SourceDocument]` (pour compatibilité avec `backend/schemas/rag.py::RAGRequest`), tout en l'ignorant en mode `no_rag` (`sources=[]`).
- **Détection d'abstention (`detect_abstention`) :** normalise les apostrophes typographiques (`\u2019`, `\u2018`, `\u02bc` → `'`) et les espaces multiples, puis compare contre une liste de marqueurs explicites en anglais et en français (incluant notamment `"i don't have access"`, `"i can't confirm"`, `"je ne dispose pas des informations"`, `"je ne peux pas confirmer"`, etc.).

---

## 3. Artefacts produits par la baseline

Chaque exécution génère 5 fichiers :

| Fichier | Contenu |
|---|---|
| `prompts.json` | `prompt_version`, `system_prompt`, `user_template`, `example_messages`. |
| `settings.json` | Provider, URL de base, modèles, hyperparamètres, chemin du dataset, nombre de questions, timestamp UTC, commit Git, version Python (aucune clé API stockée). |
| `outputs.jsonl` | Enregistrement complet par question (`qid`, `language`, `intent`, `question`, `relevant_doc_ids`, prompts, `answer`, `model_used`, `used_fallback`, `fallback_reason`, `latency_ms`, tokens, `finish_reason`, `response_id`, `error`). |
| `outputs.csv` | Export tabulaire (`qid`, `language`, `intent`, `question`, `answer`, `model_used`, `used_fallback`, `latency_ms`, `total_tokens`, `error`). |
| `summary.json` | Compteurs globaux (`total_questions`, `succeeded`, `failed`, `primary_model_count`, `fallback_model_count`), latence (`mean`, `median`, `p95`), tokens et répartition par langue. |

---

## 4. Étapes de vérification (depuis la racine `SD_PRJ`)

### Étape 1 — Lancer les tests unitaires (hors ligne)

```bash
pytest ml/rag/tests -v
```

**Résultat attendu :** `9 passed`.
Les 9 tests couvrent :
1. Rendu et export des prompts (`test_prompt_rendering_and_export`).
2. Succès du modèle principal et paramètres reproductibles (`test_llm_client_primary_success_and_reproducible_payload`).
3. Fallback automatique `20b` → `120b` (`test_llm_client_falls_back_to_120b_on_primary_failure`).
4. Échec contrôlé si les deux modèles échouent (`test_llm_client_raises_when_both_models_fail`).
5. Validation de la clé API (`test_llm_client_requires_api_key`).
6. Sauvegarde complète des 5 artefacts (`test_run_no_rag_baseline_stores_prompts_settings_and_outputs`).
7. Exécution CLI en mode `--dry-run` sans clé API (`test_dry_run_cli_without_api_key`).
8. Compatibilité FastAPI `/health` et `/generate` avec `context_documents` (`test_fastapi_generate_matches_backend_rag_contract`).
9. Détection d'abstention `is_abstained=True` avec apostrophes courbes EN et formulation FR (`test_fastapi_generate_detects_abstention_with_curly_apostrophes`).

### Étape 2 — Vérifier le CLI et le mode `--dry-run`

```bash
python -m ml.rag.baseline_no_rag --help
python -m ml.rag.baseline_no_rag --limit 3 --out-dir results/dry_run_check --dry-run
```

Vérifier la création des 5 fichiers dans `results/dry_run_check/`.

### Étape 3 — Configurer la clé API dans `.env`

Créer `.env` à la racine (ignoré par Git) à partir de `.env.example` :

```env
GROQ_API_KEY=votre_cle_ici
```

### Étape 4 — Lancer la baseline sur les vrais datasets d'évaluation

> **Important sur le choix du fichier de questions :** utiliser `ml/retrieval/evaluation/dev_set.jsonl` (50 questions uniques) ou `ml/retrieval/evaluation/test_set.jsonl` (106 questions uniques). Ne pas utiliser `experiments/retrieval/evaluation_dev_set_questions.csv`, qui duplique chaque question sur deux lignes (`bm25` et `dense`).

```bash
# Test rapide sur 5 questions
python -m ml.rag.baseline_no_rag --limit 5 --out-dir results/no_rag_smoke_test

# Dev set complet (50 questions : 25 EN, 25 FR) -> dossier horodaté sous experiments/rag/no_rag_baseline/dev_set/
python -m ml.rag.baseline_no_rag

# Test set complet (106 questions : 50 EN, 56 FR) -> dossier horodaté sous experiments/rag/no_rag_baseline/test_set/
python -m ml.rag.baseline_no_rag --questions ml/retrieval/evaluation/test_set.jsonl --sleep 0.5
```

### Étape 5 — Démarrer et tester le service FastAPI

Dans un terminal :

```bash
uvicorn ml.rag.api.main:app --host 127.0.0.1 --port 8003 --reload
```

Dans un second terminal (Windows CMD) :

```cmd
curl.exe http://127.0.0.1:8003/health

curl.exe -X POST http://127.0.0.1:8003/generate -H "Content-Type: application/json" -d "{\"question\":\"How many days do I have to send a product back?\"}"

curl.exe -X POST http://127.0.0.1:8003/generate -H "Content-Type: application/json" -d "{\"question\":\"Combien de jours ai-je pour renvoyer un article ?\"}"

curl.exe -X POST http://127.0.0.1:8003/generate -H "Content-Type: application/json" -d "{\"question\":\"Can I return my laptop?\",\"context_documents\":[{\"doc_name\":\"POL-01\",\"snippet\":\"Returns within 14 days.\",\"score\":0.9}]}"
```

**Vérifications attendues :**
- `/health` retourne `"status": "ok"`, `"mode": "no_rag"`, `"api_key_configured": true`.
- Les questions portant sur des politiques internes NovaShop inconnues retournent `"is_abstained": true`.
- Même avec `context_documents` fourni, `sources` reste `[]` et `mode` reste `"no_rag"`.

---

## 5. Bilan de validation et état de la tâche

| Vérification | État observé |
|---|---|
| Tests unitaires (`pytest ml/rag/tests -v`) | **9/9 réussis** (`1.21s`) |
| Dry-run sur 3 questions (`results/no_rag_dry_run/`) | **Validé** (`3/3` réussis, 5 artefacts générés) |
| Run réel partiel sur 3 questions (`results/no_rag_baseline/`) | **Validé** (`3/3` réussis via `openai/gpt-oss-20b`, latence moyenne `683.06 ms`, `1362` tokens) |
| Détection d'abstention sur les 3 réponses enregistrées | **Validé** (`Q01_en=True`, `Q01_fr=True`, `Q02_en=True`) |
| Service FastAPI (`/health`, `/generate` EN/FR, `context_documents`) | **Validé** |
| Run complet sur les 50 questions du `dev_set.jsonl` | **À exécuter** pour disposer de la baseline complète avant comparaison avec le RAG |

### Verdict sur la tâche « Build basic generation service without RAG »

La tâche est **techniquement complète et conforme** aux critères d'acceptation :
- Service de génération sans RAG opérationnel et compatible avec le backend.
- Script baseline no-RAG reproductible (`openai/gpt-oss-20b` + fallback `openai/gpt-oss-120b`, `temperature=0.0`, `seed=42`, prompt versionné).
- Stockage automatique de `prompts.json`, `settings.json`, `outputs.jsonl`, `outputs.csv` et `summary.json`.
- Suite de 9 tests automatisés passante.

Il ne reste plus qu'à lancer la commande complète sur `dev_set.jsonl` (et éventuellement `test_set.jsonl`) pour générer et sauvegarder les résultats complets de la baseline.
