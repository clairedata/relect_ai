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

## Comptes et droits

L'application exige une connexion. Les comptes sont locaux, stockés dans la base tampon. Les mots de passe sont hachés en PBKDF2 et la session passe par un cookie HttpOnly valable 12 h (`AUTH_SESSION_HOURS`).

- **Premier administrateur** : depuis `backend/`, lancez `uv run python scripts/create_user.py <identifiant> --admin`. Le mot de passe est demandé au clavier. Autre possibilité : renseignez `QC_ADMIN_USERNAME` et `QC_ADMIN_PASSWORD` dans `.env` ; le compte est alors créé au démarrage, uniquement si aucun compte n'existe encore.
- **Relecteur** : voit ses lots et les lots libres. Un lot qu'il crée ou qu'il prend (« Prendre ») disparaît pour les autres relecteurs jusqu'à ce qu'il le libère (« Libérer »).
- **Administrateur** : voit tous les lots, peut les attribuer à n'importe qui et gère les comptes (écran « Utilisateurs »).
- **Instructions IA permanentes** (barre latérale, « Instructions IA ») : modifiables par tout utilisateur connecté (l'auteur et la date de la dernière modification sont affichés). Elles s'ajoutent à chaque analyse et à chaque instruction IA, pour toutes les études. Les consignes propres à une étude s'y ajoutent ensuite.
- Après 5 échecs de connexion, l'identifiant est bloqué 5 minutes. Derrière HTTPS, mettez `AUTH_COOKIE_SECURE=true`.

## Questions codées : précodées et « Autre, précisez »

- **Précodée** (ex. Q12o saisie puis codée dans Q12) : bouton « Modifier le codage » sur la ligne.
- **« Autre, précisez »** (ex. Q6_Autres_précisez) : rattachée automatiquement à sa question fermée (Q6, sinon la question fermée qui la précède). Si le texte saisi correspond à une modalité de la liste, le bouton « Recoder » permet de remplacer « Autre » par cette modalité ; une suggestion par simple comparaison de texte est affichée. Le texte saisi n'est jamais modifié par un recodage. Ne fonctionne que sur les lots extraits après cette version.
- **Étude en lecture seule** : le recodage reste possible en **simulation** — il est enregistré dans la base tampon (`qc_recode_history.is_simulation = 1`) et Askia n'est pas touché. Si l'étude est ensuite ouverte en écriture, le premier vrai recodage compare avec ce qu'Askia contient réellement.

