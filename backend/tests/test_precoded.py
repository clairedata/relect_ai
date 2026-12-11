"""Precoded questions: an open question immediately followed by a closed one with the same
short label (Q12o typed, then coded into Q12). The coding is extracted and sent to the AI."""

import io
import json
import struct
import zipfile

import pytest

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.prefilter import apply_deterministic_prefilter
from app.ai.prompts import (
    InterviewAnswerEntry,
    InterviewCoherencePromptItem,
    VerbatimPromptItem,
    build_batch_user_prompt,
    build_interview_coherence_prompt,
)
from app.ai.providers import MockLLMProvider
from app.core.security import compute_askia_text_hash
from app.db.models import QCBatch, QCItem
from app.db.qex_parser import (
    QEX_TYPE_CLOSED,
    QEX_TYPE_NUMERIC,
    QEX_TYPE_OPEN,
    QexQuestionMeta,
    find_precoded_pairs,
    parse_qex_modalities,
    parse_qex_questions,
)


def _meta(qid, shortcut, qtype, position, label=None):
    return QexQuestionMeta(
        question_id=qid,
        shortcut=shortcut,
        label=label or shortcut,
        position=position,
        qtype=qtype,
    )


def test_open_then_closed_with_same_short_label_is_precoded():
    questions = {
        m.question_id: m
        for m in [
            _meta(1, "Q12o", QEX_TYPE_OPEN, 10, "Quels labels connaissez-vous ?"),
            _meta(2, "Q12", QEX_TYPE_CLOSED, 20, "Quels labels connaissez-vous ?"),
            # "Autre, précisez" followed by an unrelated closed question: not a pair
            _meta(3, "Q1_Autres_précisez", QEX_TYPE_OPEN, 30, "Autre : précisez"),
            _meta(4, "QREC", QEX_TYPE_CLOSED, 40),
            # Same caption but a numeric question in between: not consecutive
            _meta(5, "Q13o", QEX_TYPE_OPEN, 50, "Décrivez le logo"),
            _meta(6, "Q13bis", QEX_TYPE_NUMERIC, 60),
            _meta(7, "Q13", QEX_TYPE_CLOSED, 70, "Décrivez le logo"),
            # Closed first, open second: wrong order
            _meta(8, "Q20", QEX_TYPE_CLOSED, 80),
            _meta(9, "Q20o", QEX_TYPE_OPEN, 90),
            # Same caption, different shortcut, consecutive: a pair
            _meta(10, "LOGO_TXT", QEX_TYPE_OPEN, 100, "<b>Décrivez</b> la marque"),
            _meta(11, "LOGO_COD", QEX_TYPE_CLOSED, 110, "Décrivez la marque"),
        ]
    }
    assert find_precoded_pairs(questions) == {1: 2, 10: 11}


def _cstring(value: str) -> bytes:
    data = value.encode("utf-16-le")
    return b"\xff\xfe\xff" + bytes([len(value)]) + data


def _question_record(qid: int, shortcut: str, qtype: int, hidden: int = 0) -> bytes:
    flags = struct.pack("<HHHH", 1, 4, qtype, hidden)
    return (
        b"\x00\x00\x01\x80"
        + struct.pack("<I", qid)
        + _cstring(shortcut)
        + flags
        + _cstring("Quels labels connaissez-vous ?")
        + b"\x00" * 40
    )


def _modality_record(rid: int, caption: str) -> bytes:
    return (
        b"\x03\x80"
        + struct.pack("<I", rid)
        + b"\x00" * 6
        + b"\xae\x47\xe1\xfa\x7f\x84\x2e\xc1"
        + struct.pack("<I", 1)
        + struct.pack("<I", 0x040C)
        + _cstring(caption)
        + b"\x00" * 20
    )


def _qex_blob() -> bytes:
    raw = (
        b"\x00" * 16
        + _question_record(505, "Q12o", QEX_TYPE_OPEN, hidden=1)
        + _question_record(506, "Q12", QEX_TYPE_CLOSED)
        + _modality_record(3885, "Label bio européen")
        + _modality_record(3890, "IGP")
        + _question_record(507, "Q13", QEX_TYPE_CLOSED)
        + _modality_record(3897, "Réponse complète")
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data", raw)
    return buf.getvalue()


def test_qex_decodes_question_types_and_closed_responses():
    blob = _qex_blob()
    questions = parse_qex_questions(blob)
    assert questions[505].qtype == QEX_TYPE_OPEN and questions[505].is_hidden
    assert questions[506].qtype == QEX_TYPE_CLOSED and not questions[506].is_hidden
    assert find_precoded_pairs(questions) == {505: 506}

    modalities = parse_qex_modalities(blob, questions)
    assert modalities.captions == {
        3885: "Label bio européen",
        3890: "IGP",
        3897: "Réponse complète",
    }
    assert modalities.by_question == {506: [3885, 3890], 507: [3897]}


def test_prompt_carries_coding_and_available_responses():
    options = ("Label bio européen", "IGP", "Demeter")
    prompt = build_batch_user_prompt(
        "QID_505",
        "[Précodée] Q12o — Labels",
        [
            VerbatimPromptItem(
                1, "bio", 0, coded_answer="Label bio européen ; IGP", precoded_options=options
            ),
            VerbatimPromptItem(2, "demeter", 0, coded_answer="Demeter", precoded_options=options),
        ],
    )
    payload = json.loads(prompt[prompt.index("{") :])
    assert payload["type_question"] == "précodée"
    assert payload["modalites_disponibles"] == list(options)
    assert payload["items"][0]["modalites_codees"] == "Label bio européen ; IGP"

    plain = build_batch_user_prompt("Q2", "Q2", [VerbatimPromptItem(3, "professeur", 0)])
    assert "type_question" not in plain and "modalites_codees" not in plain

    coherence = build_interview_coherence_prompt(
        [
            InterviewCoherencePromptItem(
                interview_id=1,
                answers=[InterviewAnswerEntry("Q12o", "bio", "CLEAN", coded_answer="IGP")],
            )
        ]
    )
    assert '"modalites_codees": "IGP"' in coherence


def _precoded_batch(SessionLocal, texts_and_codes):
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=148,
            survey_name="T",
            created_by="alice",
            status="READY_FOR_REVIEW",
            precoded_options=json.dumps({"QID_505": ["Label bio européen", "IGP", "Demeter"]}),
        )
        session.add(batch)
        session.flush()
        ids = []
        for i, (raw, codes) in enumerate(texts_and_codes):
            it = QCItem(
                batch_id=batch.batch_id,
                survey_id=148,
                target_table="Askia0148Data",
                interview_id=1 + i,
                question_shortcut="QID_505",
                question_label="[Précodée] Q12o — Labels",
                raw_text=raw,
                raw_hash=compute_askia_text_hash(raw),
                precoded_codes=codes,
                ai_status="PENDING",
            )
            session.add(it)
            session.flush()
            ids.append(it.item_id)
        session.commit()
        return batch.batch_id, ids


def test_precoded_answers_skip_the_cache_and_standard_code_shortcuts(test_engines):
    _, _, SessionLocal = test_engines
    _, ids = _precoded_batch(SessionLocal, [("NSP", "IGP")])
    with SessionLocal() as session:
        items = [session.get(QCItem, i) for i in ids]
        remaining, _ = apply_deterministic_prefilter(session, items)
        assert [it.item_id for it in remaining] == ids


@pytest.mark.asyncio
async def test_pipeline_sends_each_coding_to_the_ai(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    # Same wording, different coding: both must be analysed
    batch_id, _ = _precoded_batch(SessionLocal, [("bio", "IGP"), ("bio", "Label bio européen")])
    seen: list[VerbatimPromptItem] = []

    class Recording(MockLLMProvider):
        async def analyze_batch(self, question_shortcut, question_label, items, custom_prompt=None):
            seen.extend(items)
            return await super().analyze_batch(question_shortcut, question_label, items)

    await run_batch_ai_pipeline(
        batch_id=batch_id,
        session_factory=SessionLocal,
        provider=Recording(),
        settings=test_settings,
    )
    assert sorted(it.coded_answer for it in seen) == ["IGP", "Label bio européen"]
    assert all(it.precoded_options == ("Label bio européen", "IGP", "Demeter") for it in seen)


def test_existing_staging_database_gets_the_new_columns(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from app.db.session import _add_missing_columns

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE qc_batches (batch_id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE qc_items (item_id INTEGER PRIMARY KEY)"))
    _add_missing_columns(engine)
    assert "precoded_options" in {c["name"] for c in inspect(engine).get_columns("qc_batches")}
    assert "precoded_codes" in {c["name"] for c in inspect(engine).get_columns("qc_items")}


@pytest.mark.asyncio
async def test_a_modality_caption_never_replaces_the_verbatim(test_engines, test_settings):
    from app.ai.providers import AIBatchResponse, AIItemAnalysis

    _, _, SessionLocal = test_engines
    batch_id, ids = _precoded_batch(SessionLocal, [("sdfsdf", "IGP")])

    class CaptionCopier(MockLLMProvider):
        async def analyze_batch(self, question_shortcut, question_label, items, custom_prompt=None):
            return AIBatchResponse(
                results=[
                    AIItemAnalysis(
                        item_id=it.item_id,
                        status="SEMANTIC_ANOMALY",
                        proposed_text="igp",
                        reason="Codage incohérent",
                        confidence=0.9,
                    )
                    for it in items
                ]
            )

    await run_batch_ai_pipeline(
        batch_id=batch_id,
        session_factory=SessionLocal,
        provider=CaptionCopier(),
        settings=test_settings,
    )
    with SessionLocal() as session:
        item = session.get(QCItem, ids[0])
        assert item.ai_status == "SEMANTIC_ANOMALY"
        assert item.ai_proposed_text == "sdfsdf"


# --- Rectifying the coding of a precoded answer -------------------------------------------


class _FakeEavGateway:
    """Stands for SQL Server: holds the ClosedData codes of one interview / question."""

    def __init__(self, codes, writable=True):
        self.codes = list(codes)
        self.read_only = True
        self.writable = writable
        self.requests = []

    def is_read_only_for(self, survey_id):
        return not self.writable

    def replace_closed_codes(self, request):
        from app.db.askia_gateway import AskiaRecodeOutcome

        self.requests.append(request)
        if request.expected_ids != self.codes:
            return AskiaRecodeOutcome(
                success=False, current_ids=list(self.codes), error_message="Le codage a été modifié"
            )
        self.codes = list(request.new_ids)
        return AskiaRecodeOutcome(success=True, current_ids=list(self.codes))


def _recode_batch(SessionLocal, codes=(3885, 3890), max_responses=2):
    from app.services.precoded import PrecodedConfig, PrecodedOption, dump_precoded_config

    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=148,
            survey_name="T",
            created_by="alice",
            status="READY_FOR_REVIEW",
            precoded_options=dump_precoded_config(
                {
                    "QID_103703": PrecodedConfig(
                        closed_column="QID_505",
                        max_responses=max_responses,
                        options=[
                            PrecodedOption(3884, "AB - Agriculture biologique"),
                            PrecodedOption(3885, "Label bio européen"),
                            PrecodedOption(3890, "IGP"),
                        ],
                    )
                }
            ),
        )
        session.add(batch)
        session.flush()
        item = QCItem(
            batch_id=batch.batch_id,
            survey_id=148,
            target_table="Askia0148Data",
            interview_id=1,
            question_shortcut="QID_103703",
            question_label="[Précodée] Q12o — Labels",
            raw_text="bio",
            raw_hash=compute_askia_text_hash("bio"),
            precoded_codes="Label bio européen ; IGP",
            precoded_code_ids=json.dumps(list(codes)),
            ai_status="SEMANTIC_ANOMALY",
        )
        session.add(item)
        session.commit()
        return batch.batch_id, item.item_id


def test_recode_writes_new_codes_and_keeps_an_audit_trail(test_engines):
    from app.db.models import QCRecodeHistory
    from app.services.precoded import recode_item

    _, _, SessionLocal = test_engines
    _, item_id = _recode_batch(SessionLocal)
    gateway = _FakeEavGateway([3885, 3890])
    with SessionLocal() as session:
        # Given in any order: written in questionnaire order
        item = recode_item(session, gateway, item_id, [3885, 3884], "alice")
        assert gateway.codes == [3884, 3885]
        assert gateway.requests[0].closed_column == "QID_505"
        assert item.precoded_codes == "AB - Agriculture biologique ; Label bio européen"
        assert item.precoded_original_codes == "Label bio européen ; IGP"
        history = session.query(QCRecodeHistory).one()
        assert history.previous_captions == "Label bio européen ; IGP"
        assert history.applied_by == "alice"

        # A second change keeps the very first coding as "original"
        item = recode_item(session, gateway, item_id, [3890], "alice")
        assert item.precoded_original_codes == "Label bio européen ; IGP"
        assert gateway.codes == [3890]


def test_recode_refuses_invalid_choices_and_read_only_studies(test_engines):
    from app.services.precoded import RecodeNotAllowedError, recode_item

    _, _, SessionLocal = test_engines
    _, item_id = _recode_batch(SessionLocal, max_responses=1, codes=(3885,))
    gateway = _FakeEavGateway([3885])
    with SessionLocal() as session:
        for bad in ([], [9999], [3884, 3890], [3885]):
            with pytest.raises(RecodeNotAllowedError):
                recode_item(session, gateway, item_id, bad, "alice")
        with pytest.raises(RecodeNotAllowedError):
            recode_item(session, _FakeEavGateway([3885], writable=False), item_id, [3884], "alice")
    assert gateway.requests == []


def test_recode_conflict_reloads_what_askia_holds(test_engines):
    from app.services.precoded import RecodeConflictError, recode_item

    _, _, SessionLocal = test_engines
    _, item_id = _recode_batch(SessionLocal)
    gateway = _FakeEavGateway([3884])  # changed in Askia since the extraction
    with SessionLocal() as session:
        with pytest.raises(RecodeConflictError):
            recode_item(session, gateway, item_id, [3890], "alice")
        session.expire_all()
        item = session.get(QCItem, item_id)
        assert item.precoded_codes == "AB - Agriculture biologique"
        assert json.loads(item.precoded_code_ids) == [3884]
    assert gateway.codes == [3884]


def test_recode_api_lists_choices_and_applies_them(client, test_engines):
    from app.api.deps import get_askia_gateway

    _, _, SessionLocal = test_engines
    batch_id, item_id = _recode_batch(SessionLocal)
    gateway = _FakeEavGateway([3885, 3890])
    client.app.dependency_overrides[get_askia_gateway] = lambda: gateway

    questions = client.get(f"/api/batches/{batch_id}/precoded-questions").json()
    assert questions[0]["question_shortcut"] == "QID_103703"
    assert questions[0]["editable"] is True and questions[0]["max_responses"] == 2
    assert [o["id"] for o in questions[0]["options"]] == [3884, 3885, 3890]

    r = client.post(f"/api/items/{item_id}/recode", json={"code_ids": [3884]})
    assert r.status_code == 200, r.text
    assert r.json()["precoded_code_ids"] == [3884]
    assert client.post(f"/api/items/{item_id}/recode", json={"code_ids": [3884]}).status_code == 409
