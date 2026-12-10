# Architecture & Spécifications Techniques — Outil de Relecture IA & Correction des Ouvertes AskiaField (CATI)

## 1. Vision & Objectifs du Projet
Développer une application web collaborative interne permettant de contrôler, corriger orthographiquement et détecter les anomalies sémantiques sur les **questions ouvertes** des enquêtes CATI sous **AskiaField (CCA)**, directement via **Microsoft SQL Server**, sans passer manuellement par AskiaSupervisor.

### Principes Fondamentaux (Non-Négociables)
1. **Périmètre strict :** Uniquement les questions ouvertes (`NVARCHAR` / `NTEXT`), zéro modification sur les variables de quotas ou de routage.
2. **Human-in-the-Loop (Validation Humaine) :** L'IA ne écrit **jamais** directement dans la base de production Askia. Toute modification exige une validation explicite d'un opérateur humain.
3. **Multi-utilisateurs & Concurrence :** Architecture centralisée sur le réseau local (LAN) avec verrouillage optimiste et attribution de lots pour éviter tout conflit entre relecteurs.
4. **Versioning & Rollback Granulaire :** Historisation complète à chaque écriture permettant de restaurer n'importe quelle version antérieure (au niveau d'une cellule, d'une interview ou d'un lot complet).

---

## 2. Architecture Globale & Stack Technique

### Topologie Réseau (Déploiement Centralisé LAN)
L'application est installée **sur un seul serveur interne Windows** accessible via navigateur par toute l'équipe (`http://<IP_SERVEUR>:3000`).

```text
[Postes Utilisateurs (Navigateur Web)]
       │  HTTP / WebSocket (LAN)
       ▼
┌─────────────────────────────────────────────────────────────┐
│               Serveur Applicatif Windows                    │
│  • Frontend : Next.js (App Router, Tailwind, TanStack Table)│
│  • Backend  : Python 3.12 + FastAPI + Uvicorn (géré via uv) │
│  • Worker   : File d'attente asynchrone pour appels LLM     │
└──────────────┬──────────────────────────────┬───────────────┘
               │ ODBC (pyodbc / SQLAlchemy)   │ API HTTPS
               ▼                              ▼
┌─────────────────────────────────┐  ┌────────────────────────┐
│      Microsoft SQL Server       │  │   Fournisseur IA (LLM) │
│  1. [CCA] (Lecture seule)       │  │   (OpenAI / Gemini /   │
│  2. [Surveys] (UPDATE ciblé)    │  │    Modèle local)       │
│  3. [Askia_QC_Staging] (R/W)    │  └────────────────────────┘
└─────────────────────────────────┘
```

### Choix Technologiques
* **Backend :** Python 3.12+, **FastAPI**, **SQLAlchemy**, **pyodbc** (pilote `ODBC Driver 17/18 for SQL Server`), **Pydantic v2** (validation stricte des sorties JSON de l'IA).
* **Frontend :** **Next.js** (React + TypeScript), raccourcis clavier natifs pour la validation rapide, vue Diff (Avant/Après).
* **Base de Staging & Audit :** Base dédiée sur le même serveur SQL Server (**`Askia_QC_Staging`**) ou **PostgreSQL** (éviter SQLite pour garantir la scalabilité multi-utilisateurs et les verrouillages concurrents).

---

## 3. Interaction avec SQL Server AskiaField

### Structure des Bases Askia
1. **`[CCA].[dbo].[Surveys]` :** Catalogue des études (`SurveyID`, `Name`, `Path`, `Deleted`).
2. **`[Surveys]` :** Base contenant les données réelles d'interviews :
   * **Table principale (Niveau 0) :** `Survey_<SurveyID>` (1 ligne = 1 interview identifiée par `InterviewID`, 1 colonne par question).
   * **Tables de boucles (Niveaux 1..N) :** `Survey_<SurveyID>_<LoopId>` (1 ligne = 1 itération de boucle reliée par `InterviewID` + index d'itération).

### Règles Critiques de Sécurité SQL (Précautions Production)
1. **Filtrage strict des interviews terminées :**
   * Toujours filtrer sur `Completed = 1` (ou le code statut "Terminé" exact de l'étude).
   * **Interdiction absolue** de lire ou modifier une interview en cours (`InProgress`) ou verrouillée par un agent/superviseur.
2. **Contrôle de concurrence optimiste (Anti-écrasement) :**
   * Lors de l'extraction, calculer un hash `SHA-256` du texte brut (`original_hash`).
   * Au moment du `PUSH` vers `[Surveys]`, exécuter le `UPDATE` avec une clause de vérification :
     ```sql
     UPDATE [Surveys].[dbo].[Survey_123]
     SET [Q1o] = :new_text
     WHERE [InterviewID] = :interview_id
       AND [Completed] = 1
       AND HASHBYTES('SHA2_256', CAST(ISNULL([Q1o], '') AS NVARCHAR(MAX))) = :original_hash;
     ```
   * Si `ROWCOUNT == 0`, bloquer la mise à jour et alerter l'utilisateur que la donnée a été modifiée ailleurs (ex. dans Supervisor) depuis l'extraction.
3. **Validation de longueur (`Truncation Guard`) :**
   * Lire `CHARACTER_MAXIMUM_LENGTH` dans `INFORMATION_SCHEMA.COLUMNS`. Si la correction de l'IA dépasse cette limite (ex. `255` caractères), tronquer proprement ou signaler une erreur avant l'exécution SQL.
4. **Encodage Unicode :**
   * Toujours utiliser des paramètres typés `NVARCHAR` pour préserver intégralement les caractères accentués français et spéciaux.
5. **Synchronisation Post-Traitement (`.qes` / AskiaAnalyse) :**
   * Prévoir un rappel explicite dans l'interface : après application des corrections en SQL, lancer un *Export SQL vers QES* ou une *Full Inversion* depuis AskiaSupervisor pour mettre à jour les fichiers d'analyse.

---

## 4. Modèle de Données de la Base Tampon (`Askia_QC_Staging`)

Cette base gère le workflow collaboratif, l'historique des versions et le rollback.

### Table `qc_batches` (Lots d'extraction)
* `batch_id` (PK, INT IDENTITY)
* `survey_id` (INT) — ID de l'étude Askia
* `survey_name` (NVARCHAR)
* `created_by` (NVARCHAR) — Identifiant utilisateur
* `created_at` (DATETIME2)
* `status` (VARCHAR) — `EXTRACTING`, `ANALYZING_AI`, `READY_FOR_REVIEW`, `COMPLETED`

### Table `qc_items` (Verbatims extraits & propositions IA)
* `item_id` (PK, BIGINT IDENTITY)
* `batch_id` (FK -> `qc_batches`)
* `survey_id` (INT)
* `target_table` (NVARCHAR) — ex. `Survey_123` ou `Survey_123_1`
* `interview_id` (INT)
* `loop_iteration` (INT NULL) — NULL si niveau principal
* `question_shortcut` (NVARCHAR) — ex. `Q1o`
* `question_label` (NVARCHAR) — Libellé de la question (contexte IA)
* `max_length` (INT)
* `raw_text` (NVARCHAR(MAX)) — Texte brut extrait
* `raw_hash` (VARBINARY(32)) — Empreinte SHA-256
* `ai_status` (VARCHAR) — `PENDING`, `CLEAN`, `ORTHO_FIX`, `SEMANTIC_ANOMALY`, `SKIPPED`
* `ai_proposed_text` (NVARCHAR(MAX))
* `ai_reason` (NVARCHAR(500)) — Justification de l'IA (ex. "Charabia clavier", "Doublon modalité Q1")
* `ai_confidence` (FLOAT)
* `human_final_text` (NVARCHAR(MAX)) — Texte final validé/édité par l'humain
* `review_status` (VARCHAR) — `UNREVIEWED`, `APPROVED`, `REJECTED`, `PUSHED`, `CONFLICT`
* `locked_by` (NVARCHAR NULL) — Verrou utilisateur actif
* `locked_until` (DATETIME2 NULL) — Expiration automatique du verrou (ex. +15 min)
* `reviewed_by` (NVARCHAR NULL)
* `reviewed_at` (DATETIME2 NULL)

### Table `qc_version_history` (Système de Versioning & Rollback)
Chaque écriture dans SQL Server Askia génère une entrée immuable dans cette table.
* `version_id` (PK, BIGINT IDENTITY)
* `push_group_id` (UNIQUEIDENTIFIER) — Identifiant unique d'un envoi groupé (permet d'annuler tout un lot d'un coup)
* `item_id` (FK -> `qc_items`)
* `survey_id` (INT)
* `target_table` (NVARCHAR)
* `interview_id` (INT)
* `loop_iteration` (INT NULL)
* `question_shortcut` (NVARCHAR)
* `version_number` (INT) — `1`, `2`, `3`... incrémenté par cellule `(target_table, interview_id, question_shortcut)`
* `previous_text` (NVARCHAR(MAX)) — Valeur avant écriture
* `applied_text` (NVARCHAR(MAX)) — Valeur écrite dans SQL Server
* `action_type` (VARCHAR) — `PUSH_CORRECTION` | `ROLLBACK`
* `applied_by` (NVARCHAR)
* `applied_at` (DATETIME2)

---

## 5. Pipeline IA (Détection Orthographique & Sémantique)

### Étape 1 : Pré-filtrage Déterministe (Sans coût IA)
Avant d'appeler l'API IA, filtrer en Python :
* Chaînes vides, espaces uniquement, ou valeurs déjà validées dans un batch précédent (vérification via `raw_hash`).
* Codes standards connus (`NSP`, `Ne sait pas`, `RAS`, `Rien`, `Aucun`, `Non`, `Oui`) -> marqués `CLEAN` automatiquement.

### Étape 2 : Traitement par Lots Asynchrones (Batching & Rate Limiting)
* Regrouper les verbatims par paquets de **25 à 50 réponses d'une même question** (afin que l'IA partage le contexte de la question en une seule fois, réduisant le coût des tokens de 70%).
* Exécuter les appels via une file d'attente asynchrone (`asyncio.Semaphore`) avec gestion des erreurs (`Retry` exponentiel en cas de timeout ou rate-limit API).

### Étape 3 : Règles du Prompt Système IA
* **Strict respect de la voix du répondant :** Corriger uniquement l'orthographe, les fautes de frappe, la ponctuation et les accents. **Ne jamais reformuler** ni changer le registre de langue.
* **Classification obligatoire :**
  * `CLEAN` : Aucune faute, sens cohérent avec la question.
  * `ORTHO_FIX` : Fautes d'orthographe/frappe corrigées sans altérer le sens.
  * `SEMANTIC_ANOMALY` : Charabia (`azerty`, `xxx`), réponse hors-sujet, incohérence manifeste avec la question posée, ou verbatim qui répète simplement une modalité fermée existante.

---

## 6. Workflow de Validation Humaine & Rollback

### Interface de Relecture (UX Optimisée)
1. **Attribution automatique :** Lorsqu'un utilisateur clique sur *"Prendre un lot à relire"*, le backend lui attribue 50 items non verrouillés (`locked_by = user`, `locked_until = NOW + 15min`).
2. **Filtres par priorité :**
   * Onglet 1 : **Anomalies Sémantiques** (`SEMANTIC_ANOMALY`) — à inspecter attentivement (possibilité d'éditer le texte manuellement ou de rejeter/flagger l'interview).
   * Onglet 2 : **Corrections Orthographiques** (`ORTHO_FIX`) — vue Diff colorée (rouge/vert), validation rapide au clavier (`Entrée` = Approuver, `Échap` = Rejeter, `E` = Éditer).
3. **Push Transactionnel :**
   * L'utilisateur clique sur **"Appliquer les validations dans Askia SQL"**.
   * Le backend ouvre une transaction SQL Server, vérifie les hash, applique les `UPDATE`, insère les lignes dans `qc_version_history` avec un `push_group_id` commun, et valide la transaction (`COMMIT`).

### Mécanisme de Rollback Multi-Niveaux
L'interface propose une vue **"Historique & Versions"** permettant de restaurer :
* **Niveau 1 (Cellule) :** Revenir à la version `N-1` (ou à la version `0` brute d'origine) pour une réponse précise.
* **Niveau 2 (Interview) :** Restaurer toutes les questions ouvertes d'un `InterviewID` à un instant T.
* **Niveau 3 (Lot / Push Group) :** Annuler en un clic tout un envoi groupé (`push_group_id`) effectué par erreur.
* Chaque rollback exécute un `UPDATE` vers SQL Server et crée une nouvelle entrée `action_type = 'ROLLBACK'` dans `qc_version_history` (l'historique n'est jamais effacé).

---

## 7. Scalabilité & Bonnes Pratiques de Développement
* **Isolation des connexions :** Pool de connexions SQLAlchemy distinct pour la lecture `[CCA]`/`[Surveys]` et l'écriture `[Askia_QC_Staging]`.
* **Authentification légère :** Identification par nom d'utilisateur / session LAN (ou intégration Active Directory / header Windows) pour tracer chaque action.
* **Observabilité :** Logs structurés (JSON) enregistrant chaque requête SQL d'écriture, le temps de réponse de l'IA et les erreurs de conflit.
* **Tests sur base bac à sable :** Toujours tester l'outil sur une copie de la base `Surveys` (étude test) avant de pointer vers la base de production CATI.