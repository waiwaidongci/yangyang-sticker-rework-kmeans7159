"""HTTP wiring: role guards, status codes and response-model serialization."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.enums import Role
from src.security import current_user
from src.services import profile_codes as service


REVIEWER = {"id": uuid4(), "username": "reviewer", "role": Role.REVIEWER, "active": True}
ANALYST = {"id": uuid4(), "username": "analyst", "role": Role.ANALYST, "active": True}
READER = {"id": uuid4(), "username": "reader", "role": Role.READER, "active": True}


@pytest.fixture
def client(monkeypatch):
    # require(role) closes over current_user, so overriding current_user is
    # enough to exercise both authentication and the role check.
    holder = {"user": READER}
    app.dependency_overrides[current_user] = lambda: holder["user"]
    # Plain client (no lifespan): storage is never opened for these mocked tests.
    yield TestClient(app), holder
    app.dependency_overrides.clear()


def _as(holder, user):
    holder["user"] = user


def version_payload(status="active", predecessor=None):
    return {
        "version_no": 1, "run_id": str(uuid4()), "dataset_sha256": "f" * 64,
        "status": status, "predecessor_version_no": predecessor,
        "published_by": str(REVIEWER["id"]), "published_at": "2026-12-03T01:00:00Z",
        "withdrawn_at": None,
        "groups": [{
            "profile_label": "R1", "profile_code": "PC000001", "match_kind": "fresh",
            "predecessor_codes": [], "microzones": ["B-1", "B-2"],
        }],
        "inspection_count": 0, "open_count": 0, "returned_count": 0,
    }


def test_publish_requires_reviewer(client, monkeypatch):
    test_client, holder = client
    _as(holder, REVIEWER)
    called = []
    monkeypatch.setattr(service, "publish",
                        lambda run_id, actor_id: called.append((run_id, actor_id)) or version_payload())
    run_id = uuid4()
    response = test_client.post("/api/profile-code-board/versions", json={"run_id": str(run_id)})
    assert response.status_code == 201
    body = response.json()
    assert body["groups"][0]["profile_code"] == "PC000001"
    assert called[0] == (run_id, REVIEWER["id"])


def test_publish_rejects_unknown_fields(client):
    test_client, holder = client
    _as(holder, REVIEWER)
    response = test_client.post(
        "/api/profile-code-board/versions",
        json={"run_id": str(uuid4()), "board": "QX-01"},
    )
    assert response.status_code == 422


def test_reader_cannot_publish_or_withdraw(client):
    test_client, holder = client
    _as(holder, READER)
    publish = test_client.post(
        "/api/profile-code-board/versions", json={"run_id": str(uuid4())},
    )
    withdraw = test_client.post("/api/profile-code-board/withdrawal")
    assert publish.status_code == 403
    assert withdraw.status_code == 403


def test_withdraw_route(client, monkeypatch):
    test_client, holder = client
    _as(holder, REVIEWER)
    payload = version_payload(status="withdrawn")
    monkeypatch.setattr(service, "withdraw", lambda actor_id: payload)
    response = test_client.post("/api/profile-code-board/withdrawal")
    assert response.status_code == 200
    assert response.json()["status"] == "withdrawn"


def test_open_inspection_route_and_id_pattern(client, monkeypatch):
    test_client, holder = client
    _as(holder, ANALYST)
    payload = {
        "id": str(uuid4()), "version_no": 1, "microzone_id": "B-1", "board": "B",
        "position": 1, "profile_label": "R1", "profile_code": "PC000001",
        "basis": {"version_no": 1, "run_id": str(uuid4()), "dataset_sha256": "f" * 64},
        "state": "open", "opened_by": str(ANALYST["id"]),
        "opened_at": "2026-12-03T01:00:00Z", "returned_at": None,
    }
    captured = []
    monkeypatch.setattr(
        service, "open_inspection",
        lambda microzone_id, actor_id: captured.append((microzone_id, actor_id)) or payload,
    )
    bad = test_client.post("/api/profile-code-board/inspections", json={"microzone_id": "B 1!"})
    assert bad.status_code == 422
    response = test_client.post("/api/profile-code-board/inspections", json={"microzone_id": "B-1"})
    assert response.status_code == 201
    assert response.json()["basis"]["dataset_sha256"] == "f" * 64
    assert captured[0] == ("B-1", ANALYST["id"])


def test_readback_route(client, monkeypatch):
    test_client, holder = client
    _as(holder, READER)
    monkeypatch.setattr(service, "readback", lambda microzone_id: {
        "id": str(uuid4()), "version_no": 2, "microzone_id": microzone_id, "board": "B",
        "position": 1, "profile_label": "R2", "profile_code": "PC000003",
        "basis": {"version_no": 2, "profile_code": "PC000003"},
        "state": "returned", "opened_by": str(ANALYST["id"]),
        "opened_at": "2026-12-03T01:00:00Z",
        "returned_at": "2026-12-03T02:00:00Z",
    })
    response = test_client.get("/api/profile-code-board/inspections/B-1/readback")
    assert response.status_code == 200
    body = response.json()
    assert body["microzone_id"] == "B-1"
    assert body["basis"]["version_no"] == 2


def test_paper_slips_only_have_two_fields(client, monkeypatch):
    test_client, holder = client
    _as(holder, READER)
    monkeypatch.setattr(service, "slips", lambda version_no=None: {
        "version_no": 1,
        "slips": [
            {"microzone": "B-1", "profile_code": "PC000001"},
            {"microzone": "B-2", "profile_code": "PC000002"},
        ],
    })
    response = test_client.get("/api/profile-code-board/paper-slips")
    assert response.status_code == 200
    for slip in response.json()["slips"]:
        assert set(slip) == {"microzone", "profile_code"}


def test_version_listing_and_detail(client, monkeypatch):
    test_client, holder = client
    _as(holder, READER)
    monkeypatch.setattr(service, "list_versions", lambda limit, offset: [version_payload()])
    monkeypatch.setattr(service, "version_detail", lambda version_no: version_payload())
    assert test_client.get("/api/profile-code-board/versions").status_code == 200
    detail = test_client.get("/api/profile-code-board/versions/1")
    assert detail.status_code == 200
    assert detail.json()["version_no"] == 1
