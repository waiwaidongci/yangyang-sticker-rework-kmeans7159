"""Profile-code handoff between shifts (两班靠画像码交接导视牌).

An approved grouping run publishes a *version* of the profile-code board.
Two adjacent versions are compared on their *common microzones*:

* a new group keeps the old code only when the common microzones prove a
  one-to-one pairing (each side has exactly one partner);
* a split (one old group feeds several new groups), a merge (several old
  groups feed one new group), a reshuffle or an unseen group gets a fresh
  code;
* codes of a withdrawn version stay reserved for the group that held them
  and are never minted again.

The functions in this module are deliberately free of I/O so the rules can
be tested directly. Persistence lives in ``src/services/profile_codes.py``.
"""
from collections import defaultdict

from src.errors import Problem


CODE_PREFIX = "PC"
# Match kinds recorded on every group of every published version.
REUSE = "unchanged"      # 共同微区唯一一一对应，沿用旧码
SPLIT = "split"          # 拆组：旧组对应多个新组
MERGE = "merged"         # 并组：多个旧组汇入一个新组
FRESH = "fresh"          # 对不上 / 全新微区，另发新码
MATCH_KINDS = (REUSE, SPLIT, MERGE, FRESH)

VERSION_ACTIVE = "active"
VERSION_SUPERSEDED = "superseded"
VERSION_WITHDRAWN = "withdrawn"

INSPECTION_OPEN = "open"
INSPECTION_RETURNED = "returned"


def extract_groups(records):
    """Group an approved run's artifact records by ``residue_profile``."""
    groups = defaultdict(list)
    for row in records:
        groups[row["residue_profile"]].append(row)
    result = {}
    for profile, rows in groups.items():
        result[profile] = sorted(rows, key=lambda row: row["id"])
    return dict(sorted(result.items()))


def _common_partners(microzones, mapping):
    """Partner groups on the other side, keyed by how many microzones overlap."""
    partners = defaultdict(set)
    for microzone in microzones:
        partner = mapping.get(microzone)
        if partner is not None:
            partners[partner].add(microzone)
    return partners


def compare_versions(current_groups, candidate_groups):
    """Compare two adjacent groupings on their common microzones.

    Returns a list of ``{profile, microzones, match_kind, reuse_code,
    predecessor_codes}`` entries ordered by profile label. A code is reused
    only when both sides pair up with exactly one group and the overlap is
    non-empty.
    """
    old_owner = {
        microzone: profile
        for profile, rows in current_groups.items() for microzone in (row["id"] for row in rows)
    }
    new_owner = {
        microzone: profile
        for profile, rows in candidate_groups.items() for microzone in (row["id"] for row in rows)
    }
    decisions = []
    for profile, rows in candidate_groups.items():
        microzones = [row["id"] for row in rows]
        old_partners = _common_partners(microzones, old_owner)
        new_partners_of_old = {
            old_profile: _common_partners(
                [row["id"] for row in current_groups[old_profile]], new_owner
            )
            for old_profile in old_partners
        }
        predecessor_codes = sorted({
            current_groups[old_profile][0]["profile_code"]
            for old_profile in old_partners
            if "profile_code" in current_groups[old_profile][0]
        })
        if (
            len(old_partners) == 1
            and len(next(iter(new_partners_of_old.values()))) == 1
        ):
            old_profile = next(iter(old_partners))
            decisions.append({
                "profile": profile,
                "microzones": microzones,
                "match_kind": REUSE,
                "reuse_code": current_groups[old_profile][0]["profile_code"],
                "predecessor_codes": predecessor_codes,
            })
        elif not old_partners:
            decisions.append({
                "profile": profile,
                "microzones": microzones,
                "match_kind": FRESH,
                "reuse_code": None,
                "predecessor_codes": [],
            })
        elif len(old_partners) > 1:
            decisions.append({
                "profile": profile,
                "microzones": microzones,
                "match_kind": MERGE,
                "reuse_code": None,
                "predecessor_codes": predecessor_codes,
            })
        else:
            decisions.append({
                "profile": profile,
                "microzones": microzones,
                "match_kind": SPLIT,
                "reuse_code": None,
                "predecessor_codes": predecessor_codes,
            })
    return decisions


def mint_codes(decisions, taken_codes):
    """Assign fresh codes where a decision cannot reuse one.

    ``taken_codes`` is the complete set of codes ever minted, including
    codes from withdrawn versions: those stay reserved and are never reused.
    Reused codes are claimed again for their original group.
    """
    used = set(taken_codes)
    next_number = max((int(code[len(CODE_PREFIX):]) for code in used), default=0)
    assigned = []
    for decision in decisions:
        if decision["reuse_code"] is not None:
            code = decision["reuse_code"]
            if code not in used:
                raise Problem(409, "code_lineage_broken", "Predecessor profile code is missing.")
        else:
            next_number += 1
            code = f"{CODE_PREFIX}{next_number:06d}"
            while code in used:
                next_number += 1
                code = f"{CODE_PREFIX}{next_number:06d}"
            used.add(code)
        assigned.append({**decision, "profile_code": code})
    return assigned


def paper_slips(open_inspections):
    """Render the paper slip payload: only microzone and profile code."""
    return [
        {"microzone": inspection["microzone_id"], "profile_code": inspection["profile_code"]}
        for inspection in sorted(open_inspections, key=lambda row: row["microzone_id"])
    ]
