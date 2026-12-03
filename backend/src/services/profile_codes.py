"""Profile-code board workflow: publish, withdraw, open inspections, readback."""
from src.database import pool
from src.domain import codes
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, profile_codes as model, reviews, runs

# Same lock key family as the schema migrator, distinct number.
BOARD_LOCK = 71929


def _approved_artifact(conn, run_id):
    run = runs.retrieve(conn, run_id)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    if run["state"] != RunState.SUCCEEDED:
        raise Problem(409, "run_not_complete", "Publishing requires a successful run.")
    review = reviews.retrieve(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved", "Publishing requires reviewer approval.")
    return run, review


def _current_groups(conn, active):
    groups = {}
    for group in model.groups_of(conn, active["version_no"]):
        groups[group["profile_label"]] = [
            {"id": microzone, "profile_code": group["profile_code"]}
            for microzone in group["microzones"]
        ]
    return groups


def publish(run_id, actor_id):
    with pool.connection() as conn:
        # Serializes against concurrent publishes and inspection openings so
        # confirmation order decides which grouping a round is opened under.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BOARD_LOCK,))
        existing = model.get_version_by_run(conn, run_id)
        if existing is not None:
            # Retrying the same approved run never mints codes twice.
            return _version_detail(conn, existing)
        run, review = _approved_artifact(conn, run_id)
        active = model.active_version(conn, lock=True)
        candidate = codes.extract_groups(run["report"]["artifact"]["records"])
        if not candidate:
            raise Problem(422, "empty_grouping", "The approved run produced no profile groups.")
        if active is None:
            decisions = [
                {"profile": label, "microzones": [row["id"] for row in rows],
                 "match_kind": codes.FRESH, "reuse_code": None, "predecessor_codes": []}
                for label, rows in candidate.items()
            ]
            predecessor = None
        else:
            decisions = codes.compare_versions(_current_groups(conn, active), candidate)
            predecessor = active["version_no"]
        assigned = codes.mint_codes(decisions, model.all_codes(conn))
        version = model.create_version(
            conn, run_id, run["report"]["dataset_sha256"], codes.VERSION_ACTIVE, predecessor, actor_id,
        )
        version_no = version["version_no"]
        for entry in assigned:
            model.upsert_code(
                conn, entry["profile_code"], version_no, version_no, entry["profile"],
            )
            model.insert_group(
                conn, version_no, entry["profile"], entry["profile_code"], entry["match_kind"],
                entry["predecessor_codes"], entry["microzones"],
            )
        if active is not None:
            model.mark_superseded(conn, active["version_no"])
        audit.record(conn, actor_id, "profile_version.published", version_no, {
            "run_id": str(run_id), "predecessor_version_no": predecessor,
            "groups": [
                {"profile_code": item["profile_code"], "match_kind": item["match_kind"]}
                for item in assigned
            ],
        })
        return _version_detail(conn, version)


def withdraw(actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BOARD_LOCK,))
        active = model.active_version(conn, lock=True)
        if active is None:
            raise Problem(409, "no_active_version", "There is no active profile-code version.")
        if active["predecessor_version_no"] is None:
            raise Problem(409, "version_without_predecessor", "The first version cannot be withdrawn.")
        previous = model.get_version(conn, active["predecessor_version_no"], lock=True)
        if previous is None or previous["status"] != codes.VERSION_SUPERSEDED:
            raise Problem(409, "predecessor_unavailable", "The previous version cannot be restored.")
        model.mark_withdrawn(conn, active["version_no"])
        model.mark_active(conn, previous["version_no"])
        # Continued lineages point back at the restored round; codes minted
        # only for the withdrawn version stay reserved for that group and are
        # never minted for another group.
        model.settle_codes_on_withdraw(conn, active["version_no"], previous["version_no"])
        # Already-opened inspections keep their original codes and go back for
        # acceptance; not-yet-opened microzones simply follow the restored version.
        model.mark_inspections_returned(conn, active["version_no"])
        audit.record(conn, actor_id, "profile_version.withdrawn", active["version_no"], {
            "restored_version_no": previous["version_no"],
        })
        return _version_detail(conn, model.get_version(conn, active["version_no"]))


def _record_index(run):
    return {row["id"]: row for row in run["report"]["artifact"]["records"]}


def open_inspection(microzone_id, actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BOARD_LOCK,))
        active = model.active_version(conn, lock=True)
        if active is None:
            raise Problem(409, "no_active_version", "There is no active profile-code version.")
        location = model.group_by_microzone(conn, active["version_no"]).get(microzone_id)
        if location is None:
            raise Problem(404, "microzone_not_in_round",
                          "This microzone is not part of the active grouping.")
        run = runs.retrieve(conn, active["run_id"])
        measurement = _record_index(run).get(microzone_id)
        if measurement is None:
            raise Problem(409, "grouping_lineage_broken", "Grouping references a missing observation.")
        basis = {
            "version_no": active["version_no"],
            "run_id": str(active["run_id"]),
            "dataset_sha256": active["dataset_sha256"],
            "profile_label": location["profile_label"],
            "profile_code": location["profile_code"],
            "residue_profile": measurement["residue_profile"],
            "centroid_distance": measurement.get("centroid_distance"),
            "boundary_ratio": measurement.get("boundary_ratio"),
            "review_flag": measurement.get("review"),
        }
        row = {
            "microzone_id": microzone_id, "board": measurement["board"],
            "position": measurement["position"], "profile_label": location["profile_label"],
            "profile_code": location["profile_code"],
        }
        inspection = model.open_inspection(conn, active["version_no"], row, basis, actor_id)
        if inspection is not None:
            audit.record(conn, actor_id, "profile_inspection.opened", inspection["id"], basis)
        return model.get_inspection(conn, active["version_no"], microzone_id)


def readback(microzone_id):
    with pool.connection() as conn:
        inspection = model.latest_inspection(conn, microzone_id)
        if inspection is None:
            raise Problem(404, "inspection_missing", "No inspection was opened for this microzone.")
        return inspection


def list_versions(limit, offset):
    with pool.connection() as conn:
        return model.list_versions(conn, limit, offset)


def version_detail(version_no):
    with pool.connection() as conn:
        version = model.get_version(conn, version_no)
        if version is None:
            raise Problem(404, "version_missing", "Profile-code version was not found.")
        return _version_detail(conn, version)


def _version_detail(conn, version):
    groups = model.groups_of(conn, version["version_no"])
    inspections = model.list_inspections(conn, version["version_no"])
    return {
        **version,
        "groups": [
            {
                "profile_label": group["profile_label"], "profile_code": group["profile_code"],
                "match_kind": group["match_kind"], "predecessor_codes": group["predecessor_codes"],
                "microzones": group["microzones"],
            }
            for group in groups
        ],
        "inspection_count": len(inspections),
        "open_count": sum(1 for item in inspections if item["state"] == codes.INSPECTION_OPEN),
        "returned_count": sum(1 for item in inspections if item["state"] == codes.INSPECTION_RETURNED),
    }


def slips(version_no=None):
    """Paper slips carry only the microzone id and its profile code."""
    with pool.connection() as conn:
        if version_no is None:
            active = model.active_version(conn)
            if active is None:
                raise Problem(409, "no_active_version", "There is no active profile-code version.")
            version_no = active["version_no"]
        else:
            version = model.get_version(conn, version_no)
            if version is None:
                raise Problem(404, "version_missing", "Profile-code version was not found.")
        inspections = model.list_inspections(conn, version_no, state=codes.INSPECTION_OPEN)
        return {
            "version_no": version_no,
            "slips": codes.paper_slips(inspections),
        }
