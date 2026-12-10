# Guide des modifications — Service RAG bout-en-bout (Partie 4) et mise à jour Retrieval

Ce guide récapitule :

1. L’intégration des modifications de l’étudiant 4 (`feature/retrieval-runtime-indexing`), fusionnées dans `origin/main`, dans la branche de travail `feature/rag-prompt-templates`.
2. Les adaptations de la **Partie 4 — Connect retriever to LLM generation** pour intégrer le nouveau contrat Retrieval : `score`, `raw_score`, `similarity`, indexation dynamique via `/index` et persistance Docker dans `/data/uploads`.

> **Note :** les valeurs de configuration et les résultats de tests indiqués ci-dessous correspondent aux dernières validations connues du projet. Il est nécessaire de relancer les tests après toute nouvelle modification pour confirmer les résultats.

---

## 1. Synchronisation Git

La synchronisation décrite dans cette partie consiste à intégrer `origin/main` dans la branche `feature/rag-prompt-templates`, après la fusion de `feature/retrieval-runtime-indexing` dans `origin/main` via le PR #20.

Les modifications locales concernant notamment les éléments suivants ont été conservées :

- `ml/rag/`
- `docker-compose.yml`
- `.env.example`
- `backend/services/rag_client.py`

Les nouvelles capacités Retrieval intégrées comprennent :

- `POST /retrieve` : retourne les documents retrouvés avec leurs scores.
- `GET /index` : permet de consulter les documents indexés.
- `POST /index` : permet d'indexer dynamiquement des documents.
- `DELETE /index/{doc_name}` : permet de supprimer un document indexé.

Le contrat Retrieval distingue trois valeurs :

| Champ | Signification |
|---|---|
| `score` | Score de classement normalisé entre 0 et 1. |
| `raw_score` | Score brut fourni par le mécanisme de recherche. |
| `similarity` | Similarité cosinus dense, comprise entre -1 et 1. |

L'indexation dynamique utilise une collection ChromaDB dédiée aux documents uploadés, `novashop_uploads`, ainsi qu'une reconstruction de l'index BM25.

Les documents uploadés sont associés aux métadonnées suivantes :

- `doc_type="upload"`
- `doc_id="upload:<doc_name>"`

---

## 2. Fichiers ajoutés et modifiés — Partie 4

### 2.1. Fichiers ajoutés

| Fichier | Rôle |
|---|---|
| `ml/rag/retriever_client.py` | Client HTTP (`HttpRetrieverClient`) et adaptateur local (`LocalRetrieverAdapter`) pour communiquer avec le service Retrieval. Inclut les modèles Pydantic et la gestion des erreurs. |
| `ml/rag/pipeline.py` | Pipeline RAG : filtrage des résultats, déduplication, assemblage du contexte, génération, correspondance des citations et détection d'abstention. |
| `ml/rag/rag_runner.py` | Interface CLI permettant d'exécuter des expérimentations et de générer des fichiers de résultats. |
| `ml/rag/Dockerfile` | Image Docker du service RAG, basée sur Python 3.11-slim, avec exécution sous un utilisateur non-root. |
| `ml/rag/tests/` | Tests unitaires et d'intégration du client Retrieval, du pipeline, de l'API et des prompts. |

**Remarque sur les tests :** le nombre de tests ne doit pas être attribué à un fichier particulier sans vérification de la suite correspondante. La dernière validation connue de `ml/rag/tests` est de **32 tests réussis**.

### 2.2. Fichiers modifiés

| Fichier | Modifications |
|---|---|
| `ml/rag/config.py` | Centralisation de la configuration RAG, notamment du seuil de similarité configurable par `RAG_MIN_SIMILARITY`. |
| `ml/rag/api/main.py` | Exposition de l'API RAG, validation des requêtes et exposition des informations de suivi dans les réponses et le healthcheck. |
| `backend/services/rag_client.py` | Communication HTTP entre le backend et le service RAG, avec gestion du timeout et des erreurs. |
| `docker-compose.yml` | Configuration du service RAG, des variables d'environnement et du volume persistant Retrieval. |
| `.env.example` | Documentation des variables nécessaires aux services Retrieval et RAG. |
| `ml/rag/README.md` | Mise à jour de la documentation du service RAG, de sa configuration et de ses exemples de réponse. |

---

## 3. Fonctionnement des règles d'intégration

### 3.1. Différence entre score et similarité cosinus

Le service Retrieval retourne trois valeurs distinctes :

- `score` : score de classement normalisé entre 0 et 1.
- `raw_score` : score brut du mécanisme de recherche.
- `similarity` : similarité cosinus dense comprise entre -1 et 1.

Ces valeurs ne sont pas interchangeables.

Le pipeline RAG utilise `similarity` pour appliquer le seuil de pertinence configuré.

La valeur de référence actuellement retenue dans le projet est :

```python
DEFAULT_MIN_SIMILARITY = 0.80
```

Le seuil peut être configuré avec `RAG_MIN_SIMILARITY`. Il peut également être désactivé lorsque la configuration le permet, par exemple avec `none` ou `off`.

Le filtrage est effectué avant l'assemblage du contexte transmis au LLM :

```text
Documents récupérés
        |
        v
Filtrage par similarité
        |
        v
Déduplication et tri
        |
        v
Assemblage du contexte
        |
        v
Génération LLM
        |
        v
Validation des citations et abstention
        |
        v
Réponse RAG
```

Exemples de comportement :

- Une similarité de `0.875742` dépasse le seuil de `0.80` : le document peut être conservé.
- Une similarité de `0.778281` est inférieure au seuil de `0.80` : le document est filtré.
- Si aucun document pertinent ne reste, le pipeline peut produire une abstention avec `is_abstained=True` et `sources=[]`.

**Compatibilité :** lorsqu'un document ne contient pas de valeur `similarity`, le pipeline conserve le comportement de compatibilité prévu pour les documents sans cette métadonnée, au lieu de les supprimer automatiquement.

Le service MCP a également été corrigé pour préserver les métadonnées retournées par Retrieval, notamment `similarity`, `raw_score`, `rank`, `chunk_id`, `doc_id`, `title`, `section`, `page`, `language` et `doc_type`.

### 3.2. Support des documents uploadés dynamiquement

Le service Retrieval permet d'indexer des documents à chaud avec `POST /index`.

Les documents uploadés sont identifiés par des métadonnées spécifiques :

```json
{
  "doc_type": "upload",
  "doc_id": "upload:garantie_2027.pdf"
}
```

Le pipeline RAG doit tenir compte de ces identifiants lors de la correspondance des citations.

Les formats de citation pris en charge peuvent notamment inclure :

```text
[upload:garantie_2027.pdf]
[garantie_2027.pdf]
[garantie_2027.pdf — section]
```

L'objectif est de pouvoir associer une citation à un document du corpus initial ou à un document ajouté dynamiquement.

### 3.3. Persistance des documents uploadés

Les documents indexés dynamiquement doivent rester disponibles après le redémarrage des conteneurs.

La configuration Docker utilise le chemin :

```text
/data/uploads
```

Le volume Docker `retrieval_uploads` permet de conserver les fichiers en dehors du cycle de vie du conteneur.

Variables associées :

```env
RETRIEVAL_UPLOADS_PATH=/data/uploads
RETRIEVAL_ADMIN_KEY=
```

La clé d'administration doit être configurée dans l'environnement lorsque l'API d'indexation la requiert. Ne jamais publier une véritable clé dans le dépôt Git.

### 3.4. Schéma de réponse RAG

La réponse du pipeline doit rester compatible avec le schéma utilisé par le backend, notamment :

- `answer`
- `is_abstained`
- `sources`

Le pipeline peut également exposer des champs de suivi supplémentaires lorsqu'ils sont présents dans le schéma effectif :

- `retrieved_count`
- `filtered_out_count`
- `min_similarity_threshold`
- `max_similarity`
- `mode`
- `prompt_version`
- `retrieval_mode`
- `language_used`
- `cited_doc_ids`
- `model_used`
- `used_fallback`
- `retrieval_latency_ms`
- `generation_latency_ms`
- `latency_ms`
- les compteurs de tokens

La version de prompt RAG actuellement retenue est `rag_v2`.

Les champs de suivi ne remplacent pas les champs essentiels de la réponse. Le backend doit notamment conserver `is_abstained` afin que le client puisse distinguer une réponse fondée sur les sources d'une abstention.

---

## 4. Configuration

Les principales variables d'environnement sont :

```env
RAG_SERVICE_URL=http://rag:8000/rag
RAG_PORT=8004
RAG_TOP_K=3
RAG_MIN_SIMILARITY=0.80
RAG_TIMEOUT_SECONDS=15.0

RETRIEVAL_UPLOADS_PATH=/data/uploads
RETRIEVAL_ADMIN_KEY=
```

Le seuil `RAG_MIN_SIMILARITY` doit rester cohérent entre `.env.example`, `docker-compose.yml` et `ml/rag/config.py`.

Le timeout doit également être cohérent avec le temps nécessaire à la récupération des documents et à la génération LLM. Sa valeur effective doit être vérifiée dans la configuration réellement chargée par les services.

---

## 5. Commandes de vérification

### 5.1. Tests RAG

Depuis la racine du projet :

```bash
python -m pytest ml/rag/tests -v
```

Dernier résultat connu :

```text
32 passed
```

### 5.2. Tests de l'ensemble du projet

```bash
python -m pytest -q
```

Dernier résultat connu :

```text
176 passed
```

Ces résultats constituent les dernières validations connues ; ils doivent être actualisés après toute nouvelle modification.

### 5.3. Exécution du CLI RAG

Validation hors ligne :

```bash
python -m ml.rag.rag_runner --out-dir results/rag_dry_run --dry-run
```

Exécution avec le service Retrieval local :

```bash
python -m ml.rag.rag_runner --retrieval-url http://127.0.0.1:8003/retrieve --sleep 0.3
```

Test avec un seuil expérimental de `0.80` :

```bash
python -m ml.rag.rag_runner --min-similarity 0.80 --dry-run --out-dir results/rag_sim_080
```

Les options exactes doivent être confirmées avec :

```bash
python -m ml.rag.rag_runner --help
```

### 5.4. Lancement Docker Compose

```bash
docker compose up --build retrieval rag backend
```

Vérification des services :

```bash
docker compose ps
```

Vérification des logs :

```bash
docker compose logs --tail=100 retrieval rag backend
```

---

## 6. Validation fonctionnelle bout-en-bout

La validation ne doit pas se limiter à vérifier que le service RAG démarre. Elle doit confirmer le parcours complet :

1. Le backend reçoit une question.
2. Le backend transmet la demande au service MCP.
3. MCP appelle Retrieval.
4. Retrieval retourne les documents et leurs métadonnées.
5. MCP préserve ces métadonnées.
6. Le client RAG transmet les documents au pipeline.
7. Le pipeline filtre les documents et assemble le contexte.
8. Le LLM génère une réponse fondée sur les éléments récupérés.
9. Les citations sont associées aux sources correspondantes.
10. Le backend retourne la réponse, les sources et `is_abstained`.

Deux scénarios sont particulièrement importants :

**Question couverte par les documents**

La réponse doit être fondée sur les sources disponibles, avec des citations correspondantes et `is_abstained=False`.

**Question non couverte par les documents**

Le système doit s'abstenir de fournir une information non vérifiée, avec `is_abstained=True` et `sources=[]`.

---

## 7. État de validation connu

| Élément | État connu |
|---|---|
| Client Retrieval | Tests validés |
| Pipeline RAG | Tests validés |
| Prompts RAG | 9 tests validés |
| Suite `ml/rag/tests` | 32 tests réussis |
| Suite complète du projet | 176 tests réussis |
| Conservation des métadonnées MCP | Vérifiée |
| Réponse avec sources via `/api/chat` | Vérifiée |
| Abstention sur une question non couverte | Vérifiée |
| Propagation de `is_abstained` au backend | Vérifiée |

Les validations précédentes démontrent le fonctionnement bout-en-bout sur les scénarios testés. Elles ne constituent pas une garantie de couverture de tous les cas possibles.

---

## 8. Conclusion

La Partie 4 permet de relier le service Retrieval à la génération LLM au sein d'un pipeline RAG complet.

L'intégration prend en compte :

- le nouveau contrat de scores Retrieval ;
- le filtrage des documents selon leur similarité ;
- la conservation des métadonnées à travers MCP ;
- la prise en charge des documents uploadés dynamiquement ;
- la persistance Docker ;
- l'assemblage du contexte et la génération LLM ;
- la correspondance des citations ;
- la détection et la propagation de l'abstention ;
- la compatibilité de la réponse avec le backend.

Le résultat attendu est un service RAG bout-en-bout capable de produire des réponses appuyées sur les documents récupérés et de s'abstenir lorsque les sources disponibles ne permettent pas de répondre de manière fiable.