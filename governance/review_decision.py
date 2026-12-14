#!/usr/bin/env python3
"""The approval decision of a pull request, in code and not in the model (the project lead, 2026-12-06 and 2026-12-09; issue #677).

    python3 -I -S -c "import sys; sys.path.insert(0, 'governance'); import review_decision as r; sys.exit(r.main())" \
        --pr N --head SHA --files files.json --findings findings.json \
        --out decision.json --comment comment.md --review review.md [--truncated-at LINES]
    python3 -I -S -c "...; sys.exit(r.reviewed_main())" --reviews reviews.json --head SHA     # one review per head: reviewed=true|false

The workflow `reviewer.yml` reads the diff once, the model reviews it once, and this file turns the model's findings and the changed paths into
one action. It reads no network and runs nothing; it uses the standard library alone, because the runner image's `python3 -I -S` runs it.
This file has no `if __name__ == "__main__":` guard on purpose: the entry-point hook (.pre-commit-config.yaml) takes no new runnable
script, so the workflow imports the module and calls `main`.

The reviewer App approves only when the review's `blocking` list is empty, and only at the head that was reviewed.
The required checks and the code owners are not read here: the ruleset of main holds the merge for them by itself, so an approval does not wait.
Anything that cannot be read (findings not in the expected shape, a head the findings do not name, no changed path) is no approval: the
decision is closed by default. Findings that cannot be read ask for no revision either, since the agent cannot fix them (action `none`).

Actions: `approve`; `revise` (a review with changes requested; `@claude` in a comment then asks the agent for the revision, decision 0066); `none`.
"""
import argparse
import json
import pathlib
import re

MARKER = "pgdt-auto-approval"           # in the approval's body: the audit finds the week's approvals by it
CONDITIONS = ("blocking",)
REVIEWER = "pgdt-reviewer[bot]"         # the reviewer App's login: its reviews are the ones counted per head


def blocking_of(findings):
    """The findings' `blocking` list, or None when the findings are not a mapping with a list of strings (which then blocks)."""
    if not isinstance(findings, dict):
        return None
    blocking = findings.get("blocking")
    if not isinstance(blocking, list) or not all(isinstance(b, str) for b in blocking):
        return None
    return [b for b in blocking if b.strip()]


def decide(*, head, findings, changed_paths):
    """The decision. Pure. Returns {approve, action, head, conditions: {name: bool}, reasons: [str]}."""
    reasons = []
    said = findings.get("reviewed_head") if isinstance(findings, dict) else None
    unread = not re.fullmatch(r"[0-9a-f]{40}", head or "") or (findings is not None and said != head)
    if unread:
        reasons.append(f"the findings name {said or 'no head'}, not the head {head or 'unknown'}: a head that was not reviewed is never approved")
    blocking = blocking_of(findings)
    if blocking is None:
        reasons.append("the review's findings are missing or not in the expected shape (a `blocking` list of strings)")
    elif blocking:
        reasons += [f"blocking: {b}" for b in blocking]
    if not changed_paths:
        reasons.append("the list of changed files is empty or was not read")
    conditions = {"blocking": blocking == []}
    approve = all(conditions.values()) and not unread and bool(changed_paths)
    action = "approve" if approve else ("revise" if blocking and not unread else "none")
    return {"approve": approve, "action": action, "head": head, "conditions": conditions, "reasons": reasons}


def reviewed_at(reviews, head, login=REVIEWER):
    """True when `login` has a review that still stands at `head`: one review per head (issue #834).

    Only a review whose `commit_id` is the head counts, and only one not DISMISSED: an approval dismissed as stale when the branch was
    updated from main does not stand, so the new head is reviewed. Anything not in the expected shape counts as no review."""
    if not isinstance(reviews, list) or not re.fullmatch(r"[0-9a-f]{40}", head or ""):
        return False
    return any(isinstance(r, dict) and r.get("commit_id") == head and r.get("state") != "DISMISSED"
               and isinstance(r.get("user"), dict) and r["user"].get("login") == login for r in reviews)


def reviewed_main(argv=None):
    """`--reviews FILE --head SHA`: prints `reviewed=true` or `reviewed=false` (a line for $GITHUB_OUTPUT). An unreadable file is not reviewed."""
    ap = argparse.ArgumentParser(description=reviewed_at.__doc__.split("\n")[0])
    ap.add_argument("--reviews", required=True, help="JSON: the pull request's reviews, as GET pulls/N/reviews lists them")
    ap.add_argument("--head", required=True)
    a = ap.parse_args(argv)
    print(f"reviewed={'true' if reviewed_at(_load_or_none(a.reviews), a.head) else 'false'}")
    return 0


def summary_line(pr, decision):
    """The one audit line of an approval, for the job summary."""
    parts = " ".join(f"{k}={'yes' if decision['conditions'][k] else 'no'}" for k in CONDITIONS)
    return f"auto-approved: pull request #{pr}, sha {decision['head']}, {parts}"


def review_comment(head, findings, truncated_at=None):
    """The pull request comment: the review, a few hundred words, from the model's structured result."""
    f = findings if isinstance(findings, dict) else {}
    lines = [f"Automatic review of `{head}`: the diff only, one pass; the tests are the checks' work.", ""]
    if truncated_at:
        lines += [f"The diff is longer than {truncated_at} lines; only the first {truncated_at} were read.", ""]
    if isinstance(f.get("summary"), str) and f["summary"].strip():
        lines += [f["summary"].strip(), ""]
    for title, key in (("Blocking", "blocking"), ("Notes", "notes"), ("Not checked", "not_checked")):
        items = [x for x in (f.get(key) or []) if isinstance(x, str) and x.strip()]
        if items:
            lines += [f"**{title}**"] + [f"- {x}" for x in items] + [""]
    blocking = blocking_of(findings)
    if blocking == []:
        lines += ["Nothing blocks.", ""]
    elif blocking is None:
        lines += ["The review's result could not be read.", ""]
    return "\n".join(lines).rstrip() + "\n"


def approval_body(pr, decision):
    return (f"Approved at `{decision['head']}` by policy (governance/review_decision.py): no blocking finding. "
            f"The ruleset still holds the merge for the required checks and the code owners.\n\n<!-- {MARKER} pr={pr} sha={decision['head']} -->")


def request_body(decision):
    """The body of the review with changes requested: what blocks, for the agent's revision."""
    return "\n".join([f"Automatic review: changes requested at `{decision['head']}`.", ""] + [f"- {r}" for r in decision["reasons"]]) + "\n"


def _load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def _load_or_none(path):
    """Findings the model wrote: a missing or unparsable file is None, which blocks."""
    try:
        return _load(path)
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pr", required=True)
    ap.add_argument("--head", required=True, help="the pull request's head sha, which the review read")
    ap.add_argument("--files", required=True, help="JSON: the changed paths (a list of strings; renames list both paths)")
    ap.add_argument("--findings", required=True, help="JSON the review wrote, with a `blocking` list")
    ap.add_argument("--truncated-at", type=int, help="the review read only this many lines of a longer diff")
    ap.add_argument("--out", required=True)
    ap.add_argument("--comment", help="write the review comment here")
    ap.add_argument("--review", help="write the body of the approval or of the review with changes requested here")
    ap.add_argument("--summary", help="append the audit line here (the job summary) when approving")
    a = ap.parse_args(argv)
    findings = _load_or_none(a.findings)
    files = _load_or_none(a.files)
    d = decide(head=a.head, findings=findings, changed_paths=[p for p in files if isinstance(p, str)] if isinstance(files, list) else [])
    pathlib.Path(a.out).write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    if a.comment and findings is not None:
        pathlib.Path(a.comment).write_text(review_comment(a.head, findings, a.truncated_at), encoding="utf-8")
    body = approval_body(a.pr, d) + "\n" if d["approve"] else (request_body(d) if d["action"] == "revise" else "")
    if a.review and body:
        pathlib.Path(a.review).write_text(body, encoding="utf-8")
    print(f"decision: {d['action']}" + "".join(f"\n- {r}" for r in d["reasons"]))
    if d["approve"] and a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write(summary_line(a.pr, d) + "\n")
    return 0
