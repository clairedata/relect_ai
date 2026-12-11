"""A sent answer can be corrected again and re-sent; going back uses the versioned history."""


def _push_one_correction(client):
    questions = client.get("/api/surveys/101/questions").json()
    batch = client.post(
        "/api/batches", json={"survey_id": 101, "questions": questions, "run_ai_sync": True}
    ).json()
    bid = batch["batch_id"]
    items = client.get(f"/api/batches/{bid}/items").json()
    item = next(it for it in items if it["ai_status"] == "ORTHO_FIX")
    r = client.post(
        f"/api/items/{item['item_id']}/decide",
        json={"decision": "APPROVED", "final_text": "Première correction"},
    )
    assert r.status_code == 200
    assert client.post(f"/api/batches/{bid}/push", json={}).json()["pushed_count"] == 1
    return bid, item


def _item(client, bid, item_id):
    return next(
        it for it in client.get(f"/api/batches/{bid}/items").json() if it["item_id"] == item_id
    )


def test_pushed_answer_can_be_edited_and_resent(client):
    bid, item = _push_one_correction(client)
    iid = item["item_id"]
    assert _item(client, bid, iid)["review_status"] == "PUSHED"

    r = client.post(
        f"/api/items/{iid}/decide",
        json={"decision": "APPROVED", "final_text": "Deuxième correction"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["review_status"] == "APPROVED"

    push = client.post(f"/api/batches/{bid}/push", json={}).json()
    assert push["success"] is True and push["pushed_count"] == 1
    again = _item(client, bid, iid)
    assert again["review_status"] == "PUSHED"
    assert again["raw_text"] == "Deuxième correction"  # what Askia now holds

    history = sorted(
        client.get("/api/history", params={"item_id": iid}).json(),
        key=lambda h: h["version_number"],
    )
    assert [h["version_number"] for h in history] == [1, 2]
    assert history[1]["previous_text"] == "Première correction"
    assert history[1]["applied_text"] == "Deuxième correction"

    # Going back to the original text still works after several sends
    rb = client.post("/api/rollback/cell", json={"item_id": iid, "target_version": 0})
    assert rb.status_code == 200 and rb.json()["success"] is True
    assert _item(client, bid, iid)["raw_text"] == item["raw_text"]


def test_pushed_answer_refuses_reject_and_identical_text(client):
    bid, item = _push_one_correction(client)
    iid = item["item_id"]
    reject = client.post(f"/api/items/{iid}/decide", json={"decision": "REJECTED"})
    assert reject.status_code == 409
    no_text = client.post(f"/api/items/{iid}/decide", json={"decision": "APPROVED"})
    assert no_text.status_code == 409
    same = client.post(
        f"/api/items/{iid}/decide",
        json={"decision": "APPROVED", "final_text": "Première correction"},
    )
    assert same.status_code == 409
    assert _item(client, bid, iid)["review_status"] == "PUSHED"
