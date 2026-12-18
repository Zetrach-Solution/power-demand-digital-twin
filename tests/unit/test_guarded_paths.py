"""governance/policies/guarded_paths.yaml: the guarded paths are their own file, and the split changed nothing about what the policy says."""
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import guarded_paths as gp  # noqa: E402
import policy  # noqa: E402

ROLES = ROOT / "governance" / "policies" / "roles.yaml"
GUARDED = ROOT / "governance" / "policies" / "guarded_paths.yaml"


def test_the_checks_of_the_file_bite():
    ok, lines = gp.self_test()
    assert ok, lines


def test_splitting_a_policy_and_merging_it_back_is_the_identity():
    before = {"owners": ["a"], "tiers": ["routine"], "reserved_classes": ["claims", "authority"], "defaults": {"tier": "routine"},
              "reserved_approver": {"claims": "reviewer", "authority": "reviewer"},
              "paths": {"dt/engine/": {"owner": "a", "reserved": "claims", "conditional": True}, "k.json": {"owner": "a", "reserved": "claims"},
                        "x.py": {"owner": "a", "reserved": "authority", "conditional": True}, "y/": {"owner": "a"}}}
    roles = {**before, "reserved_classes": ["authority"], "reserved_approver": {"authority": "reviewer"},
             "paths": {"dt/engine/": {"owner": "a"}, "k.json": {"owner": "a"}, "x.py": {"owner": "a", "reserved": "authority", "conditional": True}, "y/": {"owner": "a"}}}
    g = {"classes": ["claims"], "approver": {"claims": "reviewer"},
         "paths": {"dt/engine/": {"class": "claims", "conditional": True}, "k.json": {"class": "claims"}}}
    assert policy.merge_guarded(roles, g) == before


def test_a_guarded_rule_with_no_owner_in_roles_yaml_is_refused():
    try:
        policy.merge_guarded({"paths": {}}, {"paths": {"a/": {"class": "claims"}}})
    except ValueError as e:
        assert "no rule in roles.yaml" in str(e)
    else:
        raise AssertionError("a guarded rule without an owner was merged")


def test_the_file_is_well_formed_against_the_tracked_paths_and_its_checks_bite():
    assert gp.problems(gp.load(), gp.tracked_paths()) == []
    ok, lines = gp.self_test()
    assert ok, lines


def test_roles_yaml_holds_none_of_the_guard_and_every_guarded_rule_has_an_owner_there():
    roles = yaml.safe_load(ROLES.read_text(encoding="utf-8"))
    g = gp.load()
    assert "claims" not in roles["reserved_classes"]
    assert "claims" not in roles["reserved_approver"]
    assert all((e or {}).get("reserved") not in gp.CLASSES for e in roles["paths"].values())
    assert set(g["paths"]) <= set(roles["paths"])


def test_the_merged_policy_gives_every_guarded_path_its_class_and_approver():
    g = gp.load()
    pol = policy.load()
    assert pol["reserved_classes"][:1] == g["classes"]
    for cls, who in g["approver"].items():
        assert pol["reserved_approver"][cls] == who == "reviewer"          # decision 0047: the reviewer approves the guarded class
    for rule, e in g["paths"].items():
        merged = pol["paths"][rule]
        assert merged["reserved"] == e["class"] and bool(merged.get("conditional")) == bool(e.get("conditional")), rule
        assert policy.resolve(rule, pol, [rule])["reserved"] == e["class"]


# the guarded paths, as a literal: what every reader of the policy must see (2026-11-23)
CLAIMS = {"docs/key_numbers.json": False, "artifacts/golden/": False, "dt/engine/": True, "dt/training/": True, "pipelines/persist_stage2_fy2024.py": True, "conf/model/": True,
          "artifacts/out/": True}


def _mismatches(pol):
    out = []
    for cls, rules in (("claims", CLAIMS),):
        for rule, conditional in rules.items():
            e = (pol.get("paths") or {}).get(rule) or {}
            if e.get("reserved") != cls or bool(e.get("conditional")) != conditional:
                out.append(f"{rule}: {cls}/{conditional}, got {e.get('reserved')}/{bool(e.get('conditional'))}")
        if cls not in (pol.get("reserved_classes") or []) or (pol.get("reserved_approver") or {}).get(cls) != "reviewer":
            out.append(f"class {cls} or its approver")
    guarded_rules = set(CLAIMS)
    extra = {r for r, e in (pol.get("paths") or {}).items() if (e or {}).get("reserved") == "claims"} - guarded_rules
    return out + [f"unexpected guarded rule {r}" for r in sorted(extra)]


def test_every_reader_sees_the_guarded_paths_as_the_literal_above():
    assert _mismatches(policy.load()) == []


def test_the_literal_check_fails_when_any_one_guarded_rule_or_class_is_removed():
    g = yaml.safe_load(GUARDED.read_text(encoding="utf-8"))
    roles = yaml.safe_load(ROLES.read_text(encoding="utf-8"))
    for rule in g["paths"]:
        without = {**g, "paths": {r: e for r, e in g["paths"].items() if r != rule}}
        assert _mismatches(policy.merge_guarded(roles, without)), rule
    assert _mismatches(policy.merge_guarded(roles, {**g, "approver": {}}))
    assert _mismatches(roles)                                                    # roles.yaml alone no longer holds the guard
