"""'Autre, précisez' answers recoded into their closed question, and recoding on a read-only
study recorded in the staging database only (simulation, Askia untouched)."""

import json

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.prefilter import apply_deterministic_prefilter
from app.ai.prompts import VerbatimPromptItem
from app.ai.providers import MockLLMProvider
from app.core.security import compute_askia_text_hash
from app.db.models import QCBatch, QCItem, QCRecodeHistory
from app.db.qex_parser import (
    QEX_TYPE_CLOSED,
    QEX_TYPE_NUMERIC,
    QEX_TYPE_OPEN,
    QexQuestionMeta,
    find_autre_precisez_parents,
    find_precoded_pairs,
)
from app.services.precoded import (
    CODING_KIND_AUTRE,
    PrecodedConfig,
    PrecodedOption,
    dump_precoded_config,
    load_precoded_config,
    recode_item,
)


def _meta(qid, shortcut, qtype, position, label=None):
    return QexQuestionMeta(
        question_id=qid, shortcut=shortcut, label=label or shortcut, position=position, qtype=qtype
    )


def test_autre_precisez_is_attached_to_its_closed_question():
    questions = {
        m.question_id: m
        for m in [
            _meta(1, "Q1", QEX_TYPE_CLOSED, 10),
            _meta(2, "Q1_Autres_précisez", QEX_TYPE_OPEN, 20, "Autre : précisez"),
            _meta(3, "Q10", QEX_TYPE_CLOSED, 30),
            _meta(4, "Q10bis", QEX_TYPE_NUMERIC, 40),
            _meta(5, "Q10_Autre_frein_précisez", QEX_TYPE_OPEN, 50, "Autre frein, précisez"),
            # No closed question with the same short label: the closest closed one before it
            _meta(6, "Q22", QEX_TYPE_CLOSED, 60),
            _meta(7, "AP_Q22", QEX_TYPE_OPEN, 70, "Autre, précisez"),
            # Plain open question: never attached
            _meta(8, "Q2", QEX_TYPE_OPEN, 80, "Votre fonction ?"),
            # Same short label wins over the closest closed question
            _meta(9, "Q5", QEX_TYPE_CLOSED, 90),
            _meta(10, "Q6", QEX_TYPE_CLOSED, 100),
            _meta(11, "Q5_Autres_précisez", QEX_TYPE_OPEN, 110, "Autre : précisez"),
        ]
    }
    assert find_autre_precisez_parents(questions) == {2: 1, 5: 3, 7: 6, 11: 9}
    # The precoded pairing is unchanged: an "Autre" field is never a precoded question
    assert find_precoded_pairs(questions) == {}


class _FakeEavGateway:
    def __init__(self, codes, writable=True):
        self.codes = list(codes)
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


Q6_OPTIONS = [
    PrecodedOption(11, "Grande surface"),
    PrecodedOption(12, "Marché"),
    PrecodedOption(13, "Magasin bio"),
    PrecodedOption(99, "Autre"),
]


def _autre_batch(SessionLocal, raw="au marché", codes=(99,), survey_id=145):
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=survey_id,
            survey_name="T0237_OCC_Bio_France",
            created_by="alice",
            status="READY_FOR_REVIEW",
            precoded_options=dump_precoded_config(
                {
                    "QID_499": PrecodedConfig(
                        closed_column="QID_498",
                        kind=CODING_KIND_AUTRE,
                        max_responses=3,
                        options=Q6_OPTIONS,
                    )
                }
            ),
        )
        session.add(batch)
        session.flush()
        item = QCItem(
            batch_id=batch.batch_id,
            survey_id=survey_id,
            target_table=f"Askia{survey_id:04d}Data",
            interview_id=7,
            question_shortcut="QID_499",
            question_label="Q6_Autres_précisez — Autre : précisez",
            raw_text=raw,
            raw_hash=compute_askia_text_hash(raw),
            precoded_codes="Autre",
            precoded_code_ids=json.dumps(list(codes)),
            ai_status="PENDING",
        )
        session.add(item)
        session.commit()
        return batch.batch_id, item.item_id


def test_kind_survives_the_batch_json_and_old_batches_stay_precoded(test_engines):
    _, _, SessionLocal = test_engines
    batch_id, _ = _autre_batch(SessionLocal)
    with SessionLocal() as session:
        cfg = load_precoded_config(session.get(QCBatch, batch_id))["QID_499"]
        assert cfg.kind == "autre" and cfg.closed_column == "QID_498"
    old = QCBatch(precoded_options=json.dumps({"QID_505": {"closed_column": "QID_506"}}))
    assert load_precoded_config(old)["QID_505"].kind == "precoded"


def test_autre_text_matching_a_modality_is_recoded_in_askia(test_engines):
    _, _, SessionLocal = test_engines
    _, item_id = _autre_batch(SessionLocal, survey_id=148)
    gateway = _FakeEavGateway([99])
    with SessionLocal() as session:
        item = recode_item(session, gateway, item_id, [12], "alice")
        assert gateway.codes == [12]
        assert gateway.requests[0].closed_column == "QID_498"
        assert item.precoded_codes == "Marché"
        assert item.precoded_original_codes == "Autre"
        # The typed text is never touched by a recode
        assert item.raw_text == "au marché" and item.human_final_text is None
        assert session.query(QCRecodeHistory).one().is_simulation is False


def test_read_only_study_records_the_recode_locally_without_touching_askia(test_engines):
    _, _, SessionLocal = test_engines
    _, item_id = _autre_batch(SessionLocal)
    gateway = _FakeEavGateway([99], writable=False)
    with SessionLocal() as session:
        item = recode_item(session, gateway, item_id, [12], "alice")
        assert gateway.requests == [] and gateway.codes == [99]
        assert item.precoded_codes == "Marché"
        history = session.query(QCRecodeHistory).one()
        assert history.is_simulation is True
        assert json.loads(history.previous_ids) == [99]


def test_first_real_recode_after_a_simulation_checks_what_askia_really_holds(test_engines):
    _, _, SessionLocal = test_engines
    _, item_id = _autre_batch(SessionLocal)
    askia = _FakeEavGateway([99], writable=False)
    with SessionLocal() as session:
        recode_item(session, askia, item_id, [12], "alice")
        recode_item(session, askia, item_id, [13], "alice")
        # The study is opened for writing: Askia still holds "Autre"
        askia.writable = True
        item = recode_item(session, askia, item_id, [11], "alice")
        assert askia.requests[0].expected_ids == [99]
        assert askia.codes == [11] and item.precoded_codes == "Grande surface"
        # And the next real change compares with that real write
        recode_item(session, askia, item_id, [12], "alice")
        assert askia.requests[1].expected_ids == [11] and askia.codes == [12]


def test_api_exposes_kind_and_simulation(client, test_engines):
    from app.api.deps import get_askia_gateway

    _, _, SessionLocal = test_engines
    batch_id, item_id = _autre_batch(SessionLocal)
    gateway = _FakeEavGateway([99], writable=False)
    client.app.dependency_overrides[get_askia_gateway] = lambda: gateway

    (question,) = client.get(f"/api/batches/{batch_id}/precoded-questions").json()
    assert question["kind"] == "autre"
    assert question["editable"] is True and question["simulated"] is True

    r = client.post(f"/api/items/{item_id}/recode", json={"code_ids": [12]})
    assert r.status_code == 200, r.text
    assert r.json()["precoded_code_ids"] == [12]
    assert gateway.requests == []


async def test_autre_answers_are_analysed_like_plain_open_answers(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    batch_id, item_id = _autre_batch(SessionLocal, raw="NSP")
    with SessionLocal() as session:
        item = session.get(QCItem, item_id)
        apply_deterministic_prefilter(session, [item])
        # Standard code shortcut applies, as for any open answer
        assert item.ai_status == "CLEAN"

    batch_id, _ = _autre_batch(SessionLocal, raw="au marche")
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
    assert seen and all(it.coded_answer is None and it.precoded_options == () for it in seen)
