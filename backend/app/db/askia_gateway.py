"""Gateways for reading [CCA]/[Surveys] and executing safe transactional updates."""

from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import Engine, bindparam, text
from sqlalchemy.types import Unicode

from app.core.logging import get_logger
from app.core.security import (
    compute_askia_text_hash,
    enforce_truncation_guard,
    validate_sql_identifier,
)
from app.db.qex_parser import (
    find_autre_precisez_parents,
    find_precoded_pairs,
    is_autre_precisez_name,
    is_seed_question_name,
    parse_qex_modalities,
    parse_qex_questions,
)
from app.db.sandbox_seed import ensure_sandbox_askia_seeded

logger = get_logger(__name__)

PRECODED_LABEL_PREFIX = "[Précodée]"

_LOOP_COL_CANDIDATES = ("Iteration", "LoopIteration", "Iter", "IterationID", "LoopIndex")


def _resolve_interview_seeds(
    gateway: "AskiaGateway", survey_id: int, interview_ids: list[int]
) -> dict[int, str]:
    """Read-only lookup of SEED identifier values for a set of interviews."""
    if not interview_ids:
        return {}
    try:
        seed_questions = [
            q
            for q in gateway.list_open_questions(survey_id, include_hidden=True)
            if q.is_seed or is_seed_question_name(q.shortcut or q.column_name, q.question_label)
        ]
    except Exception:
        return {}
    if not seed_questions:
        return {}

    target_set = set(interview_ids)
    first_seed = seed_questions[0]
    rows = gateway.extract_open_responses(
        survey_id,
        [
            OpenQuestionSelection(
                table_name=first_seed.table_name,
                column_name=first_seed.column_name,
                question_label=first_seed.question_label,
                max_length=first_seed.max_length,
                is_loop=first_seed.is_loop,
                loop_column=first_seed.loop_column,
            )
        ],
    )
    seeds: dict[int, str] = {}
    for r in rows:
        if r.interview_id in target_set:
            val = (r.raw_text or "").strip()
            if val and r.interview_id not in seeds:
                seeds[r.interview_id] = val
    return seeds


@dataclass(slots=True)
class AskiaSurveyInfo:
    survey_id: int
    name: str
    path: str


@dataclass(slots=True)
class OpenQuestionInfo:
    survey_id: int
    table_name: str
    column_name: str
    question_label: str
    data_type: str
    max_length: int
    is_loop: bool
    loop_column: str | None
    shortcut: str = ""
    is_hidden: bool = False
    is_seed: bool = False
    is_autre_precisez: bool = False
    is_list_field: bool = False
    response_count: int = 0
    # Precoded question: this open text is coded right after into a closed question
    is_precoded: bool = False
    precoded_with: str = ""
    precoded_closed_column: str | None = None
    precoded_options: list[str] = field(default_factory=list)
    precoded_option_ids: list[int] = field(default_factory=list)
    precoded_max_responses: int = 1
    # "precoded" (Q12o coded into Q12) or "autre" (Q6_Autres_précisez completing Q6's list);
    # both expose the paired closed question so its coding can be read and changed
    coding_kind: str = ""


@dataclass(slots=True)
class OpenQuestionSelection:
    table_name: str
    column_name: str
    question_label: str = ""
    max_length: int = 0
    is_loop: bool = False
    loop_column: str | None = None
    precoded_closed_column: str | None = None


@dataclass(slots=True)
class ExtractedVerbatim:
    survey_id: int
    target_table: str
    interview_id: int
    loop_iteration: int | None
    question_shortcut: str
    question_label: str
    max_length: int
    raw_text: str
    raw_hash: bytes
    precoded_codes: str | None = None
    precoded_code_ids: list[int] | None = None


def table_belongs_to_survey(table_name: str, survey_id: int) -> bool:
    """True if the Askia data table is one of this survey's tables (Survey_N, Survey_N_*, AskiaNNNNData)."""
    main = f"Survey_{int(survey_id)}"
    return (
        table_name == main
        or table_name.startswith(f"{main}_")
        or table_name == f"Askia{int(survey_id):04d}Data"
    )


def is_gateway_read_only_for(gateway: object, survey_id: int | None) -> bool:
    """Whether writes for this survey must be simulated locally instead of sent to Askia."""
    check = getattr(gateway, "is_read_only_for", None)
    if callable(check):
        return bool(check(survey_id))
    return bool(getattr(gateway, "read_only", False))


@dataclass(slots=True)
class AskiaCellUpdate:
    item_id: int
    target_table: str
    interview_id: int
    loop_iteration: int | None
    question_shortcut: str
    expected_hash: bytes
    new_text: str
    max_length: int
    loop_column: str | None = None
    survey_id: int | None = None


@dataclass(slots=True)
class AskiaRecodeRequest:
    """Replace the coded responses of the closed half of a precoded question."""

    survey_id: int
    target_table: str
    interview_id: int
    closed_column: str
    expected_ids: list[int]
    new_ids: list[int]


@dataclass(slots=True)
class AskiaRecodeOutcome:
    success: bool
    current_ids: list[int]
    error_message: str | None = None


@dataclass(slots=True)
class AskiaPushOutcome:
    success: bool
    conflict_item_ids: list[int]
    applied_texts: dict[int, str]
    truncated_item_ids: list[int]
    error_message: str | None = None


class AskiaGateway(Protocol):
    """Abstraction over SQL Server AskiaField databases ([CCA] + [Surveys])."""

    def list_surveys(self) -> list[AskiaSurveyInfo]: ...

    def list_open_questions(
        self, survey_id: int, include_hidden: bool = True
    ) -> list[OpenQuestionInfo]: ...

    def extract_open_responses(
        self, survey_id: int, questions: list[OpenQuestionSelection]
    ) -> list[ExtractedVerbatim]: ...

    def get_interview_seeds(self, survey_id: int, interview_ids: list[int]) -> dict[int, str]: ...

    def apply_updates_transactionally(self, updates: list[AskiaCellUpdate]) -> AskiaPushOutcome: ...

    def replace_closed_codes(self, request: AskiaRecodeRequest) -> AskiaRecodeOutcome: ...


class SqlServerAskiaGateway:
    """Production AskiaField gateway operating against [CCA] (RO) and [Surveys] (R/W or RO)."""

    def __init__(
        self,
        cca_engine: Engine,
        surveys_engine: Engine,
        read_only: bool = True,
        writable_survey_ids: frozenset[int] = frozenset(),
        surveys_write_engine: Engine | None = None,
    ) -> None:
        self.cca_engine = cca_engine
        self.surveys_engine = surveys_engine
        self.read_only = read_only
        # Exceptions to read-only mode (test studies); ignored without a dedicated write engine
        self.writable_survey_ids = (
            writable_survey_ids if surveys_write_engine is not None else frozenset()
        )
        self.surveys_write_engine = surveys_write_engine

    def is_read_only_for(self, survey_id: int | None) -> bool:
        if not self.read_only:
            return False
        return survey_id is None or int(survey_id) not in self.writable_survey_ids

    def _write_engine_for(self, updates: list[AskiaCellUpdate]) -> Engine | None:
        """Engine allowed to write these updates, or None if any of them is out of scope."""
        if not self.read_only:
            return self.surveys_engine
        for upd in updates:
            if self.is_read_only_for(upd.survey_id) or not table_belongs_to_survey(
                upd.target_table,
                int(upd.survey_id),  # type: ignore[arg-type]
            ):
                return None
        return self.surveys_write_engine

    def list_surveys(self) -> list[AskiaSurveyInfo]:
        with self.cca_engine.connect() as conn:
            cols = set(
                conn.execute(
                    text(
                        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'Surveys'"
                    )
                )
                .scalars()
                .all()
            )
            title_col = "SurveyTitle" if "SurveyTitle" in cols else "Name"
            path_col = (
                "SurveyPath" if "SurveyPath" in cols else ("Path" if "Path" in cols else None)
            )
            deleted_filter = "WHERE ISNULL(Deleted, 0) = 0" if "Deleted" in cols else ""
            path_expr = (
                f"ISNULL([{path_col}], N'') AS SurveyPath" if path_col else "N'' AS SurveyPath"
            )
            order_expr = (
                "CreationTime DESC, SurveyID DESC" if "CreationTime" in cols else "SurveyID DESC"
            )

            query = text(
                f"""
                SELECT SurveyID, [{title_col}] AS SurveyTitle, {path_expr}
                FROM dbo.Surveys
                {deleted_filter}
                ORDER BY {order_expr}
                """
            )
            rows = conn.execute(query).mappings().all()
        return [
            AskiaSurveyInfo(
                survey_id=int(r["SurveyID"]),
                name=str(r["SurveyTitle"] or ""),
                path=str(r["SurveyPath"] or ""),
            )
            for r in rows
        ]

    def _is_eav_table(self, table_name: str, col_or_qid: str) -> bool:
        return (
            table_name.startswith("Askia")
            and table_name.endswith("Data")
            and col_or_qid.startswith("QID_")
            and col_or_qid[4:].isdigit()
        )

    def _load_qex_blob(self, cca_conn, survey_id: int) -> bytes | None:
        cols = set(
            cca_conn.execute(
                text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'Surveys'"
                )
            )
            .scalars()
            .all()
        )
        if "ZippedQexFile" not in cols:
            return None
        blob = cca_conn.execute(
            text("SELECT ZippedQexFile FROM dbo.Surveys WHERE SurveyID = :sid"),
            {"sid": survey_id},
        ).scalar_one_or_none()
        return bytes(blob) if blob else None

    def _list_eav_open_questions(
        self,
        survey_id: int,
        data_table: str,
        interview_table: str,
        include_hidden: bool = True,
    ) -> list[OpenQuestionInfo]:
        qex_blob = None
        list_field_names: set[str] = set()
        with self.cca_engine.connect() as cca_conn:
            qex_blob = self._load_qex_blob(cca_conn, survey_id)
            try:
                lf_rows = (
                    cca_conn.execute(text("SELECT DISTINCT FieldName FROM dbo.ListsFields"))
                    .scalars()
                    .all()
                )
                list_field_names = {str(f).strip().upper() for f in lf_rows if f}
            except Exception:
                list_field_names = set()

        qdict = parse_qex_questions(qex_blob) if qex_blob else {}
        precoded_pairs = find_precoded_pairs(qdict)
        autre_parents = find_autre_precisez_parents(qdict)
        modalities = (
            parse_qex_modalities(qex_blob, qdict)
            if (precoded_pairs or autre_parents) and qex_blob
            else None
        )

        with self.surveys_engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        f"""
                    SELECT
                        d.QuestionID,
                        COUNT(*) AS nb_rep,
                        MAX(d.DataOrder) AS max_order
                    FROM [dbo].[{data_table}] d WITH (NOLOCK)
                    INNER JOIN [dbo].[{interview_table}] i WITH (NOLOCK)
                        ON i.InterviewID = d.InterviewID
                    WHERE i.Completed = 1
                      AND d.OpenData IS NOT NULL
                      AND DATALENGTH(d.OpenData) > 0
                    GROUP BY d.QuestionID
                    ORDER BY d.QuestionID
                    """
                    )
                )
                .mappings()
                .all()
            )

        results: list[OpenQuestionInfo] = []
        for row in rows:
            qid = int(row["QuestionID"])
            nb_rep = int(row["nb_rep"] or 0)
            max_order = int(row["max_order"] or 1)
            meta = qdict.get(qid)
            is_hidden = bool(meta and meta.is_hidden)
            is_seed = bool(meta and "seed" in meta.shortcut.lower())
            is_autre_precisez = bool(meta and is_autre_precisez_name(meta.shortcut, meta.label))
            is_list_field = bool(
                meta
                and not is_seed
                and not is_autre_precisez
                and meta.shortcut.strip().upper() in list_field_names
            )
            closed_qid = precoded_pairs.get(qid)
            is_precoded = closed_qid is not None and not is_seed and not is_list_field
            coding_kind = "precoded" if is_precoded else ""
            if not is_precoded and is_autre_precisez and not is_seed:
                closed_qid = autre_parents.get(qid)
                if closed_qid is not None and modalities and modalities.by_question.get(closed_qid):
                    coding_kind = "autre"
            has_coding = coding_kind != ""
            if (
                is_hidden
                and not is_seed
                and not is_autre_precisez
                and not is_precoded
                and not include_hidden
            ):
                continue

            if meta:
                shortcut = meta.shortcut
                base_label = (
                    meta.shortcut
                    if meta.label == meta.shortcut
                    else f"{meta.shortcut} — {meta.label}"
                )
                if is_precoded:
                    base_label = f"{PRECODED_LABEL_PREFIX} {base_label}"
                elif is_seed and is_hidden:
                    base_label = f"[SEED] {base_label}"
                elif is_autre_precisez and is_hidden:
                    base_label = f"[Autres_précisez] {base_label}"
                elif is_hidden:
                    base_label = f"[Masquée] {base_label}"
                elif is_list_field:
                    base_label = f"[Fiche] {base_label}"
                label = f"{base_label} ({nb_rep} rép.)"
            else:
                shortcut = f"QID_{qid}"
                label = f"Question #{qid} ({nb_rep} rép.)"

            results.append(
                OpenQuestionInfo(
                    survey_id=survey_id,
                    table_name=data_table,
                    column_name=f"QID_{qid}",
                    question_label=label,
                    data_type="ntext",
                    max_length=0,
                    is_loop=max_order > 1,
                    loop_column="DataOrder",
                    shortcut=shortcut,
                    is_hidden=is_hidden,
                    is_seed=is_seed,
                    is_autre_precisez=is_autre_precisez,
                    is_list_field=is_list_field,
                    response_count=nb_rep,
                    is_precoded=is_precoded,
                    precoded_with=(qdict[closed_qid].shortcut if has_coding else ""),
                    precoded_closed_column=(f"QID_{closed_qid}" if has_coding else None),
                    precoded_options=(
                        [
                            modalities.captions[rid]
                            for rid in modalities.by_question.get(closed_qid, [])
                        ]
                        if has_coding and modalities
                        else []
                    ),
                    precoded_option_ids=(
                        list(modalities.by_question.get(closed_qid, []))
                        if has_coding and modalities
                        else []
                    ),
                    precoded_max_responses=(qdict[closed_qid].max_responses if has_coding else 1),
                    coding_kind=coding_kind,
                )
            )
        return results

    def _closed_codes_by_interview(
        self, conn, survey_id: int, tbl: str, interview_tbl: str, closed_column: str
    ) -> dict[int, tuple[list[int], str]]:
        """Codes (and captions) chosen by the interviewer in the closed half of a precoded question."""
        closed_qid = int(closed_column[4:])
        with self.cca_engine.connect() as cca_conn:
            blob = self._load_qex_blob(cca_conn, survey_id)
        captions = parse_qex_modalities(blob).captions if blob else {}
        rows = (
            conn.execute(
                text(
                    f"""
                SELECT d.InterviewID, d.ClosedData
                FROM [dbo].[{tbl}] d WITH (NOLOCK)
                INNER JOIN [dbo].[{interview_tbl}] i WITH (NOLOCK)
                    ON i.InterviewID = d.InterviewID
                WHERE i.Completed = 1
                  AND d.QuestionID = :qid
                  AND d.ClosedData IS NOT NULL
                ORDER BY d.InterviewID, d.DataOrder
                """
                ),
                {"qid": closed_qid},
            )
            .mappings()
            .all()
        )
        coded: dict[int, list[int]] = {}
        for row in rows:
            code = int(row["ClosedData"])
            if code < 0:
                continue
            values = coded.setdefault(int(row["InterviewID"]), [])
            if code not in values:
                values.append(code)
        return {
            iid: (ids, " ; ".join(captions.get(c, f"modalité n°{c}") for c in ids))
            for iid, ids in coded.items()
        }

    def list_open_questions(
        self, survey_id: int, include_hidden: bool = True
    ) -> list[OpenQuestionInfo]:
        eav_data_table = f"Askia{int(survey_id):04d}Data"
        eav_interview_table = f"Askia{int(survey_id):04d}Interview"

        with self.surveys_engine.connect() as conn:
            eav_tables = set(
                conn.execute(
                    text(
                        "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                        "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_TYPE = 'BASE TABLE' "
                        "AND TABLE_NAME IN (:d_tbl, :i_tbl)"
                    ),
                    {"d_tbl": eav_data_table, "i_tbl": eav_interview_table},
                )
                .scalars()
                .all()
            )
        if eav_data_table in eav_tables and eav_interview_table in eav_tables:
            return self._list_eav_open_questions(
                survey_id, eav_data_table, eav_interview_table, include_hidden=include_hidden
            )

        main_table = f"Survey_{int(survey_id)}"
        loop_pattern = f"Survey_{int(survey_id)}_%"

        tables_query = text(
            """
            SELECT TABLE_NAME
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = 'dbo'
              AND TABLE_TYPE = 'BASE TABLE'
              AND (TABLE_NAME = :main_table OR TABLE_NAME LIKE :loop_pattern)
            ORDER BY TABLE_NAME
            """
        )
        cols_query = text(
            """
            SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = 'dbo'
              AND TABLE_NAME = :table_name
            ORDER BY ORDINAL_POSITION
            """
        )

        results: list[OpenQuestionInfo] = []
        with self.surveys_engine.connect() as conn:
            table_rows = (
                conn.execute(tables_query, {"main_table": main_table, "loop_pattern": loop_pattern})
                .scalars()
                .all()
            )

            for tbl in table_rows:
                validate_sql_identifier(tbl)
                col_rows = conn.execute(cols_query, {"table_name": tbl}).mappings().all()
                col_names = {r["COLUMN_NAME"] for r in col_rows}

                # Strictly require InterviewID and Completed columns before exposing any table
                if "InterviewID" not in col_names or "Completed" not in col_names:
                    continue

                is_loop = tbl != main_table
                loop_col = next((c for c in _LOOP_COL_CANDIDATES if c in col_names), None)

                for col in col_rows:
                    col_name = str(col["COLUMN_NAME"])
                    data_type = str(col["DATA_TYPE"]).lower()
                    if data_type not in ("nvarchar", "ntext"):
                        continue
                    if col_name.lower().startswith("quota") or col_name in (
                        "InterviewID",
                        "Completed",
                        "Agent",
                        "AgentName",
                    ):
                        continue

                    raw_len = col["CHARACTER_MAXIMUM_LENGTH"]
                    # SQL Server uses -1 for NVARCHAR(MAX) and 1073741823 for NTEXT
                    max_length = (
                        0
                        if raw_len is None or int(raw_len) < 0 or data_type == "ntext"
                        else int(raw_len)
                    )
                    results.append(
                        OpenQuestionInfo(
                            survey_id=survey_id,
                            table_name=tbl,
                            column_name=col_name,
                            question_label=col_name,
                            data_type=data_type,
                            max_length=max_length,
                            is_loop=is_loop,
                            loop_column=loop_col if is_loop else None,
                            shortcut=col_name,
                            is_seed="seed" in col_name.lower(),
                        )
                    )
        return results

    def _resolve_loop_column(self, conn, table_name: str) -> str | None:
        cols = (
            conn.execute(
                text(
                    """
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = :table_name
                """
                ),
                {"table_name": table_name},
            )
            .scalars()
            .all()
        )
        col_set = set(cols)
        return next((c for c in _LOOP_COL_CANDIDATES if c in col_set), None)

    def extract_open_responses(
        self, survey_id: int, questions: list[OpenQuestionSelection]
    ) -> list[ExtractedVerbatim]:
        extracted: list[ExtractedVerbatim] = []
        with self.surveys_engine.connect() as conn:
            for q in questions:
                tbl = validate_sql_identifier(q.table_name)
                col = validate_sql_identifier(q.column_name)

                if self._is_eav_table(tbl, col):
                    qid = int(col[4:])
                    interview_tbl = validate_sql_identifier(f"{tbl[:-4]}Interview")
                    sql = text(
                        f"""
                        SELECT d.InterviewID, d.DataOrder AS loop_iter, CAST(d.OpenData AS NVARCHAR(MAX)) AS raw_val
                        FROM [dbo].[{tbl}] d WITH (NOLOCK)
                        INNER JOIN [dbo].[{interview_tbl}] i WITH (NOLOCK)
                            ON i.InterviewID = d.InterviewID
                        WHERE i.Completed = 1
                          AND d.QuestionID = :qid
                          AND d.OpenData IS NOT NULL
                          AND DATALENGTH(d.OpenData) > 0
                        ORDER BY d.InterviewID, d.DataOrder
                        """
                    )
                    rows = conn.execute(sql, {"qid": qid}).mappings().all()
                    coded: dict[int, str] = {}
                    if q.precoded_closed_column and self._is_eav_table(
                        tbl, q.precoded_closed_column
                    ):
                        coded = self._closed_codes_by_interview(
                            conn, survey_id, tbl, interview_tbl, q.precoded_closed_column
                        )
                    for row in rows:
                        raw_text = str(row["raw_val"] or "")
                        extracted.append(
                            ExtractedVerbatim(
                                survey_id=survey_id,
                                target_table=tbl,
                                interview_id=int(row["InterviewID"]),
                                loop_iteration=int(row["loop_iter"]),
                                question_shortcut=col,
                                question_label=q.question_label or col,
                                max_length=0,
                                raw_text=raw_text,
                                raw_hash=compute_askia_text_hash(raw_text),
                                precoded_codes=(
                                    coded.get(
                                        int(row["InterviewID"]), ([], "(aucune modalité codée)")
                                    )[1]
                                    if q.precoded_closed_column
                                    else None
                                ),
                                precoded_code_ids=(
                                    coded.get(int(row["InterviewID"]), ([], ""))[0]
                                    if q.precoded_closed_column
                                    else None
                                ),
                            )
                        )
                    continue

                loop_col = (
                    validate_sql_identifier(q.loop_column)
                    if q.loop_column
                    else (self._resolve_loop_column(conn, tbl) if q.is_loop else None)
                )

                if loop_col:
                    sql = text(
                        f"SELECT [InterviewID], [{loop_col}] AS loop_iter, [{col}] AS raw_val "
                        f"FROM [dbo].[{tbl}] WITH (NOLOCK) "
                        f"WHERE [Completed] = 1 AND [{col}] IS NOT NULL "
                        f"ORDER BY [InterviewID], [{loop_col}]"
                    )
                else:
                    sql = text(
                        f"SELECT [InterviewID], NULL AS loop_iter, [{col}] AS raw_val "
                        f"FROM [dbo].[{tbl}] WITH (NOLOCK) "
                        f"WHERE [Completed] = 1 AND [{col}] IS NOT NULL "
                        f"ORDER BY [InterviewID]"
                    )

                rows = conn.execute(sql).mappings().all()
                for row in rows:
                    raw_text = str(row["raw_val"] or "")
                    extracted.append(
                        ExtractedVerbatim(
                            survey_id=survey_id,
                            target_table=tbl,
                            interview_id=int(row["InterviewID"]),
                            loop_iteration=(
                                int(row["loop_iter"]) if row["loop_iter"] is not None else None
                            ),
                            question_shortcut=col,
                            question_label=q.question_label or col,
                            max_length=q.max_length,
                            raw_text=raw_text,
                            raw_hash=compute_askia_text_hash(raw_text),
                        )
                    )
        return extracted

    def replace_closed_codes(self, request: AskiaRecodeRequest) -> AskiaRecodeOutcome:
        """Rewrite the ClosedData rows of one interview / closed question in one transaction,
        only if Askia still holds the codes the reviewer saw (optimistic check)."""
        tbl = validate_sql_identifier(request.target_table)
        col = validate_sql_identifier(request.closed_column)
        if not self._is_eav_table(tbl, col):
            raise ValueError(
                "Rectification du codage disponible uniquement pour les tables Askia####Data"
            )
        if self.is_read_only_for(request.survey_id) or not table_belongs_to_survey(
            tbl, int(request.survey_id)
        ):
            raise PermissionError(
                f"L'étude #{request.survey_id} est en lecture seule : codage non modifiable"
            )
        engine = self.surveys_write_engine if self.read_only else self.surveys_engine
        assert engine is not None
        qid = int(col[4:])
        params = {"iid": int(request.interview_id), "qid": qid}
        with engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        f"SELECT DataOrder, LoopID1, ClosedData, Duration, AnonymizationType "
                        f"FROM [dbo].[{tbl}] WITH (UPDLOCK, HOLDLOCK) "
                        f"WHERE InterviewID = :iid AND QuestionID = :qid ORDER BY DataOrder"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            if any(r["LoopID1"] is not None for r in rows):
                return AskiaRecodeOutcome(
                    success=False,
                    current_ids=[],
                    error_message="Question dans une boucle : rectification non prise en charge",
                )
            current = [int(r["ClosedData"]) for r in rows if r["ClosedData"] is not None]
            if current != list(request.expected_ids):
                return AskiaRecodeOutcome(
                    success=False,
                    current_ids=current,
                    error_message="Le codage a été modifié dans Askia depuis l'extraction",
                )
            first = rows[0] if rows else None
            conn.execute(
                text(
                    f"DELETE FROM [dbo].[{tbl}] "
                    f"WHERE InterviewID = :iid AND QuestionID = :qid AND LoopID1 IS NULL"
                ),
                params,
            )
            for order, code in enumerate(request.new_ids, start=1):
                conn.execute(
                    text(
                        f"INSERT INTO [dbo].[{tbl}] "
                        f"(InterviewID, LoopID1, QuestionID, DataOrder, Duration, AnonymizationType, ClosedData) "
                        f"VALUES (:iid, NULL, :qid, :ord, :dur, :anon, :code)"
                    ),
                    {
                        **params,
                        "ord": order,
                        "dur": first["Duration"] if (first is not None and order == 1) else None,
                        "anon": (
                            first["AnonymizationType"]
                            if first is not None and first["AnonymizationType"] is not None
                            else 0
                        ),
                        "code": int(code),
                    },
                )
        logger.info(
            "askia_closed_codes_replaced",
            survey_id=request.survey_id,
            interview_id=request.interview_id,
            question=col,
            previous=current,
            new=list(request.new_ids),
        )
        return AskiaRecodeOutcome(success=True, current_ids=list(request.new_ids))

    def get_interview_seeds(self, survey_id: int, interview_ids: list[int]) -> dict[int, str]:
        return _resolve_interview_seeds(self, survey_id, interview_ids)

    def apply_updates_transactionally(self, updates: list[AskiaCellUpdate]) -> AskiaPushOutcome:
        write_engine = self._write_engine_for(updates)
        if write_engine is None:
            logger.warning("askia_sql_write_blocked_read_only", attempted_updates=len(updates))
            return AskiaPushOutcome(
                success=False,
                conflict_item_ids=[],
                applied_texts={},
                truncated_item_ids=[],
                error_message=(
                    "Mode lecture seule actif (ASKIA_READ_ONLY=true) : "
                    "toute modification sur SQL Server Askia est strictement bloquée."
                ),
            )
        if not updates:
            return AskiaPushOutcome(
                success=True, conflict_item_ids=[], applied_texts={}, truncated_item_ids=[]
            )

        conflict_ids: list[int] = []
        applied_texts: dict[int, str] = {}
        truncated_ids: list[int] = []

        with write_engine.connect() as conn:
            trans = conn.begin()
            try:
                for upd in updates:
                    tbl = validate_sql_identifier(upd.target_table)
                    col = validate_sql_identifier(upd.question_shortcut)
                    final_text, was_truncated = enforce_truncation_guard(
                        upd.new_text, upd.max_length
                    )
                    if was_truncated:
                        truncated_ids.append(upd.item_id)

                    if self._is_eav_table(tbl, col):
                        qid = int(col[4:])
                        interview_tbl = validate_sql_identifier(f"{tbl[:-4]}Interview")
                        data_order = upd.loop_iteration if upd.loop_iteration is not None else 1
                        current_row = (
                            conn.execute(
                                text(
                                    f"""
                                SELECT CAST(d.OpenData AS NVARCHAR(MAX)) AS current_val, i.Completed
                                FROM [dbo].[{tbl}] d WITH (UPDLOCK, HOLDLOCK)
                                INNER JOIN [dbo].[{interview_tbl}] i ON i.InterviewID = d.InterviewID
                                WHERE d.InterviewID = :interview_id
                                  AND d.QuestionID = :qid
                                  AND d.DataOrder = :data_order
                                """
                                ),
                                {
                                    "interview_id": upd.interview_id,
                                    "qid": qid,
                                    "data_order": data_order,
                                },
                            )
                            .mappings()
                            .first()
                        )

                        if (
                            current_row is None
                            or not bool(current_row["Completed"])
                            or compute_askia_text_hash(current_row["current_val"])
                            != upd.expected_hash
                        ):
                            conflict_ids.append(upd.item_id)
                            continue

                        upd_res = conn.execute(
                            text(
                                f"""
                                UPDATE [dbo].[{tbl}]
                                SET [OpenData] = :new_text
                                WHERE [InterviewID] = :interview_id
                                  AND [QuestionID] = :qid
                                  AND [DataOrder] = :data_order
                                """
                            ).bindparams(bindparam("new_text", type_=Unicode)),
                            {
                                "new_text": final_text,
                                "interview_id": upd.interview_id,
                                "qid": qid,
                                "data_order": data_order,
                            },
                        )
                        if upd_res.rowcount != 1:
                            conflict_ids.append(upd.item_id)
                        else:
                            applied_texts[upd.item_id] = final_text
                        continue

                    loop_clause = ""
                    params: dict = {
                        "new_text": final_text,
                        "interview_id": upd.interview_id,
                        "expected_hash": upd.expected_hash,
                    }
                    if upd.loop_iteration is not None:
                        loop_col = validate_sql_identifier(
                            upd.loop_column or self._resolve_loop_column(conn, tbl) or "Iteration"
                        )
                        loop_clause = f" AND [{loop_col}] = :loop_iteration"
                        params["loop_iteration"] = upd.loop_iteration

                    # Lock row & compare UTF-16LE SHA-256 in Python for SQL Server 2008 R2+ compatibility
                    cur_row = (
                        conn.execute(
                            text(
                                f"""
                            SELECT CAST([{col}] AS NVARCHAR(MAX)) AS current_val
                            FROM [dbo].[{tbl}] WITH (UPDLOCK, HOLDLOCK)
                            WHERE [InterviewID] = :interview_id
                              AND [Completed] = 1
                              {loop_clause}
                            """
                            ),
                            {k: v for k, v in params.items() if k != "new_text"},
                        )
                        .mappings()
                        .first()
                    )

                    if (
                        cur_row is None
                        or compute_askia_text_hash(cur_row["current_val"]) != upd.expected_hash
                    ):
                        conflict_ids.append(upd.item_id)
                        continue

                    stmt = text(
                        f"""
                        UPDATE [dbo].[{tbl}]
                        SET [{col}] = :new_text
                        WHERE [InterviewID] = :interview_id
                          AND [Completed] = 1
                          {loop_clause}
                        """
                    ).bindparams(bindparam("new_text", type_=Unicode))

                    res = conn.execute(
                        stmt, {k: v for k, v in params.items() if k != "expected_hash"}
                    )
                    if res.rowcount != 1:
                        conflict_ids.append(upd.item_id)
                    else:
                        applied_texts[upd.item_id] = final_text

                if conflict_ids:
                    trans.rollback()
                    logger.warning(
                        "askia_sql_push_conflict_rollback",
                        conflict_item_ids=conflict_ids,
                        total_updates=len(updates),
                    )
                    return AskiaPushOutcome(
                        success=False,
                        conflict_item_ids=conflict_ids,
                        applied_texts={},
                        truncated_item_ids=truncated_ids,
                        error_message=(
                            "Conflit optimiste détecté : certaines réponses ont été modifiées dans Askia "
                            "ou ne sont plus à l'état Completed=1. Transaction annulée."
                        ),
                    )

                trans.commit()
                logger.info(
                    "askia_sql_push_committed",
                    updated_count=len(updates),
                    truncated_count=len(truncated_ids),
                )
                return AskiaPushOutcome(
                    success=True,
                    conflict_item_ids=[],
                    applied_texts=applied_texts,
                    truncated_item_ids=truncated_ids,
                )
            except Exception as exc:
                trans.rollback()
                logger.exception("askia_sql_push_error", error=str(exc))
                raise


class SandboxAskiaGateway:
    """Local SQLite-backed Askia gateway reproducing production safety checks."""

    def __init__(self, sandbox_engine: Engine) -> None:
        self.engine = sandbox_engine
        ensure_sandbox_askia_seeded(self.engine)

    def list_surveys(self) -> list[AskiaSurveyInfo]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT SurveyID, Name, Path FROM CCA_Surveys WHERE Deleted = 0 ORDER BY SurveyID DESC"
                    )
                )
                .mappings()
                .all()
            )
        return [
            AskiaSurveyInfo(
                survey_id=int(r["SurveyID"]),
                name=str(r["Name"]),
                path=str(r["Path"]),
            )
            for r in rows
        ]

    def list_open_questions(
        self, survey_id: int, include_hidden: bool = True
    ) -> list[OpenQuestionInfo]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    SELECT SurveyID, TableName, ColumnName, QuestionLabel, DataType, MaxLength, IsLoop, LoopColumn
                    FROM Sandbox_Question_Meta
                    WHERE SurveyID = :survey_id
                    ORDER BY IsLoop, TableName, ColumnName
                    """
                    ),
                    {"survey_id": survey_id},
                )
                .mappings()
                .all()
            )
        return [
            OpenQuestionInfo(
                survey_id=int(r["SurveyID"]),
                table_name=str(r["TableName"]),
                column_name=str(r["ColumnName"]),
                question_label=str(r["QuestionLabel"]),
                data_type=str(r["DataType"]),
                max_length=int(r["MaxLength"]),
                is_loop=bool(r["IsLoop"]),
                loop_column=r["LoopColumn"],
                shortcut=str(r["ColumnName"]),
                is_seed=is_seed_question_name(str(r["ColumnName"]), str(r["QuestionLabel"])),
            )
            for r in rows
        ]

    def extract_open_responses(
        self, survey_id: int, questions: list[OpenQuestionSelection]
    ) -> list[ExtractedVerbatim]:
        extracted: list[ExtractedVerbatim] = []
        with self.engine.connect() as conn:
            for q in questions:
                tbl = validate_sql_identifier(q.table_name)
                col = validate_sql_identifier(q.column_name)
                loop_col = validate_sql_identifier(q.loop_column) if q.loop_column else None

                if loop_col:
                    sql = text(
                        f"SELECT InterviewID, {loop_col} AS loop_iter, {col} AS raw_val "
                        f"FROM {tbl} WHERE Completed = 1 AND {col} IS NOT NULL "
                        f"ORDER BY InterviewID, {loop_col}"
                    )
                else:
                    sql = text(
                        f"SELECT InterviewID, NULL AS loop_iter, {col} AS raw_val "
                        f"FROM {tbl} WHERE Completed = 1 AND {col} IS NOT NULL "
                        f"ORDER BY InterviewID"
                    )

                rows = conn.execute(sql).mappings().all()
                for row in rows:
                    raw_text = str(row["raw_val"] or "")
                    extracted.append(
                        ExtractedVerbatim(
                            survey_id=survey_id,
                            target_table=tbl,
                            interview_id=int(row["InterviewID"]),
                            loop_iteration=(
                                int(row["loop_iter"]) if row["loop_iter"] is not None else None
                            ),
                            question_shortcut=col,
                            question_label=q.question_label or col,
                            max_length=q.max_length,
                            raw_text=raw_text,
                            raw_hash=compute_askia_text_hash(raw_text),
                        )
                    )
        return extracted

    def get_interview_seeds(self, survey_id: int, interview_ids: list[int]) -> dict[int, str]:
        return _resolve_interview_seeds(self, survey_id, interview_ids)

    def replace_closed_codes(self, request: AskiaRecodeRequest) -> AskiaRecodeOutcome:
        raise ValueError("Le bac à sable ne contient pas de questions précodées")

    def apply_updates_transactionally(self, updates: list[AskiaCellUpdate]) -> AskiaPushOutcome:
        if not updates:
            return AskiaPushOutcome(
                success=True, conflict_item_ids=[], applied_texts={}, truncated_item_ids=[]
            )

        conflict_ids: list[int] = []
        applied_texts: dict[int, str] = {}
        truncated_ids: list[int] = []

        with self.engine.connect() as conn:
            trans = conn.begin()
            try:
                for upd in updates:
                    tbl = validate_sql_identifier(upd.target_table)
                    col = validate_sql_identifier(upd.question_shortcut)
                    final_text, was_truncated = enforce_truncation_guard(
                        upd.new_text, upd.max_length
                    )
                    if was_truncated:
                        truncated_ids.append(upd.item_id)

                    params: dict = {"interview_id": upd.interview_id}
                    loop_clause = ""
                    if upd.loop_iteration is not None:
                        loop_col = validate_sql_identifier(upd.loop_column or "Iteration")
                        loop_clause = f" AND {loop_col} = :loop_iteration"
                        params["loop_iteration"] = upd.loop_iteration

                    select_sql = text(
                        f"SELECT {col} AS current_val, Completed "
                        f"FROM {tbl} WHERE InterviewID = :interview_id {loop_clause}"
                    )
                    current_row = conn.execute(select_sql, params).mappings().first()
                    if current_row is None or int(current_row["Completed"]) != 1:
                        conflict_ids.append(upd.item_id)
                        continue

                    current_hash = compute_askia_text_hash(current_row["current_val"])
                    if current_hash != upd.expected_hash:
                        conflict_ids.append(upd.item_id)
                        continue

                    update_params = {**params, "new_text": final_text}
                    conn.execute(
                        text(
                            f"UPDATE {tbl} SET {col} = :new_text "
                            f"WHERE InterviewID = :interview_id AND Completed = 1 {loop_clause}"
                        ),
                        update_params,
                    )
                    applied_texts[upd.item_id] = final_text

                if conflict_ids:
                    trans.rollback()
                    logger.warning(
                        "sandbox_askia_push_conflict_rollback",
                        conflict_item_ids=conflict_ids,
                        total_updates=len(updates),
                    )
                    return AskiaPushOutcome(
                        success=False,
                        conflict_item_ids=conflict_ids,
                        applied_texts={},
                        truncated_item_ids=truncated_ids,
                        error_message=(
                            "Conflit optimiste détecté : certaines réponses ont été modifiées ailleurs "
                            "depuis l'extraction. Transaction annulée."
                        ),
                    )

                trans.commit()
                logger.info(
                    "sandbox_askia_push_committed",
                    updated_count=len(updates),
                    truncated_count=len(truncated_ids),
                )
                return AskiaPushOutcome(
                    success=True,
                    conflict_item_ids=[],
                    applied_texts=applied_texts,
                    truncated_item_ids=truncated_ids,
                )
            except Exception as exc:
                trans.rollback()
                logger.exception("sandbox_askia_push_error", error=str(exc))
                raise
