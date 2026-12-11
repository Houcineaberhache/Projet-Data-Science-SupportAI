# Guide des changements — Citations documentaires et abstention (`ml/rag`)

Ce guide décrit l'implémentation de la tâche **Implement document citations and answer abstention**.

**Livrable attendu :** un module dédié à la gestion des citations documentaires et de l'abstention, accompagné de tests couvrant les requêtes supportées et non supportées.

Les modifications présentées concernent le périmètre `ml/rag/` et `docs/`, sans modification annoncée des dossiers d'équipe (`backend/`, `frontend/`, `mcp/`, `ml/nlp/`, `ml/retrieval/`, `scripts/`, `data/`).

---

## 1. Objectifs couverts

### 1.1. Module dédié de citations et d'abstention

Fichier : `ml/rag/citation_abstention.py`

- Rattachement des identifiants de sources (`doc_id` / `citation_label`) aux affirmations (*claims*) de la réponse générée, notamment avec `attach_source_ids_to_claims` et `ClaimAttribution`.
- Extraction et validation des citations entre crochets : `[POL-01]`, `[POL-01, POL-02]`, `[citation_label: ...]` et labels complets contenant des virgules.
- Normalisation Unicode (`NFKC`, apostrophes typographiques et tirets Unicode) afin d'éviter les échecs de correspondance entre des variantes telles que `[POL‑01]` et `POL-01`.
- Évaluation de la suffisance des preuves avec `assess_evidence_sufficiency`, en distinguant :
  - l'absence de documents récupérés (`no_context_documents`) ;
  - le filtrage de tous les documents sous le seuil de similarité (`insufficient_similarity`).
- Détection des formulations d'abstention en français et en anglais avec `detect_abstention`.
- Application d'une réponse d'abstention lorsque les preuves sont insuffisantes, absentes ou que les citations sont manquantes ou non reconnues, avec `enforce_citations_and_abstention`.

### 1.2. Gestion du budget de tokens RAG

Fichiers concernés :
- `ml/rag/config.py`
- `ml/rag/api/main.py`
- `ml/rag/rag_runner.py`

- Ajout de `DEFAULT_RAG_MAX_TOKENS`, configurable via la variable d'environnement `RAG_MAX_TOKENS`, avec une valeur par défaut de `1024`.
- Utilisation de ce paramètre pour la génération RAG via l'API et le runner.
- Conservation de la valeur par défaut `512` de `GenerationSettings` pour préserver le comportement du baseline No-RAG.

Cette séparation permet de configurer indépendamment le budget de génération du pipeline RAG et celui du baseline No-RAG.

### 1.3. Exposition des attributions de sources dans l'API

Le modèle `RAGPipelineResponse` expose désormais le champ :

```python
claim_attributions: list[ClaimAttribution]
```

Ce champ permet de retourner les attributions de sources associées aux affirmations de la réponse.

La présence de `claim_attributions` dans le schéma OpenAPI de `RAGPipelineResponse` a été vérifiée.

**Point de compatibilité à vérifier :** le schéma HTTP de la réponse `/rag` a donc évolué. Il ne peut pas être considéré comme strictement inchangé. Si `backend/schemas/rag.py::RAGResponse` utilise `extra="forbid"` et ne déclare pas `claim_attributions`, il peut rejeter les réponses contenant ce nouveau champ. La compatibilité avec le Backend doit donc être vérifiée avant de déclarer le contrat interservices entièrement compatible.

---

## 2. Détail des fichiers ajoutés et modifiés

### 2.1. Fichiers ajoutés

| Fichier | Rôle |
|---|---|
| `ml/rag/citation_abstention.py` | Module de normalisation, de correspondance des citations, d'attribution par affirmation (`ClaimAttribution`), d'évaluation des preuves et d'application de l'abstention. |
| `ml/rag/tests/test_citation_abstention.py` | Suite dédiée de 19 tests couvrant les citations, l'abstention, le pipeline et l'intégration API. |
| `docs/citation_abstention_guide.md` | Documentation récapitulative de l'implémentation et de sa validation. |

### 2.2. Fichiers modifiés

| Fichier | Modifications principales |
|---|---|
| `ml/rag/pipeline.py` | Délégation de la gestion des citations et de l'abstention à `enforce_citations_and_abstention(...)` dans `RAGPipeline.run()`. Ajout du champ `claim_attributions` dans `RAGPipelineResponse`. Conservation des exports existants nécessaires à la compatibilité interne. |
| `ml/rag/api/main.py` | Utilisation de la configuration de génération RAG et intégration de la réponse du pipeline. Le schéma OpenAPI expose désormais `claim_attributions` via `RAGPipelineResponse`. |
| `ml/rag/prompt_tests.py` | Réutilisation des fonctions `detect_abstention`, `extract_bracket_citations` et `normalize_citation_text` depuis le module dédié. |
| `ml/rag/config.py` | Ajout de `DEFAULT_RAG_MAX_TOKENS`, configurable avec `RAG_MAX_TOKENS` et défini à `1024` par défaut. |
| `ml/rag/rag_runner.py` | Utilisation de `DEFAULT_RAG_MAX_TOKENS` pour les paramètres de génération par défaut du runner RAG. |
| `ml/rag/README.md` | Mise à jour de l'arborescence et des informations relatives aux tests de `ml/rag/tests`. |

---

## 3. Architecture et API du module `citation_abstention.py`

### 3.1. Modèles Pydantic

- `ClaimAttribution` :
  - `claim`
  - `source_ids`
  - `citation_tokens`
  - `unmatched_citations`
  - `is_grounded`

- `CitationExtractionResult` :
  - `cited_sources`
  - `cited_doc_ids`
  - `citation_tokens`
  - `matched_tokens`
  - `unmatched_citations`
  - `claim_attributions`

- `AbstentionDecision` :
  - `is_abstained`
  - `reason`
  - `message`
  - `evidence_sufficient`

  Les motifs d'abstention prévus comprennent notamment :
  `no_context_documents`, `insufficient_similarity`, `empty_answer`, `llm_abstention`, `no_matching_citation` et `unmatched_citation`.

- `GroundedOutputDecision` :
  - résultat consolidé de l'évaluation des citations, des attributions et de l'abstention ;
  - fournit les informations nécessaires à `RAGPipeline.run()`.

### 3.2. Fonctions principales

| Fonction | Responsabilité |
|---|---|
| `normalize_citation_text(value)` | Normalisation Unicode, des tirets, des apostrophes, des espaces et de la casse. |
| `match_document_citation(bracket_text, doc)` | Recherche d'une correspondance avec `citation_label`, `doc_name` ou `doc_id`, notamment pour les préfixes `CODE-NN` et les fichiers `upload:<nom>`. |
| `attach_source_ids_to_claims(answer, documents)` | Découpage de la réponse en affirmations et rattachement des identifiants de sources correspondants. |
| `extract_cited_sources(answer, documents)` | Extraction et résolution ordonnée des sources citées. |
| `find_unmatched_citations(answer, documents)` | Détection des citations non reconnues, y compris dans les groupes de citations multiples. |
| `assess_evidence_sufficiency(...)` | Évaluation de la disponibilité et de la suffisance des preuves récupérées. |
| `detect_abstention(answer)` | Détection des formulations d'abstention en français et en anglais. |
| `enforce_citations_and_abstention(...)` | Point d'entrée central pour appliquer les règles de citation et d'abstention avant le retour de la réponse RAG. |

**Limite importante :** la correspondance d'une citation avec un document vérifie que l'identifiant cité existe parmi les documents disponibles. Elle ne démontre pas, à elle seule, que le contenu du document implique ou justifie sémantiquement l'affirmation correspondante.

---

## 4. Intégration dans le pipeline et l'API

### 4.1. Pipeline RAG

Dans `RAGPipeline.run()`, le résultat de la génération est transmis à :

```python
decision = enforce_citations_and_abstention(
    gen_result.answer,
    assembled.documents,
    retrieved_count=len(retrieved_docs),
    filtered_out_count=filtered_out_count,
)
```

Le pipeline récupère ensuite les informations de décision, notamment :

- `answer`
- `is_abstained`
- `sources`
- `cited_doc_ids`
- `abstention_reason`
- `claim_attributions`

Ces données sont intégrées dans l'objet `RAGPipelineResponse`.

### 4.2. API FastAPI

L'endpoint `POST /rag` utilise :

```python
@app.post("/rag", response_model=RAGPipelineResponse)
```

Le modèle de réponse expose notamment :

```python
claim_attributions
```

La présence de ce champ dans le schéma OpenAPI a été vérifiée avec la commande :

```cmd
python -c "from ml.rag.api.main import app; print(app.openapi()['components']['schemas']['RAGPipelineResponse']['properties'].keys())"
```

Le résultat obtenu contient bien :

```text
'claim_attributions'
```

L'API documente donc le nouveau champ dans son contrat de réponse.

---

## 5. Cas de test et validation

### 5.1. Tests dédiés aux citations et à l'abstention

Commande exécutée :

```cmd
python -m pytest -v ml/rag/tests/test_citation_abstention.py
```

Résultat :

```text
19 passed in 0.95s
```

Les 19 tests couvrent notamment :

- la normalisation des tirets Unicode et des variantes de citations ;
- la correspondance des identifiants et des préfixes ;
- l'extraction de citations multiples ;
- l'attribution des sources à plusieurs affirmations ;
- le découpage des affirmations avec des frontières de phrases en minuscules ;
- les requêtes supportées, avec intégration pipeline et API ;
- l'évaluation de la suffisance des preuves ;
- la détection des formulations d'abstention en français et en anglais ;
- les réponses sans citation ;
- les citations fabriquées ou non reconnues ;
- les requêtes non supportées et l'application de l'abstention.

### 5.2. Compilation des fichiers modifiés

Commande exécutée :

```cmd
python -m py_compile ml/rag/pipeline.py ml/rag/api/main.py
```

Résultat : aucune erreur de compilation.

### 5.3. Validation de l'ensemble du projet

Commande exécutée :

```cmd
python -m pytest -q
```

Résultat observé :

```text
192 passed, 3 skipped in 36.49s
```

Les tests exécutés dans le projet ne présentent aucun échec. Trois tests ont été ignorés (*skipped*).

### 5.4. Vérification du schéma OpenAPI

Commande exécutée :

```cmd
python -c "from ml.rag.api.main import app; print(app.openapi()['components']['schemas']['RAGPipelineResponse']['properties'].keys())"
```

Résultat : `claim_attributions` est présent dans les propriétés de `RAGPipelineResponse`.

---

## 6. Bilan

La fonctionnalité **Implement document citations and answer abstention** est implémentée et les validations effectuées sont concluantes :

- Module dédié de citations et d'abstention disponible.
- Attribution des identifiants de sources aux affirmations exposée par le pipeline.
- Détection des citations manquantes ou non reconnues.
- Gestion de l'abstention lorsque les preuves sont insuffisantes.
- Tests dédiés : **19 réussis**.
- Suite complète : **192 réussis, 3 ignorés**.
- Compilation Python : réussie.
- Schéma OpenAPI : champ `claim_attributions` présent.

**Conclusion :** les critères fonctionnels testés sont satisfaits. La compatibilité stricte du nouveau champ avec le contrat Backend reste toutefois à confirmer si celui-ci utilise un schéma `extra="forbid"` ne déclarant pas `claim_attributions`.