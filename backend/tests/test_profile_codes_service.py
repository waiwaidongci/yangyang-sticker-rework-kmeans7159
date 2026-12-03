"""Service rules exercised against an in-memory connection, no PostgreSQL."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from src.domain import codes
from src.errors import Problem
from src.models import profile_codes as model
from src.services import profile_codes as service


REVIEWER = uuid4()
ANALYST = uuid4()
RUN_1 = uuid4()
RUN_2 = uuid4()
RUN_3 = uuid4()


def make_run(run_id, records):
    return {
        "id": run_id, "state": "succeeded",
        "report": {
            "dataset_sha256": "a" * 64,
            "artifact": {"records": records},
        },
    }


def records(mapping):
    output = []
    for microzone, profile in sorted(mapping.items()):
        board, position = microzone.split("-")
        output.append({
            "id": microzone, "board": board, "position": int(position),
            "residue_profile": profile, "residue_area_pct": 1.0,
            "cloth_drag_n": 0.5, "centroid_distance": 0.12,
            "boundary_ratio": 0.3, "review": False,
        })
    return output


class FakeConn:
    """Minimal table-backed stand-in for the psycopg connection used by models."""

    def __init__(self, state):
        self.state = state
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        state = self.state
        compact = " ".join(sql.split())

        if compact.startswith("SELECT pg_advisory_xact_lock"):
            return _Result([{"lock": True}])
        if compact.startswith("INSERT INTO profile_code_versions"):
            version_no = state.next_version + 1
            state.next_version = version_no
            row = {
                "version_no": version_no, "run_id": params[0],
                "dataset_sha256": params[1], "status": params[2],
                "predecessor_version_no": params[3], "published_by": params[4],
                "published_at": datetime.now(timezone.utc), "withdrawn_at": None,
            }
            state.versions.append(row)
            return _Result([row])
        if compact.startswith("SELECT * FROM profile_code_versions WHERE run_id="):
            return _Result([v for v in state.versions if v["run_id"] == params[0]])
        if "WHERE status='active' ORDER BY version_no DESC LIMIT 1" in compact:
            active = [v for v in state.versions if v["status"] == "active"]
            return _Result(active[-1:])
        if compact.startswith("SELECT * FROM profile_code_versions WHERE version_no="):
            return _Result([v for v in state.versions if v["version_no"] == params[0]])
        if compact.startswith("SELECT * FROM profile_code_versions"):
            rows = sorted(state.versions, key=lambda v: -v["version_no"])
            return _Result(rows[params[0]:params[0] + params[1]])
        if compact.startswith("INSERT INTO profile_codes"):
            code, first_no, current_no, label, _reserved = params
            existing = next((c for c in state.codes if c["profile_code"] == code), None)
            if existing is None:
                state.codes.append({
                    "profile_code": code, "first_version_no": first_no,
                    "current_version_no": current_no, "profile_label": label,
                    "reserved": False,
                })
            else:
                existing["current_version_no"] = current_no
            return _Result([])
        if compact.startswith("SELECT profile_code FROM profile_codes"):
            return _Result([{"profile_code": c["profile_code"]} for c in state.codes])
        if compact.startswith("UPDATE profile_codes c SET current_version_no="):
            restored_groups = {g["profile_code"] for g in state.groups if g["version_no"] == params[2]}
            for code in state.codes:
                if code["current_version_no"] == params[1] and code["profile_code"] in restored_groups:
                    code["current_version_no"] = params[0]
            return _Result([])
        if compact.startswith("UPDATE profile_codes SET reserved=true"):
            restored_groups = {g["profile_code"] for g in state.groups if g["version_no"] == params[1]}
            for code in state.codes:
                if code["current_version_no"] == params[0] and code["profile_code"] not in restored_groups:
                    code["reserved"] = True
            return _Result([])
        if compact.startswith("INSERT INTO profile_version_groups"):
            state.groups.append({
                "version_no": params[0], "profile_label": params[1],
                "profile_code": params[2], "match_kind": params[3],
                "predecessor_codes": params[4].obj, "microzones": params[5].obj,
            })
            return _Result([])
        if compact.startswith("SELECT profile_label, profile_code, microzones FROM profile_version_groups"):
            return _Result([g for g in state.groups if g["version_no"] == params[0]])
        if compact.startswith("SELECT * FROM profile_version_groups WHERE version_no="):
            rows = [g for g in state.groups if g["version_no"] == params[0]]
            return _Result(sorted(rows, key=lambda g: g["profile_label"]))
        if compact.startswith("UPDATE profile_code_versions SET status='superseded'"):
            next(v for v in state.versions if v["version_no"] == params[0])["status"] = "superseded"
            return _Result([])
        if compact.startswith("UPDATE profile_code_versions SET status='withdrawn'"):
            version = next(v for v in state.versions if v["version_no"] == params[0])
            version["status"] = "withdrawn"
            version["withdrawn_at"] = datetime.now(timezone.utc)
            return _Result([])
        if compact.startswith("UPDATE profile_code_versions SET status='active'"):
            next(v for v in state.versions if v["version_no"] == params[0])["status"] = "active"
            return _Result([])
        if compact.startswith("INSERT INTO profile_inspections"):
            version_no, microzone = params[1], params[2]
            if any(i["version_no"] == version_no and i["microzone_id"] == microzone
                   for i in state.inspections):
                return _Result([])  # ON CONFLICT DO NOTHING
            row = {
                "id": params[0], "version_no": version_no, "microzone_id": microzone,
                "board": params[3], "position": params[4], "profile_label": params[5],
                "profile_code": params[6], "basis": params[7].obj, "state": "open",
                "opened_by": params[8], "opened_at": datetime.now(timezone.utc),
                "returned_at": None,
            }
            state.inspections.append(row)
            return _Result([row])
        if compact.startswith("SELECT * FROM profile_inspections WHERE version_no=%s AND microzone_id=%s"):
            return _Result([
                i for i in state.inspections
                if i["version_no"] == params[0] and i["microzone_id"] == params[1]
            ])
        if compact.startswith("SELECT * FROM profile_inspections WHERE microzone_id=%s"):
            rows = [i for i in state.inspections if i["microzone_id"] == params[0]]
            rows.sort(key=lambda i: (-i["version_no"],), reverse=False)
            return _Result(rows[-1:])
        if compact.startswith("SELECT * FROM profile_inspections WHERE version_no=%s AND state=%s"):
            return _Result([
                i for i in state.inspections
                if i["version_no"] == params[0] and i["state"] == params[1]
            ])
        if compact.startswith("SELECT * FROM profile_inspections WHERE version_no=%s"):
            return _Result([i for i in state.inspections if i["version_no"] == params[0]])
        if compact.startswith("UPDATE profile_inspections SET state='returned'"):
            for inspection in state.inspections:
                if inspection["version_no"] == params[0] and inspection["state"] == "open":
                    inspection["state"] = "returned"
                    inspection["returned_at"] = datetime.now(timezone.utc)
            return _Result([])
        if compact.startswith("INSERT INTO audit_events"):
            state.audit.append({"action": params[1], "resource": params[2]})
            return _Result([])
        raise AssertionError(f"Unhandled SQL: {compact}")


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class State:
    def __init__(self):
        self.versions = []
        self.codes = []
        self.groups = []
        self.inspections = []
        self.audit = []
        self.next_version = 0
        self.runs = {}


@pytest.fixture
def patched(monkeypatch):
    state = State()

    class FakePool:
        def connection(self):
            return FakeConn(state)

        def __enter__(self):
            return FakeConn(state)

        def __exit__(self, *args):
            return False

    # Every service opens its own connection; all share one in-memory state.
    monkeypatch.setattr(service.pool, "connection", FakePool().connection)
    monkeypatch.setattr(service.runs, "retrieve", lambda conn, run_id: state.runs.get(run_id))
    monkeypatch.setattr(
        service.reviews, "retrieve",
        lambda conn, run_id: {"verdict": "approve"} if run_id in state.runs else None,
    )
    return state


def test_publish_then_split_publishes_new_codes_and_supersedes(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({
        "B-1": "R1", "B-2": "R1", "B-3": "R2", "B-4": "R2",
    }))
    v1 = service.publish(RUN_1, REVIEWER)
    assert v1["status"] == "active"
    first_codes = {g["profile_label"]: g["profile_code"] for g in v1["groups"]}
    assert set(first_codes) == {"R1", "R2"}
    assert all(g["match_kind"] == codes.FRESH for g in v1["groups"])

    # R1 splits into R1 and R3 on the common microzones.
    patched.runs[RUN_2] = make_run(RUN_2, records({
        "B-1": "R1", "B-2": "R3", "B-3": "R2", "B-4": "R2",
    }))
    v2 = service.publish(RUN_2, REVIEWER)
    assert v2["predecessor_version_no"] == v1["version_no"]
    kinds = {g["profile_label"]: g for g in v2["groups"]}
    assert kinds["R2"]["match_kind"] == codes.REUSE
    assert kinds["R2"]["profile_code"] == first_codes["R2"]
    assert kinds["R1"]["match_kind"] == codes.SPLIT
    assert kinds["R3"]["match_kind"] == codes.SPLIT
    split_codes = {kinds["R1"]["profile_code"], kinds["R3"]["profile_code"]}
    assert first_codes["R1"] not in split_codes
    assert len(split_codes) == 2

    old = service.version_detail(v1["version_no"])
    assert old["status"] == "superseded"


def test_retry_publish_same_run_is_idempotent(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1", "B-2": "R2"}))
    first = service.publish(RUN_1, REVIEWER)
    again = service.publish(RUN_1, REVIEWER)
    assert again["version_no"] == first["version_no"]
    assert len(patched.codes) == 2
    assert [a["action"] for a in patched.audit].count("profile_version.published") == 1


def test_publish_rejects_unapproved_run(patched):
    run = make_run(RUN_1, records({"B-1": "R1"}))
    run["state"] = "queued"
    patched.runs[RUN_1] = run
    with pytest.raises(Problem) as exc:
        service.publish(RUN_1, REVIEWER)
    assert exc.value.code == "run_not_complete"


def test_withdraw_restores_previous_and_returns_open_inspections(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1", "B-2": "R1"}))
    v1 = service.publish(RUN_1, REVIEWER)
    old_code = next(g["profile_code"] for g in v1["groups"])

    patched.runs[RUN_2] = make_run(RUN_2, records({"B-1": "R1", "B-2": "R2"}))
    v2 = service.publish(RUN_2, REVIEWER)
    inspection = service.open_inspection("B-1", ANALYST)
    assert inspection["version_no"] == v2["version_no"]

    withdrawn = service.withdraw(REVIEWER)
    assert withdrawn["status"] == "withdrawn"
    restored = service.version_detail(v1["version_no"])
    assert restored["status"] == "active"

    # Already-opened inspection keeps its original code and is returned.
    returned = service.readback("B-1")
    assert returned["state"] == codes.INSPECTION_RETURNED
    assert returned["profile_code"] == inspection["profile_code"]
    assert returned["basis"]["version_no"] == v2["version_no"]

    # Withdrawn-only codes stay reserved and are never minted again; the
    # continued code moves back to the restored round without being reserved.
    withdrawn_only = next(
        code for code in patched.codes
        if code["profile_code"] == inspection["profile_code"]
    )
    assert withdrawn_only["reserved"] is True
    continued = next(code for code in patched.codes if code["profile_code"] == old_code)
    assert continued["reserved"] is False
    assert continued["current_version_no"] == v1["version_no"]

    # A follow-up version that continues v1's R1 one-to-one reuses PC000001;
    # the reserved withdrawn codes can never come back.
    patched.runs[RUN_3] = make_run(RUN_3, records({"B-1": "R1", "B-2": "R1", "B-3": "R2"}))
    v3 = service.publish(RUN_3, REVIEWER)
    live_codes = {g["profile_code"] for g in v3["groups"]}
    assert old_code in live_codes
    assert withdrawn_only["profile_code"] not in live_codes


def test_same_microzone_opens_once_per_round(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1", "B-2": "R2"}))
    service.publish(RUN_1, REVIEWER)
    first = service.open_inspection("B-1", ANALYST)
    second = service.open_inspection("B-1", ANALYST)
    assert first["id"] == second["id"]
    assert len([i for i in patched.inspections if i["microzone_id"] == "B-1"]) == 1
    assert [a["action"] for a in patched.audit].count("profile_inspection.opened") == 1


def test_readback_carries_grouping_basis(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1", "B-2": "R2"}))
    version = service.publish(RUN_1, REVIEWER)
    service.open_inspection("B-1", ANALYST)
    basis = service.readback("B-1")["basis"]
    assert basis["version_no"] == version["version_no"]
    assert basis["run_id"] == str(RUN_1)
    assert basis["dataset_sha256"] == "a" * 64
    assert basis["profile_label"] == "R1"
    assert basis["centroid_distance"] == 0.12


def test_paper_slips_contain_only_microzone_and_code(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1", "B-2": "R2"}))
    version = service.publish(RUN_1, REVIEWER)
    service.open_inspection("B-1", ANALYST)
    service.open_inspection("B-2", ANALYST)
    sheet = service.slips()
    assert sheet["version_no"] == version["version_no"]
    assert sheet["slips"] == [
        {"microzone": "B-1", "profile_code": sheet["slips"][0]["profile_code"]},
        {"microzone": "B-2", "profile_code": sheet["slips"][1]["profile_code"]},
    ]
    assert all(set(slip) == {"microzone", "profile_code"} for slip in sheet["slips"])


def test_open_unknown_microzone_rejected(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1"}))
    service.publish(RUN_1, REVIEWER)
    with pytest.raises(Problem) as exc:
        service.open_inspection("B-9", ANALYST)
    assert exc.value.code == "microzone_not_in_round"


def test_first_version_cannot_be_withdrawn(patched):
    patched.runs[RUN_1] = make_run(RUN_1, records({"B-1": "R1"}))
    service.publish(RUN_1, REVIEWER)
    with pytest.raises(Problem) as exc:
        service.withdraw(REVIEWER)
    assert exc.value.code == "version_without_predecessor"


def test_withdrawn_reservation_sql_guards_against_reuse():
    # Withdrawn-only codes are parked on the withdrawn version with reserved=true;
    # the one-open-per-round rule is enforced by a unique constraint.
    import inspect

    settle = inspect.getsource(model.settle_codes_on_withdraw)
    assert "SET reserved=true" in settle
    assert "profile_version_groups" in settle
    assert "ON CONFLICT(version_no,microzone_id) DO NOTHING" in inspect.getsource(model.open_inspection)
