# AskiaField QC — Outil de Relecture IA & Correction des Ouvertes CATI

Application web collaborative interne pour contrôler, corriger orthographiquement et détecter les anomalies sémantiques sur les **questions ouvertes** (`NVARCHAR` / `NTEXT`) des enquêtes CATI sous **AskiaField (CCA)**, avec validation humaine obligatoire et rollback granulaire.

## Structure du Projet

- `backend/` : API FastAPI + SQLAlchemy + pyodbc + Pipeline IA asynchrone (`uv`)
- `frontend/` : Interface Next.js (App Router, Tailwind CSS, TanStack Table, Diff Avant/Après, raccourcis clavier)
- `sql/` : Scripts DDL SQL Server pour la base tampon `Askia_QC_Staging`
- `Architecture_Cleaner.md` : Spécifications techniques et principes de sécurité

## Démarrage Rapide (Mode Bac à Sable Local)

### 1. Backend
```powershell
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000
```

### 2. Frontend
```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Ouvrir `http://localhost:3000`.

## Notes d'exploitation

- **Un seul processus API** : lancer uvicorn sans `--workers` > 1. Au démarrage, les lots restés en
  `EXTRACTING` / `ANALYZING_AI` (arrêt ou crash du serveur) sont libérés et leurs réponses non
  analysées passent en `AI_ERROR` ; avec plusieurs processus, un autre pourrait encore les traiter.
- Les analyses IA tournent dans des threads dédiés (2 lots en parallèle au maximum) : l'API reste
  réactive pour les autres relecteurs pendant une extraction ou une analyse.
- Bouton « Relancer les erreurs IA » : ne réanalyse que les réponses en `AI_ERROR`, sans toucher aux
  décisions humaines.
