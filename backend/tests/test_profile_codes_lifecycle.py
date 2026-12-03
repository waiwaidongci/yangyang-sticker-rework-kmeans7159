"""Full lifecycle over HTTP using the real service layer and fake storage."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.security import current_user
from src.services import profile_codes as service
from tests.test_profile_codes_service import State


REVIEWER = {"id": uuid4(), "username": "reviewer", "role": "reviewer", "active": True}
ANALYST = {"id": uuid4(), "username": "analyst", "role": "analyst", "active": True}


def run_payload(run_id, groups):
    records = []
    for profile, microzones in groups.items():
        for microzone in microzones:
            board, position = microzone.split("-")
            records.append({
                "id": microzone, "board": board, "position": int(position),
                "residue_profile": profile, "residue_area_pct": 4.0,
                "cloth_drag_n": 0.6, "centroid_distance": 0.21,
                "boundary_ratio": 0.4, "review": False,
            })
    return {
        "id": run_id, "state": "succeeded",
        "report": {"dataset_sha256": "c" * 64, "artifact": {"records": records}},
    }


@pytest.fixture
def wired(monkeypatch):
    from tests.test_profile_codes_service import FakeConn as StorageConn

    state = State()

    def connection():
        return StorageConn(state)

    monkeypatch.setattr(service.pool, "connection", connection)
    monkeypatch.setattr(service.runs, "retrieve", lambda conn, run_id: state.runs.get(run_id))
    monkeypatch.setattr(
        service.reviews, "retrieve",
        lambda conn, run_id: {"verdict": "approve"} if run_id in state.runs else None,
    )
    holder = {"user": REVIEWER}
    app.dependency_overrides[current_user] = lambda: holder["user"]
    client = TestClient(app)
    return client, holder, state


def test_full_handoff_lifecycle(wired):
    client, holder, state = wired
    run_1, run_2 = uuid4(), uuid4()
    state.runs[run_1] = run_payload(run_1, {"R1": ["B-1", "B-2"], "R2": ["B-3", "B-4"]})

    # Publish the first version: every group is fresh.
    v1 = client.post("/api/profile-code-board/versions", json={"run_id": str(run_1)})
    assert v1.status_code == 201
    v1_body = v1.json()
    code_r2_v1 = next(g["profile_code"] for g in v1_body["groups"] if g["profile_label"] == "R2")
    assert all(g["match_kind"] == "fresh" for g in v1_body["groups"])

    # Retrying the same run never creates a second version or new codes.
    retry = client.post("/api/profile-code-board/versions", json={"run_id": str(run_1)})
    assert retry.json()["version_no"] == v1_body["version_no"]
    assert len({c["profile_code"] for c in state.codes}) == 2

    # Second version: R1 splits into R1/R3, R2 stays one-to-one and keeps its code.
    state.runs[run_2] = run_payload(run_2, {"R1": ["B-1"], "R3": ["B-2"], "R2": ["B-3", "B-4"]})
    v2 = client.post("/api/profile-code-board/versions", json={"run_id": str(run_2)}).json()
    assert v2["predecessor_version_no"] == v1_body["version_no"]
    by_label = {g["profile_label"]: g for g in v2["groups"]}
    assert by_label["R2"]["match_kind"] == "unchanged"
    assert by_label["R2"]["profile_code"] == code_r2_v1
    assert by_label["R1"]["match_kind"] == "split"
    assert by_label["R3"]["match_kind"] == "split"
    assert client.get(f"/api/profile-code-board/versions/{v1_body['version_no']}").json()["status"] == "superseded"

    # Analyst opens an inspection once per round, even on repeated requests.
    holder["user"] = ANALYST
    opened = client.post("/api/profile-code-board/inspections", json={"microzone_id": "B-1"})
    assert opened.status_code == 201
    opened_code = opened.json()["profile_code"]
    again = client.post("/api/profile-code-board/inspections", json={"microzone_id": "B-1"})
    assert again.status_code == 201
    assert again.json()["id"] == opened.json()["id"]

    # Readback carries the grouping basis at opening time.
    basis = client.get("/api/profile-code-board/inspections/B-1/readback").json()
    assert basis["basis"]["run_id"] == str(run_2)
    assert basis["basis"]["profile_code"] == opened_code

    # Paper slips contain only the two permitted fields.
    slips = client.get("/api/profile-code-board/paper-slips").json()
    assert slips["version_no"] == v2["version_no"]
    assert all(set(slip) == {"microzone", "profile_code"} for slip in slips["slips"])

    # Reviewer withdraws the version: v1 restored, opened inspection returned with its code.
    holder["user"] = REVIEWER
    withdrawn = client.post("/api/profile-code-board/withdrawal").json()
    assert withdrawn["status"] == "withdrawn"
    assert client.get(f"/api/profile-code-board/versions/{v1_body['version_no']}").json()["status"] == "active"
    returned = client.get("/api/profile-code-board/inspections/B-1/readback").json()
    assert returned["state"] == "returned"
    assert returned["profile_code"] == opened_code

    # The withdrawn-only codes are reserved and never minted again.
    reserved = {c["profile_code"] for c in state.codes if c["reserved"]}
    assert opened_code in reserved
    run_3 = uuid4()
    state.runs[run_3] = run_payload(run_3, {
        "R1": ["B-1", "B-2"], "R2": ["B-3", "B-4"], "R4": ["B-5"],
    })
    v3 = client.post("/api/profile-code-board/versions", json={"run_id": str(run_3)}).json()
    live = {g["profile_code"] for g in v3["groups"]}
    assert not (live & reserved)
    # v1's R2 lineage continues one-to-one and reuses its original code.
    assert code_r2_v1 in live
