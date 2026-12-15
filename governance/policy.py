#!/usr/bin/env python3
"""Who owns each path, how much review it needs, and whether it is reserved (decision 0015 §3).

`governance/policies/roles.yaml` is charter §5 as data: every tracked path maps to one
owning role, a review tier and, where decision 0010 §2 reserves it, a reserved class. This
module reads it; contract C29 runs `problems()` on every tracked path; `dbt/api_exposures.py` reads `resolve()`.
`.github/CODEOWNERS` is kept by hand and validated by GitHub; nothing here generates it.

How a path resolves. Each rule names a path: a file (`docs/key_numbers.json`) or a directory
ending in `/` (`dt/engine/`). The longest rule that matches wins, so exactly one rule answers
for any path: a file rule beats its directory, a directory beats its parent. There is no
catch-all: a path no rule reaches is unowned, and C29 fails on it. Tests belong to the owner
of the code under test (charter §5): `tests/unit/test_<name>.py` resolves as the tracked
module named `<name>.py`, unless roles.yaml names the test itself.

    python governance/policy.py <path>...     # who owns these, at what tier
    python governance/policy.py --check       # every tracked path owned (what C29 runs)
"""
import pathlib
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
POLICY = ROOT / "governance" / "policies" / "roles.yaml"


def load(path=POLICY, guarded=None):
    """The role policy with the guarded paths merged in: governance/policies/guarded_paths.yaml (beside the policy file, or `guarded`) gives the class `claims`,
    its approver and the paths that carry it, so every reader of the policy sees one dict."""
    path = pathlib.Path(path)
    pol = yaml.safe_load(path.read_text(encoding="utf-8"))
    gpath = pathlib.Path(guarded) if guarded else path.with_name("guarded_paths.yaml")
    if not gpath.is_file():
        return pol
    return merge_guarded(pol, yaml.safe_load(gpath.read_text(encoding="utf-8")))


def merge_guarded(pol, g):
    """`pol` (roles.yaml) with `g` (guarded_paths.yaml) merged in. The guarded classes come first in `reserved_classes`, their approvers join `reserved_approver`, and each
    guarded path takes its class (and `conditional`) on the rule that roles.yaml gives it an owner and a tier. A guarded rule without a rule in roles.yaml is an error."""
    out = dict(pol)
    out["reserved_classes"] = list(g.get("classes") or []) + list(pol.get("reserved_classes") or [])
    out["reserved_approver"] = {**(g.get("approver") or {}), **(pol.get("reserved_approver") or {})}
    paths = {rule: dict(entry or {}) for rule, entry in pol["paths"].items()}
    for rule, e in (g.get("paths") or {}).items():
        if rule not in paths:
            raise ValueError(f"guarded_paths.yaml: {rule}: no rule in roles.yaml (its owner and tier)")
        paths[rule]["reserved"] = e["class"]
        if e.get("conditional"):
            paths[rule]["conditional"] = True
    out["paths"] = paths
    return out


def _matches(rule, path):
    return path.startswith(rule) if rule.endswith("/") else path == rule


def _rule_for(policy, path):
    best = None
    for rule in policy["paths"]:
        if _matches(rule, path) and (best is None or len(rule) > len(best)):
            best = rule
    return best


def resolve(path, policy=None, tracked=None):
    """{"path", "rule", "owner", "tier", "reserved", "via"} for one path, or None if unowned."""
    policy = policy or load()
    rule = _rule_for(policy, path)
    via = None
    if path.startswith("tests/") and (rule is None or rule.startswith("tests")) and path.endswith(".py"):
        explicit = rule if rule and not rule.endswith("/") else None
        if explicit is None:
            name = pathlib.PurePosixPath(path).name
            if name.startswith("test_"):
                target = name[len("test_"):]
                modules = sorted(p for p in (tracked or []) if p.endswith("/" + target)
                                 and not p.startswith("tests/"))
                if len(modules) == 1:
                    sub = resolve(modules[0], policy)
                    if sub:
                        return dict(sub, path=path, via=f"tests follow the code under test: {modules[0]}")
    if rule is None:
        return None
    entry = dict(policy["defaults"], **(policy["paths"][rule] or {}))
    # `conditional`: only some changes are reserved (a widening, a moved estimate), and the
    # reviewer's verdict says which; the gate must not send every such PR to the project lead.
    # `append_only_from_anywhere`: any role may append; changing or removing is the owner's.
    return {"path": path, "rule": rule, "owner": entry["owner"], "tier": entry["tier"],
            "reserved": entry.get("reserved"), "conditional": bool(entry.get("conditional")),
            "append_only_from_anywhere": bool(entry.get("append_only_from_anywhere")), "via": via}


def tracked_paths(root=ROOT):
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True)
    return sorted(x for x in p.stdout.decode("utf-8").split("\0") if x)


def problems(paths, policy=None):
    """What C29 fails on: unowned paths, unknown owners, tiers or reserved classes, and a
    reserved class on a rule whose owner cannot approve (only the project lead's account can)."""
    policy = policy or load()
    owners, tiers, classes = set(policy["owners"]), set(policy["tiers"]), set(policy["reserved_classes"])
    out = []
    for rule, entry in policy["paths"].items():
        e = dict(policy["defaults"], **(entry or {}))
        if e["owner"] not in owners:
            out.append(f"roles.yaml: {rule}: unknown owner {e['owner']!r}")
        if e["tier"] not in tiers:
            out.append(f"roles.yaml: {rule}: unknown tier {e['tier']!r}")
        if e.get("reserved") and e["reserved"] not in classes:
            out.append(f"roles.yaml: {rule}: unknown reserved class {e['reserved']!r}")
    approver = policy.get("reserved_approver")
    if approver is not None:                       # decision 0024: every class names its approver, and only two exist
        for cls in sorted(classes - set(approver)):
            out.append(f"roles.yaml: reserved class {cls!r} has no reserved_approver (read as project_lead)")
        for cls, who in sorted(approver.items()):
            if cls not in classes:
                out.append(f"roles.yaml: reserved_approver names unknown class {cls!r}")
            if who not in ("reviewer", "project_lead"):
                out.append(f"roles.yaml: reserved_approver {cls!r}: unknown approver {who!r}")
    unowned = [p for p in paths if resolve(p, policy, paths) is None]
    out += [f"unowned: {p}" for p in unowned[:20]]
    if len(unowned) > 20:
        out.append(f"unowned: … and {len(unowned) - 20} more")
    return out


def self_test():
    """(ok, lines): C29 must fail on an unowned path, an unknown owner or class, and an unknown or missing approver."""
    base = {"owners": ["platform"], "tiers": ["routine"], "reserved_classes": ["claims"],
            "defaults": {"tier": "routine"},
            "paths": {"a/": {"owner": "platform"}, "a/b.json": {"owner": "platform", "reserved": "claims"}}}
    cases = [
        ("an unowned path", base, ["a/x.py", "z/new.py"], "unowned: z/new.py"),
        ("an unknown owner", dict(base, paths={**base["paths"], "c/": {"owner": "nobody"}}), ["a/x.py"],
         "unknown owner"),
        ("an unknown reserved class", dict(base, paths={**base["paths"], "d.md": {"owner": "platform",
                                                                                "reserved": "vibes"}}),
         ["a/x.py"], "unknown reserved class"),
        ("a reserved class with no approver (SO-7 F)", dict(base, reserved_approver={}), ["a/x.py"], "has no reserved_approver"),
    ]
    ok, lines = True, []
    for label, pol, paths, want in cases:
        got = problems(paths, pol)
        hit = any(want in g for g in got)
        ok &= hit
        lines.append(f"  {'bites  ' if hit else '★FAILED'} {label}")
    most = _rule_for(base, "a/b.json") == "a/b.json" and _rule_for(base, "a/c.json") == "a/"
    ok &= most
    lines.append(f"  {'bites  ' if most else '★FAILED'} the longest rule wins")
    bad = problems(["a/x.py"], dict(base, reserved_approver={"claims": "vibes", "ghost": "reviewer"}))
    flagged = any("unknown approver" in g for g in bad) and any("unknown class 'ghost'" in g for g in bad)
    ok &= flagged
    lines.append(f"  {'bites  ' if flagged else '★FAILED'} an unknown approver or class in reserved_approver")
    return ok, lines


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if argv == ["--self-test"]:
        ok, lines = self_test()
        print("\n".join(lines))
        return 0 if ok else 1
    if argv == ["--check"]:
        paths = tracked_paths()
        probs = problems(paths)
        print("\n".join(probs) if probs else f"every one of {len(paths)} tracked paths has one owner")
        return 1 if probs else 0
    policy, paths = load(), tracked_paths()
    for p in argv:
        r = resolve(p, policy, paths)
        print(f"{p}: " + (f"{r['owner']}, tier {r['tier']}" + (f", reserved: {r['reserved']}" if r["reserved"] else "")
                          + f" (rule {r['rule']}" + (f"; {r['via']}" if r["via"] else "") + ")" if r else "UNOWNED"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
