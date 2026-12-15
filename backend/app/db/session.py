"""Isolated SQLAlchemy connection pools for Staging (R/W) and Askia ([CCA] & [Surveys])."""

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.models import StagingBase


def _configure_sqlite_pragmas(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def _enforce_select_only(engine: Engine) -> None:
    """Block any SQL statement other than SELECT at the SQLAlchemy cursor boundary."""

    @event.listens_for(engine, "before_cursor_execute")
    def _guard_select(_conn, _cursor, statement: str, _parameters, _context, _executemany) -> None:
        normalized = statement.lstrip().upper()
        if not (
            normalized.startswith("SELECT ")
            or normalized.startswith("SELECT\n")
            or normalized.startswith("SELECT\t")
            or normalized.startswith("WITH ")
        ):
            raise PermissionError(
                f"Connexion en lecture seule (SELECT uniquement) : requête bloquée ({normalized[:48]})"
            )


def create_configured_engine(dsn: str, readonly: bool = False) -> Engine:
    """Create a SQLAlchemy engine with appropriate pooling and dialect options."""
    is_sqlite = dsn.startswith("sqlite")
    kwargs: dict = {
        "future": True,
        "pool_pre_ping": True,
    }
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20

    engine = create_engine(dsn, **kwargs)
    _configure_sqlite_pragmas(engine)
    if readonly:
        _enforce_select_only(engine)
    return engine


# Columns added after the first release: (table, column, DDL type). create_all() never alters tables.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("qc_batches", "assigned_to", "NVARCHAR(128)"),
    ("qc_batches", "precoded_options", "NVARCHAR(MAX)"),
    ("qc_items", "precoded_codes", "NVARCHAR(MAX)"),
    ("qc_items", "precoded_code_ids", "NVARCHAR(MAX)"),
    ("qc_items", "precoded_original_codes", "NVARCHAR(MAX)"),
    ("qc_recode_history", "is_simulation", "BIT"),
)


def _add_missing_columns(engine: Engine) -> None:
    existing_tables = set(inspect(engine).get_table_names())
    for table, column, ddl_type in _ADDED_COLUMNS:
        if table not in existing_tables:
            continue
        columns = {c["name"] for c in inspect(engine).get_columns(table)}
        if column not in columns:
            if engine.dialect.name == "sqlite":
                ddl_type = "TEXT" if ddl_type.endswith("(MAX)") else ddl_type
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD {column} {ddl_type} NULL"))


class DatabaseEngines:
    """Container holding isolated SQLAlchemy engines and session factories."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.staging_engine = create_configured_engine(settings.staging_dsn)
        self.StagingSessionLocal = sessionmaker(
            bind=self.staging_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )

        if settings.app_mode == "sqlserver":
            if not settings.askia_cca_dsn or not settings.askia_surveys_dsn:
                raise ValueError(
                    "ASKIA_CCA_DSN and ASKIA_SURVEYS_DSN are required when APP_MODE=sqlserver"
                )
            self.cca_engine = create_configured_engine(settings.askia_cca_dsn, readonly=True)
            self.surveys_engine = create_configured_engine(
                settings.askia_surveys_dsn, readonly=settings.askia_read_only
            )
            # Write engine without the SELECT-only guard, created only for allow-listed test studies
            self.surveys_write_engine = (
                create_configured_engine(settings.askia_surveys_dsn)
                if settings.askia_read_only and settings.writable_survey_ids
                else None
            )
            self.sandbox_askia_engine = None
        else:
            self.surveys_write_engine = None
            self.cca_engine = None
            self.surveys_engine = None
            self.sandbox_askia_engine = create_configured_engine(settings.sandbox_askia_dsn)

    def init_staging_schema(self) -> None:
        # Never run automatic CREATE TABLE DDL on remote SQL Server unless explicitly enabled
        if self.staging_engine.dialect.name == "sqlite" or self.settings.staging_auto_create:
            StagingBase.metadata.create_all(bind=self.staging_engine)
            _add_missing_columns(self.staging_engine)


@lru_cache
def get_db_engines() -> DatabaseEngines:
    settings = get_settings()
    engines = DatabaseEngines(settings)
    engines.init_staging_schema()
    return engines


def get_staging_session() -> Generator[Session, None, None]:
    engines = get_db_engines()
    session = engines.StagingSessionLocal()
    try:
        yield session
    finally:
        session.close()
