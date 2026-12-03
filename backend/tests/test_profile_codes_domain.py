from src.domain import codes


def rows(microzones, profile, code=None):
    output = []
    for microzone in microzones:
        row = {"id": microzone, "residue_profile": profile}
        if code is not None:
            row["profile_code"] = code
        output.append(row)
    return output


def group(microzones, profile, code):
    return {profile: rows(microzones, profile, code)}


def test_one_to_one_common_microzones_reuses_old_code():
    current = {
        "R1": rows(["m1", "m2"], "R1", "PC000001"),
        "R2": rows(["m3", "m4"], "R2", "PC000002"),
    }
    candidate = {
        "R1": rows(["m1", "m2"], "R1"),
        "R2": rows(["m3", "m4", "m5"], "R2"),
    }
    decisions = codes.compare_versions(current, candidate)
    kinds = {item["profile"]: item["match_kind"] for item in decisions}
    assert kinds == {"R1": codes.REUSE, "R2": codes.REUSE}
    assert {item["reuse_code"] for item in decisions} == {"PC000001", "PC000002"}


def test_split_group_forces_new_codes():
    current = {"R1": rows(["m1", "m2", "m3", "m4"], "R1", "PC000001")}
    candidate = {
        "R1": rows(["m1", "m2"], "R1"),
        "R2": rows(["m3", "m4"], "R2"),
    }
    decisions = {item["profile"]: item for item in codes.compare_versions(current, candidate)}
    assert decisions["R1"]["match_kind"] == codes.SPLIT
    assert decisions["R1"]["reuse_code"] is None
    assert decisions["R2"]["match_kind"] == codes.SPLIT
    assert decisions["R2"]["reuse_code"] is None
    assert decisions["R2"]["predecessor_codes"] == ["PC000001"]


def test_merged_group_forces_new_code():
    current = {
        "R1": rows(["m1", "m2"], "R1", "PC000001"),
        "R2": rows(["m3", "m4"], "R2", "PC000002"),
    }
    candidate = {"R1": rows(["m1", "m2", "m3", "m4"], "R1")}
    decision = codes.compare_versions(current, candidate)[0]
    assert decision["match_kind"] == codes.MERGE
    assert decision["reuse_code"] is None
    assert decision["predecessor_codes"] == ["PC000001", "PC000002"]


def test_unseen_group_is_fresh():
    current = {"R1": rows(["m1"], "R1", "PC000001")}
    candidate = {
        "R1": rows(["m1"], "R1"),
        "R2": rows(["m9"], "R2"),
    }
    decisions = {item["profile"]: item for item in codes.compare_versions(current, candidate)}
    assert decisions["R1"]["match_kind"] == codes.REUSE
    assert decisions["R2"]["match_kind"] == codes.FRESH
    assert decisions["R2"]["reuse_code"] is None


def test_reshuffle_on_common_microzones_does_not_reuse():
    # Old R1={m1,m2}, R2={m3,m4}; new R1={m1,m3}, R2={m2,m4}: every group
    # overlaps two old groups, so nothing is a one-to-one continuation.
    current = {
        "R1": rows(["m1", "m2"], "R1", "PC000001"),
        "R2": rows(["m3", "m4"], "R2", "PC000002"),
    }
    candidate = {
        "R1": rows(["m1", "m3"], "R1"),
        "R2": rows(["m2", "m4"], "R2"),
    }
    decisions = codes.compare_versions(current, candidate)
    assert {item["match_kind"] for item in decisions} == {codes.MERGE}
    assert all(item["reuse_code"] is None for item in decisions)


def test_mint_codes_skips_withdrawn_reserved_codes():
    decisions = [
        {"profile": "R1", "match_kind": codes.FRESH, "reuse_code": None,
         "predecessor_codes": [], "microzones": ["m1"]},
        {"profile": "R2", "match_kind": codes.FRESH, "reuse_code": None,
         "predecessor_codes": [], "microzones": ["m2"]},
    ]
    assigned = codes.mint_codes(decisions, {"PC000001", "PC000002"})
    assert [item["profile_code"] for item in assigned] == ["PC000003", "PC000004"]


def test_mint_codes_keeps_reused_code():
    decisions = [
        {"profile": "R1", "match_kind": codes.REUSE, "reuse_code": "PC000007",
         "predecessor_codes": ["PC000007"], "microzones": ["m1"]},
    ]
    assigned = codes.mint_codes(decisions, {"PC000007"})
    assert assigned[0]["profile_code"] == "PC000007"


def test_paper_slips_only_carry_microzone_and_code():
    inspections = [
        {"microzone_id": "m2", "profile_code": "PC000002", "board": "QX-01", "state": "open"},
        {"microzone_id": "m1", "profile_code": "PC000001", "board": "QX-02", "state": "open"},
    ]
    assert codes.paper_slips(inspections) == [
        {"microzone": "m1", "profile_code": "PC000001"},
        {"microzone": "m2", "profile_code": "PC000002"},
    ]
