"""Queries for the profile-code handoff board."""
from uuid import uuid4

from psycopg.types.json import Jsonb


def create_version(conn, run_id, checksum, status, predecessor, actor_id):
    row = conn.execute(
        """INSERT INTO profile_code_versions
        (run_id,dataset_sha256,status,predecessor_version_no,published_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING *""",
        (run_id, checksum, status, predecessor, actor_id),
    ).fetchone()
    return row


def get_version(conn, version_no, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM profile_code_versions WHERE version_no=%s{suffix}", (version_no,),
    ).fetchone()


def get_version_by_run(conn, run_id):
    return conn.execute(
        "SELECT * FROM profile_code_versions WHERE run_id=%s", (run_id,),
    ).fetchone()


def active_version(conn, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM profile_code_versions WHERE status='active' ORDER BY version_no DESC LIMIT 1{suffix}"
    ).fetchone()


def list_versions(conn, limit, offset):
    return conn.execute(
        """SELECT * FROM profile_code_versions
        ORDER BY version_no DESC LIMIT %s OFFSET %s""", (limit, offset),
    ).fetchall()


def groups_of(conn, version_no):
    return conn.execute(
        "SELECT * FROM profile_version_groups WHERE version_no=%s ORDER BY profile_label",
        (version_no,),
    ).fetchall()


def group_by_microzone(conn, version_no):
    rows = conn.execute(
        "SELECT profile_label, profile_code, microzones FROM profile_version_groups WHERE version_no=%s",
        (version_no,),
    ).fetchall()
    mapping = {}
    for row in rows:
        for microzone in row["microzones"]:
            mapping[microzone] = row
    return mapping


def all_codes(conn):
    return {row["profile_code"] for row in conn.execute("SELECT profile_code FROM profile_codes")}


def upsert_code(conn, code, first_version_no, current_version_no, label, reserved=False):
    conn.execute(
        """INSERT INTO profile_codes(profile_code,first_version_no,current_version_no,profile_label,reserved)
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT(profile_code) DO UPDATE SET
            current_version_no=EXCLUDED.current_version_no,
            profile_label=EXCLUDED.profile_label,
            reserved=profile_codes.reserved""",
        (code, first_version_no, current_version_no, label, reserved),
    )


def insert_group(conn, version_no, label, code, match_kind, predecessor_codes, microzones):
    conn.execute(
        """INSERT INTO profile_version_groups
        (version_no,profile_label,profile_code,match_kind,predecessor_codes,microzones)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        (version_no, label, code, match_kind, Jsonb(predecessor_codes), Jsonb(microzones)),
    )


def settle_codes_on_withdraw(conn, withdrawn_no, restored_no):
    # Codes still used by the restored version's groups point at the active
    # round again. Everything else left on the withdrawn version was minted
    # only for it: keep it parked there and reserved for the original group.
    conn.execute(
        """UPDATE profile_codes c SET current_version_no=%s
        WHERE c.current_version_no=%s
          AND c.profile_code IN (
              SELECT profile_code FROM profile_version_groups WHERE version_no=%s
          )""",
        (restored_no, withdrawn_no, restored_no),
    )
    conn.execute(
        """UPDATE profile_codes SET reserved=true
        WHERE current_version_no=%s
          AND profile_code NOT IN (
              SELECT profile_code FROM profile_version_groups WHERE version_no=%s
          )""",
        (withdrawn_no, restored_no),
    )


def mark_superseded(conn, version_no):
    conn.execute(
        "UPDATE profile_code_versions SET status='superseded' WHERE version_no=%s", (version_no,),
    )


def mark_withdrawn(conn, version_no):
    conn.execute(
        "UPDATE profile_code_versions SET status='withdrawn', withdrawn_at=now() WHERE version_no=%s",
        (version_no,),
    )


def mark_active(conn, version_no):
    conn.execute(
        "UPDATE profile_code_versions SET status='active' WHERE version_no=%s", (version_no,),
    )


def open_inspection(conn, version_no, row, basis, actor_id):
    return conn.execute(
        """INSERT INTO profile_inspections
        (id,version_no,microzone_id,board,position,profile_label,profile_code,basis,opened_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(version_no,microzone_id) DO NOTHING RETURNING *""",
        (
            uuid4(), version_no, row["microzone_id"], row["board"], row["position"],
            row["profile_label"], row["profile_code"], Jsonb(basis), actor_id,
        ),
    ).fetchone()


def get_inspection(conn, version_no, microzone_id):
    return conn.execute(
        "SELECT * FROM profile_inspections WHERE version_no=%s AND microzone_id=%s",
        (version_no, microzone_id),
    ).fetchone()


def latest_inspection(conn, microzone_id):
    return conn.execute(
        """SELECT * FROM profile_inspections WHERE microzone_id=%s
        ORDER BY version_no DESC, opened_at DESC LIMIT 1""", (microzone_id,),
    ).fetchone()


def list_inspections(conn, version_no, state=None):
    if state is None:
        return conn.execute(
            "SELECT * FROM profile_inspections WHERE version_no=%s ORDER BY microzone_id",
            (version_no,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM profile_inspections WHERE version_no=%s AND state=%s ORDER BY microzone_id",
        (version_no, state),
    ).fetchall()


def mark_inspections_returned(conn, version_no):
    conn.execute(
        """UPDATE profile_inspections SET state='returned', returned_at=now()
        WHERE version_no=%s AND state='open'""", (version_no,),
    )
