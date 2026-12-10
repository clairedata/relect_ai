"""End-to-end API integration test covering collaborative locking, review, push, and rollback."""


def test_full_collaborative_api_workflow(client):
    # 1. Health & Surveys
    health = client.get("/api/health").json()
    assert health["status"] == "ok"

    surveys = client.get("/api/surveys").json()
    assert len(surveys) >= 2

    questions = client.get("/api/surveys/101/questions").json()
    assert len(questions) == 3

    # 2. Extract + synchronous AI analysis
    create_resp = client.post(
        "/api/batches",
        headers={"X-QC-User": "claire.m"},
        json={
            "survey_id": 101,
            "questions": questions,
            "run_ai_sync": True,
        },
    )
    assert create_resp.status_code == 201
    batch = create_resp.json()
    assert batch["status"] == "READY_FOR_REVIEW"
    assert batch["stats"]["ortho_fix"] >= 1
    assert batch["stats"]["semantic_anomaly"] >= 1

    batch_id = batch["batch_id"]

    # 2b. Matrix endpoint returns 1 row per completed interview + global coherence column
    matrix_resp = client.get(f"/api/batches/{batch_id}/matrix")
    assert matrix_resp.status_code == 200
    matrix_data = matrix_resp.json()
    assert len(matrix_data["columns"]) == 3
    assert len(matrix_data["rows"]) >= 5
    # Interview 1007 (Completed=0) must never appear in matrix rows
    assert all(r["interview_id"] != 1007 for r in matrix_data["rows"])
    row_1003 = next(r for r in matrix_data["rows"] if r["interview_id"] == 1003)
    assert row_1003["global_status"] in ("WARNING", "INCOHERENT")
    assert row_1003["has_unreviewed_issues"] is True

    # 3. User claire.m claims items -> locks enforced against user bob.t
    claim_resp = client.post(
        f"/api/batches/{batch_id}/claim",
        headers={"X-QC-User": "claire.m"},
        json={"ai_status": "ALL_ACTIONABLE", "limit": 50},
    )
    assert claim_resp.status_code == 200
    claimed = claim_resp.json()["items"]
    assert len(claimed) >= 3

    ortho_item = next(it for it in claimed if it["ai_status"] == "ORTHO_FIX")

    # Bob cannot decide Claire's locked item -> 423 Locked
    locked_resp = client.post(
        f"/api/items/{ortho_item['item_id']}/decide",
        headers={"X-QC-User": "bob.t"},
        json={"decision": "APPROVED"},
    )
    assert locked_resp.status_code == 423

    # Claire approves the ortho fix
    approve_resp = client.post(
        f"/api/items/{ortho_item['item_id']}/decide",
        headers={"X-QC-User": "claire.m"},
        json={"decision": "APPROVED"},
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["review_status"] == "APPROVED"

    # 4. Push approved changes to Askia SQL
    push_resp = client.post(
        f"/api/batches/{batch_id}/push",
        headers={"X-QC-User": "claire.m"},
    )
    assert push_resp.status_code == 200
    push_data = push_resp.json()
    assert push_data["success"] is True
    assert push_data["pushed_count"] == 1
    assert "AskiaSupervisor" in (push_data["askia_sync_reminder"] or "")

    # 5. History & Rollback Level 3
    history = client.get("/api/history", params={"survey_id": 101}).json()
    assert len(history) == 1
    push_group_id = history[0]["push_group_id"]

    rb_resp = client.post(
        "/api/rollback/push-group",
        headers={"X-QC-User": "claire.m"},
        json={"push_group_id": push_group_id},
    )
    assert rb_resp.status_code == 200
    assert rb_resp.json()["success"] is True
    assert rb_resp.json()["restored_count"] == 1


def test_qex_filtering_keeps_visible_and_seed_only():
    """Verify visible + SEED + Autres_précisez filtering rule matching Askia QEX flags."""
    from app.db.qex_parser import QexQuestionMeta, is_autre_precisez_name

    entries = [
        QexQuestionMeta(question_id=1, shortcut="Q1o", label="Avis", is_hidden=False),
        QexQuestionMeta(question_id=2, shortcut="SEED1", label="SEED1", is_hidden=True),
        QexQuestionMeta(question_id=3, shortcut="ENQ", label="ENQ", is_hidden=True),
        QexQuestionMeta(question_id=4, shortcut="IDASK", label="IDASK", is_hidden=True),
        QexQuestionMeta(
            question_id=5,
            shortcut="Q2_Autres_précisez",
            label="Autre, précisez",
            is_hidden=True,
        ),
    ]
    kept = [
        e.shortcut
        for e in entries
        if not (
            e.is_hidden
            and "seed" not in e.shortcut.lower()
            and not is_autre_precisez_name(e.shortcut, e.label)
        )
    ]
    assert kept == ["Q1o", "SEED1", "Q2_Autres_précisez"]


def test_bulk_decide_and_openai_default_model(client, test_settings):
    from app.ai.privacy import PrivacyGuardProvider
    from app.ai.providers import OpenAICompatibleProvider, build_llm_provider

    # Verify OpenAI provider auto-picks gpt-4o-mini when llm_model is still gemini default
    openai_settings = test_settings.model_copy(
        update={"llm_provider": "openai", "llm_api_key": "sk-test-key"}
    )
    prov = build_llm_provider(openai_settings)
    # External providers are always wrapped by the personal-data masking guard
    assert isinstance(prov, PrivacyGuardProvider)
    assert isinstance(prov.inner, OpenAICompatibleProvider)
    assert prov.inner.model == "gpt-4o-mini"

    questions = client.get("/api/surveys/101/questions").json()
    create_resp = client.post(
        "/api/batches",
        headers={"X-QC-User": "claire.m"},
        json={"survey_id": 101, "questions": questions, "run_ai_sync": True},
    )
    batch_id = create_resp.json()["batch_id"]
    items = client.get(f"/api/batches/{batch_id}/items").json()
    target_ids = [it["item_id"] for it in items[:2]]

    bulk_resp = client.post(
        f"/api/batches/{batch_id}/bulk-decide",
        headers={"X-QC-User": "claire.m"},
        json={
            "item_ids": target_ids,
            "mode": "custom_text",
            "custom_text": "Correction en masse",
        },
    )
    assert bulk_resp.status_code == 200
    data = bulk_resp.json()
    assert data["updated_count"] == 2
    assert all(it["human_final_text"] == "Correction en masse" for it in data["items"])
    assert all(it["review_status"] == "APPROVED" for it in data["items"])

    # Global AI Command endpoint (must also clear prior human_final_text so UI updates)
    cmd_resp = client.post(
        f"/api/batches/{batch_id}/ai-command",
        headers={"X-QC-User": "claire.m"},
        json={
            "instruction": "Recoder livraison en Code 3: Livraison lente",
            "target_scope": "ALL",
        },
    )
    assert cmd_resp.status_code == 200
    cmd_data = cmd_resp.json()
    assert cmd_data["updated_count"] >= 1
    assert any("Code 3" in (it["ai_proposed_text"] or "") for it in cmd_data["items"])
    assert all(it["human_final_text"] is None for it in cmd_data["items"])


def test_seed_is_excluded_from_control_and_shown_as_interview_identifier(client, test_engines):
    """SEED items must identify interviews in matrix rows without appearing as controlled cells."""
    from app.db.models import QCBatch, QCItem

    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=101,
            survey_name="Test SEED",
            created_by="claire.m",
            status="READY_FOR_REVIEW",
        )
        session.add(batch)
        session.flush()
        session.add_all(
            [
                QCItem(
                    batch_id=batch.batch_id,
                    survey_id=101,
                    target_table="Survey_101",
                    interview_id=155,
                    question_shortcut="SEED1",
                    question_label="[SEED] SEED1 (1 rép.)",
                    max_length=50,
                    raw_text="SD-99155",
                    raw_hash=b"\x01" * 32,
                    ai_status="SKIPPED",
                    ai_reason="Identifiant SEED (non contrôlé)",
                    review_status="UNREVIEWED",
                ),
                QCItem(
                    batch_id=batch.batch_id,
                    survey_id=101,
                    target_table="Survey_101",
                    interview_id=155,
                    question_shortcut="Q1o",
                    question_label="Q1o — Avis",
                    max_length=500,
                    raw_text="bon service",
                    raw_hash=b"\x02" * 32,
                    ai_status="CLEAN",
                    ai_proposed_text="Bon service.",
                    review_status="UNREVIEWED",
                ),
            ]
        )
        session.commit()
        batch_id = batch.batch_id

    batch_out = client.get(f"/api/batches/{batch_id}").json()
    assert batch_out["stats"]["total"] == 1

    matrix = client.get(f"/api/batches/{batch_id}/matrix").json()
    assert [c["shortcut"] for c in matrix["columns"]] == ["Q1o"]
    assert len(matrix["rows"]) == 1
    assert matrix["rows"][0]["interview_id"] == 155
    assert matrix["rows"][0]["seed_value"] == "SD-99155"
    assert "Survey_101::SEED1" not in matrix["rows"][0]["cells"]


def test_phone_numbers_not_flagged_and_custom_prompt_reanalysis(client, test_engines):
    """Valid phone numbers must stay CLEAN, and custom_prompt reanalyze + CLEAN ai-command work."""
    from app.db.models import QCBatch, QCItem

    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=101,
            survey_name="Test Phone",
            created_by="claire.m",
            status="READY_FOR_REVIEW",
        )
        session.add(batch)
        session.flush()
        phone_item = QCItem(
            batch_id=batch.batch_id,
            survey_id=101,
            target_table="Survey_101",
            interview_id=1001,
            question_shortcut="QID_999",
            question_label="Numéro de téléphone",
            max_length=50,
            raw_text="0612345678",
            raw_hash=b"\x03" * 32,
            ai_status="SEMANTIC_ANOMALY",
            ai_reason="Ancienne fausse alerte",
            review_status="UNREVIEWED",
        )
        session.add(phone_item)
        session.commit()
        batch_id = batch.batch_id
        item_id = phone_item.item_id

    # Re-analyze with custom_prompt -> phone number must become CLEAN
    re_resp = client.post(
        f"/api/batches/{batch_id}/analyze?force=true&sync=true",
        headers={"X-QC-User": "claire.m"},
        json={"custom_prompt": "Les numéros de téléphone à 10 chiffres sont valides."},
    )
    assert re_resp.status_code == 200
    items = client.get(f"/api/batches/{batch_id}/items").json()
    assert len(items) == 1
    assert items[0]["item_id"] == item_id
    assert items[0]["ai_status"] == "CLEAN"

    # Global AI command can also reclassify items as CLEAN
    cmd_resp = client.post(
        f"/api/batches/{batch_id}/ai-command",
        headers={"X-QC-User": "claire.m"},
        json={"instruction": "Ces numéros sont valides, passe-les en CLEAN", "target_scope": "ALL"},
    )
    assert cmd_resp.status_code == 200
    assert cmd_resp.json()["updated_count"] == 1
    assert cmd_resp.json()["items"][0]["ai_status"] == "CLEAN"
