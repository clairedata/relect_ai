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
