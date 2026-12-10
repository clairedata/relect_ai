"""Script de diagnostic STRICTEMENT EN LECTURE SEULE : comparaison des colonnes de dates dans dbo.Surveys."""

import sys
from pathlib import Path

from sqlalchemy import text

# Permet l'exécution depuis backend/ ou la racine du dépôt
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import create_configured_engine


def main() -> int:
    settings = get_settings()
    if not settings.askia_cca_dsn:
        print("ERREUR : Renseignez ASKIA_CCA_DSN dans .env avant d'exécuter ce script.")
        return 1

    cca_engine = create_configured_engine(settings.askia_cca_dsn, readonly=True)

    with cca_engine.connect() as conn:
        dbs = conn.execute(text("SELECT name FROM sys.databases ORDER BY name")).scalars().all()
        print(f"=== Bases sur le serveur ({len(dbs)}) : {', '.join(dbs)} ===")

        summary = conn.execute(
            text(
                """
                SELECT
                    COUNT(*) AS total,
                    MAX(SurveyID) AS max_id,
                    MAX(CreationTime) AS max_creation,
                    MAX(LastModificationTime) AS max_modif,
                    MAX(LastUpdateTime) AS max_update
                FROM dbo.Surveys
                """
            )
        ).mappings().one()
        print(
            f"[CCA] total={summary['total']} | max(SurveyID)={summary['max_id']} "
            f"| max(CreationTime)={summary['max_creation']} "
            f"| max(LastModificationTime)={summary['max_modif']} "
            f"| max(LastUpdateTime)={summary['max_update']}"
        )

        print("\n=== TOP 15 par SurveyID DESC (SANS AUCUN FILTRE) ===")
        raw_top = conn.execute(
            text(
                """
                SELECT TOP 15 SurveyID, SurveyTitle, Deleted, CreationTime, LastModificationTime, LastUpdateTime
                FROM dbo.Surveys
                ORDER BY SurveyID DESC
                """
            )
        ).mappings().all()
        for r in raw_top:
            print(
                f"  - ID={r['SurveyID']} | Del={r['Deleted']} | {r['SurveyTitle']} "
                f"| Create={r['CreationTime']} | Modif={r['LastModificationTime']} | Update={r['LastUpdateTime']}"
            )

        check = conn.execute(
            text(
                """
                SELECT SurveyID, SurveyTitle, CreationTime, LastModificationTime, LastUpdateTime
                FROM dbo.Surveys
                WHERE SurveyTitle LIKE '%T0237%'
                   OR SurveyTitle LIKE '%T0236%'
                   OR SurveyTitle LIKE '%T0228_ST_GOBAIN%'
                """
            )
        ).mappings().all()
        print(f"\n=== Recherche études de la capture Supervisor ({len(check)} trouvée(s)) ===")
        for r in check:
            print(
                f"  - ID={r['SurveyID']} | {r['SurveyTitle']} | Create={r['CreationTime']} "
                f"| Modif={r['LastModificationTime']} | Update={r['LastUpdateTime']}"
            )

        print("\n=== TOP 20 trié par LastUpdateTime DESC ===")
        by_update = conn.execute(
            text(
                """
                SELECT TOP 20 SurveyID, SurveyTitle, CreationTime, LastModificationTime, LastUpdateTime
                FROM dbo.Surveys
                WHERE ISNULL(Deleted, 0) = 0
                ORDER BY LastUpdateTime DESC, SurveyID DESC
                """
            )
        ).mappings().all()
        for i, s in enumerate(by_update, start=1):
            print(
                f"{i:>2}. ID={s['SurveyID']} | {s['SurveyTitle']} "
                f"| Create={s['CreationTime']} | Modif={s['LastModificationTime']} | Update={s['LastUpdateTime']}"
            )

        print("\n=== TOP 20 trié par LastModificationTime DESC ===")
        by_modif = conn.execute(
            text(
                """
                SELECT TOP 20 SurveyID, SurveyTitle, CreationTime, LastModificationTime, LastUpdateTime
                FROM dbo.Surveys
                WHERE ISNULL(Deleted, 0) = 0
                ORDER BY LastModificationTime DESC, SurveyID DESC
                """
            )
        ).mappings().all()
        for i, s in enumerate(by_modif, start=1):
            print(
                f"{i:>2}. ID={s['SurveyID']} | {s['SurveyTitle']} "
                f"| Create={s['CreationTime']} | Modif={s['LastModificationTime']} | Update={s['LastUpdateTime']}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
