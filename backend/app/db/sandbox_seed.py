"""Realistic sandbox AskiaField SQLite database seed for local dev and testing."""

from sqlalchemy import Engine, text

from app.core.logging import get_logger

logger = get_logger(__name__)


def ensure_sandbox_askia_seeded(engine: Engine) -> None:
    """Create and populate sandbox Askia tables if they do not yet exist."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS CCA_Surveys (
                    SurveyID INTEGER PRIMARY KEY,
                    Name TEXT NOT NULL,
                    Path TEXT NOT NULL,
                    Deleted INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS Sandbox_Question_Meta (
                    SurveyID INTEGER NOT NULL,
                    TableName TEXT NOT NULL,
                    ColumnName TEXT NOT NULL,
                    QuestionLabel TEXT NOT NULL,
                    DataType TEXT NOT NULL,
                    MaxLength INTEGER NOT NULL,
                    IsLoop INTEGER NOT NULL DEFAULT 0,
                    LoopColumn TEXT NULL,
                    PRIMARY KEY (SurveyID, TableName, ColumnName)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS Survey_101 (
                    InterviewID INTEGER PRIMARY KEY,
                    Completed INTEGER NOT NULL,
                    Quota_Region TEXT NOT NULL,
                    Q1o TEXT NULL,
                    Q2o TEXT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS Survey_101_1 (
                    InterviewID INTEGER NOT NULL,
                    Iteration INTEGER NOT NULL,
                    Completed INTEGER NOT NULL,
                    Q_Loop_Comment TEXT NULL,
                    PRIMARY KEY (InterviewID, Iteration)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS Survey_102 (
                    InterviewID INTEGER PRIMARY KEY,
                    Completed INTEGER NOT NULL,
                    Q_Motif TEXT NULL,
                    Q_Suggestion TEXT NULL
                )
                """
            )
        )

        existing = conn.execute(text("SELECT COUNT(*) FROM CCA_Surveys")).scalar_one()
        if existing > 0:
            return

        logger.info("sandbox_askia_seeding_started")

        conn.execute(
            text(
                """
                INSERT INTO CCA_Surveys (SurveyID, Name, Path, Deleted) VALUES
                (101, 'Satisfaction Client B2B 2026', '\\\\askia\\surveys\\sat_b2b_2026.qes', 0),
                (102, 'Étude Mobilité Urbaine CATI', '\\\\askia\\surveys\\mobilite_2026.qes', 0),
                (999, 'Archive Ancienne Étude', '\\\\askia\\surveys\\old.qes', 1)
                """
            )
        )

        conn.execute(
            text(
                """
                INSERT INTO Sandbox_Question_Meta
                (SurveyID, TableName, ColumnName, QuestionLabel, DataType, MaxLength, IsLoop, LoopColumn) VALUES
                (101, 'Survey_101', 'Q1o', 'Quelles sont les raisons principales de votre note de satisfaction ?', 'nvarchar', 500, 0, NULL),
                (101, 'Survey_101', 'Q2o', 'Que devrions-nous améliorer en priorité selon vous ?', 'nvarchar', 255, 0, NULL),
                (101, 'Survey_101_1', 'Q_Loop_Comment', 'Commentaire spécifique sur le produit testé', 'nvarchar', 300, 1, 'Iteration'),
                (102, 'Survey_102', 'Q_Motif', 'Pourquoi privilégiez-vous ce mode de transport ?', 'nvarchar', 400, 0, NULL),
                (102, 'Survey_102', 'Q_Suggestion', 'Avez-vous des suggestions pour le réseau ?', 'ntext', 0, 0, NULL)
                """
            )
        )

        # Survey 101: Mix of clean, typos, gibberish, closed-option echo, NSP, and Completed=0
        conn.execute(
            text(
                """
                INSERT INTO Survey_101 (InterviewID, Completed, Quota_Region, Q1o, Q2o) VALUES
                (1001, 1, 'IDF', 'Le service clien est tres reactif mais les delais de livraison son parfois trop long.', 'Ameliorer le suivi des colis en ligne svp.'),
                (1002, 1, 'AURA', 'NSP', 'RAS'),
                (1003, 1, 'PACA', 'azerty qsdfgh xxx', 'Satisfait'),
                (1004, 1, 'IDF', 'Très bonne qualité des produits et équipe commerciale à l''écoute.', 'Continuer comme ça, rien à signaler pour le moment.'),
                (1005, 1, 'NAQ', 'J''ai bcp apprécié la rapidité de réponse au téléphone, c''est top !', 'Baisser un peu les tarif sur les petites commandes.'),
                (1006, 1, 'OCC', 'banane rouge vélo', 'Ne sait pas'),
                (1007, 0, 'IDF', 'INTERVIEW EN COURS NE PAS LIRE', 'NE PAS MODIFIER')
                """
            )
        )

        conn.execute(
            text(
                """
                INSERT INTO Survey_101_1 (InterviewID, Iteration, Completed, Q_Loop_Comment) VALUES
                (1001, 1, 1, 'Logiciel facile a utiliser au quotidien.'),
                (1001, 2, 1, 'Interface un peu lente sur les gros exportations.'),
                (1003, 1, 1, '123456789'),
                (1007, 1, 0, 'En cours de saisie CATI')
                """
            )
        )

        conn.execute(
            text(
                """
                INSERT INTO Survey_102 (InterviewID, Completed, Q_Motif, Q_Suggestion) VALUES
                (2001, 1, 'Plus rapide que la voiture aux heures de pointe et moins chere.', 'Ajouter plus de rames le matin entre 8h et 9h.'),
                (2002, 1, 'Aucun', 'Plus de pistes cyclables sécurisées svp.'),
                (2003, 1, 'fghjklm', 'Rien'),
                (2004, 0, 'EN COURS', 'EN COURS')
                """
            )
        )

        logger.info("sandbox_askia_seeding_completed")
