"""Authentication, roles, batch ownership and permanent AI instructions (real cookie login)."""

import pytest

from app.ai.providers import MockLLMProvider
from app.api.deps import get_llm_provider
from app.services.auth import create_user, hash_password, verify_password
from app.services.instructions import combine_instructions

PWD = "motdepasse-123"


@pytest.fixture()
def users(test_engines):
    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        create_user(session, "admin", PWD, role="admin")
        create_user(session, "alice", PWD)
        create_user(session, "bob", PWD)


def login(client, username):
    r = client.post("/api/auth/login", json={"username": username, "password": PWD})
    assert r.status_code == 200, r.text
    return r.json()


def create_batch(client):
    questions = client.get("/api/surveys/101/questions").json()
    r = client.post(
        "/api/batches", json={"survey_id": 101, "questions": questions, "run_ai_sync": True}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_password_hashing_roundtrip():
    stored = hash_password("secret-pass")
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("secret-pass", stored)
    assert not verify_password("autre", stored)
    assert not verify_password("secret-pass", "garbage")


def test_routes_require_login(auth_client, users):
    assert auth_client.get("/api/health").status_code == 200
    assert auth_client.get("/api/batches").status_code == 401
    assert auth_client.get("/api/surveys").status_code == 401
    assert auth_client.get("/api/history").status_code == 401
    # The old identity header is no longer trusted
    assert auth_client.get("/api/batches", headers={"X-QC-User": "admin"}).status_code == 401


def test_login_logout_and_me(auth_client, users):
    bad = auth_client.post("/api/auth/login", json={"username": "alice", "password": "faux"})
    assert bad.status_code == 401
    me = login(auth_client, "Alice")  # usernames are case-insensitive
    assert me == {"username": "alice", "display_name": "", "role": "reviewer"}
    assert auth_client.get("/api/auth/me").json()["username"] == "alice"
    assert auth_client.post("/api/auth/logout").status_code == 204
    assert auth_client.get("/api/auth/me").status_code == 401


def test_login_lockout_after_repeated_failures(auth_client, users):
    for _ in range(5):
        auth_client.post("/api/auth/login", json={"username": "bob", "password": "faux"})
    r = auth_client.post("/api/auth/login", json={"username": "bob", "password": PWD})
    assert r.status_code == 401
    assert "tentatives" in r.json()["detail"]


def test_batch_taken_by_someone_is_hidden_from_others(auth_client, users):
    login(auth_client, "alice")
    batch = create_batch(auth_client)
    bid = batch["batch_id"]
    assert batch["assigned_to"] == "alice"
    item_id = auth_client.get(f"/api/batches/{bid}/items").json()[0]["item_id"]

    # Bob: the batch does not exist for him
    login(auth_client, "bob")
    assert bid not in [b["batch_id"] for b in auth_client.get("/api/batches").json()]
    assert auth_client.get(f"/api/batches/{bid}").status_code == 404
    assert auth_client.get(f"/api/batches/{bid}/matrix").status_code == 404
    assert auth_client.post(f"/api/batches/{bid}/push", json={}).status_code == 404
    assert (
        auth_client.post(f"/api/items/{item_id}/decide", json={"decision": "APPROVED"}).status_code
        == 404
    )
    assert (
        auth_client.post(f"/api/batches/{bid}/assign", json={"assigned_to": "bob"}).status_code
        == 404
    )
    assert auth_client.post("/api/rollback/cell", json={"item_id": item_id}).status_code == 404

    # Admin sees every batch
    login(auth_client, "admin")
    assert bid in [b["batch_id"] for b in auth_client.get("/api/batches").json()]

    # Alice cannot hand her batch to Bob, but can release it
    login(auth_client, "alice")
    assert (
        auth_client.post(f"/api/batches/{bid}/assign", json={"assigned_to": "bob"}).status_code
        == 403
    )
    released = auth_client.post(f"/api/batches/{bid}/assign", json={"assigned_to": None})
    assert released.status_code == 200 and released.json()["assigned_to"] is None

    # Free batch: visible to Bob, who takes it; then hidden from Alice
    login(auth_client, "bob")
    assert bid in [b["batch_id"] for b in auth_client.get("/api/batches").json()]
    taken = auth_client.post(f"/api/batches/{bid}/assign", json={"assigned_to": "bob"})
    assert taken.status_code == 200 and taken.json()["assigned_to"] == "bob"
    login(auth_client, "alice")
    assert bid not in [b["batch_id"] for b in auth_client.get("/api/batches").json()]

    # Admin can reassign to anyone
    login(auth_client, "admin")
    r = auth_client.post(f"/api/batches/{bid}/assign", json={"assigned_to": "alice"})
    assert r.status_code == 200 and r.json()["assigned_to"] == "alice"


def test_user_management_is_admin_only(auth_client, users):
    login(auth_client, "alice")
    assert auth_client.get("/api/users").status_code == 403
    assert (
        auth_client.post("/api/users", json={"username": "eve", "password": PWD}).status_code == 403
    )

    login(auth_client, "admin")
    assert (
        auth_client.post("/api/users", json={"username": "eve", "password": "court"}).status_code
        == 422
    )
    created = auth_client.post(
        "/api/users", json={"username": "Eve", "password": PWD, "display_name": "Ève"}
    )
    assert created.status_code == 201 and created.json()["username"] == "eve"
    users_list = {u["username"]: u for u in auth_client.get("/api/users").json()}
    assert set(users_list) == {"admin", "alice", "bob", "eve"}

    # The last active administrator cannot be demoted or deactivated
    admin_id = users_list["admin"]["user_id"]
    assert auth_client.patch(f"/api/users/{admin_id}", json={"role": "reviewer"}).status_code == 409
    assert auth_client.patch(f"/api/users/{admin_id}", json={"is_active": False}).status_code == 409

    # Deactivating an account ends its sessions
    bob_id = users_list["bob"]["user_id"]
    login(auth_client, "bob")
    login(auth_client, "admin")
    assert auth_client.patch(f"/api/users/{bob_id}", json={"is_active": False}).status_code == 200
    r = auth_client.post("/api/auth/login", json={"username": "bob", "password": PWD})
    assert r.status_code == 401


def test_change_own_password(auth_client, users):
    login(auth_client, "alice")
    wrong = auth_client.post(
        "/api/auth/change-password",
        json={"current_password": "faux", "new_password": "nouveau-mdp-1"},
    )
    assert wrong.status_code == 400
    ok = auth_client.post(
        "/api/auth/change-password",
        json={"current_password": PWD, "new_password": "nouveau-mdp-1"},
    )
    assert ok.status_code == 204
    r = auth_client.post("/api/auth/login", json={"username": "alice", "password": "nouveau-mdp-1"})
    assert r.status_code == 200


def test_combine_instructions():
    assert combine_instructions("", None) is None
    assert combine_instructions("  ", "  ") is None
    combined = combine_instructions("Garder les sigles", "Étude médicale")
    assert combined is not None
    assert combined.index("Garder les sigles") < combined.index("Étude médicale")
    assert "Règles permanentes" in combined


def test_permanent_instructions_reach_every_analysis(auth_client, users):
    captured: list[str | None] = []

    class RecordingProvider(MockLLMProvider):
        async def analyze_batch(self, question_shortcut, question_label, items, custom_prompt=None):
            captured.append(custom_prompt)
            return await super().analyze_batch(question_shortcut, question_label, items)

    auth_client.app.dependency_overrides[get_llm_provider] = lambda: RecordingProvider()

    assert auth_client.put("/api/settings/ai-instructions", json={"text": "x"}).status_code == 401

    # Every logged-in reviewer can edit the permanent instructions; the author is recorded
    login(auth_client, "alice")
    assert auth_client.get("/api/settings/ai-instructions").json()["text"] == ""
    saved = auth_client.put(
        "/api/settings/ai-instructions", json={"text": "  Ne jamais corriger les sigles  "}
    )
    assert saved.status_code == 200
    assert saved.json()["text"] == "Ne jamais corriger les sigles"
    assert saved.json()["updated_by"] == "alice"

    login(auth_client, "alice")
    create_batch(auth_client)
    assert captured, "the AI provider was never called"
    assert all(p and "Ne jamais corriger les sigles" in p for p in captured)
