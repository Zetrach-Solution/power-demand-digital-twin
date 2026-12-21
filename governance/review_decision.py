#!/usr/bin/env python3
"""The approval decision of a pull request, in code and not in the model (the project lead, 2026-12-06 and 2026-12-09; issue #677).

    python3 -I -S -c "import sys; sys.path.insert(0, 'governance'); import review_decision as r; sys.exit(r.main())" \
        --pr N --head SHA --files files.json --findings findings.json \
        --out decision.json --comment comment.md --review review.md [--truncated-at LINES]
    python3 -I -S -c "...; sys.exit(r.reviewed_main())" --reviews reviews.json --head SHA     # one review per head: reviewed=true|false
    python3 -I -S -c "...; sys.exit(r.revision_main())" --pr pr.json --comments comments.json --head SHA \
        --reason review --instruction what.md --out comment.md                               # the revision loop: action=request|cap|skip
    python3 -I -S -c "...; sys.exit(r.revision_main())" --pr pr.json --comments comments.json --head SHA \
        --reason check --failed failed.tsv --logs DIR --run-url URL --out comment.md         # a red gates run: also action=unreadable

The workflow `reviewer.yml` reads the diff once, the model reviews it once, and this file turns the model's findings and the changed paths into
one action. It reads no network and runs nothing; it uses the standard library alone, because the runner image's `python3 -I -S` runs it.
This file has no `if __name__ == "__main__":` guard on purpose: the entry-point hook (.pre-commit-config.yaml) takes no new runnable
script, so the workflow imports the module and calls `main`.

The reviewer App approves (event APPROVE) only when the review's `blocking` list is empty, and only at the head that was reviewed; otherwise
it posts the findings as a COMMENT review and never blocks (the project lead, 2026-12-21): action `revise`. The required checks and the code
owners are not read here: the ruleset of main gates the merge on them by itself, so an approval does not wait. Anything that cannot be read
(findings not in the expected shape, a head the findings do not name, no changed path) is no approval: the decision is closed by default.
Findings that cannot be read ask for no revision either, since the agent cannot fix them (action `none`).

The revision loop (decision 0078, amending 0066; docs/decisions/0078-agent-jobs-are-dispatched-and-revised-by-github-events.md, merged by
the project lead in #895): when the review has blocking findings, or a check of gates.yml
fails, on an agent pull request (author pgdt-agents[bot], branch claude/... of this repository), reviewer.yml's job `revise` posts, as the
reviewer App, a comment that begins `@claude`; claude.yml takes it as a revision run. `revision` decides: one request per head, at most CAP
rounds per pull request, counted as the reviewer App's comments that begin `@claude`; at the cap the label NEEDS_HUMAN, and no more.
A red run's request carries each failed job's log (`log_excerpt`: the last TAIL lines, and pytest's `FAILED` and `E ` lines from anywhere in
it). A failed job whose log could not be read asks for no revision, since the agent cannot fix what it cannot see (issue #1437): the label
NEEDS_HUMAN and a note with the run's link instead (action `unreadable`).
"""
import argparse
import json
import pathlib
import re
import sys

MARKER = "pgdt-auto-approval"           # in the approval's body: the audit finds the week's approvals by it
CONDITIONS = ("blocking",)
REVIEWER = "pgdt-reviewer[bot]"         # the reviewer App's login: its reviews are the ones counted per head
AGENT = "pgdt-agents[bot]"              # the agent jobs' account: only its pull requests on an agent branch are revised automatically
CAP = 3                                 # automatic revision rounds per pull request
NEEDS_HUMAN = "needs-human"             # the label at the cap; while a pull request carries it, nothing is asked automatically
ROUND = "pgdt-revision-request"         # the marker of an automatic request, with its head: one request per head
LEADS = {"review": "the automatic review found blocking findings at `{head}`. Change the pull request so that nothing below blocks.",
         "check": "a check of gates.yml failed at `{head}`. Fix its cause; each failed job's name and the last 80 lines of its log follow, "
                  "after its pytest `FAILED` and `E ` lines from earlier in the log."}
TAIL = 80                               # the last lines of a failed job's log that a revision request carries
KEPT = 100                              # at most this many pytest failure lines from before the tail
WIDTH = 500                             # a longer log line is cut to this many characters
BUDGET = 28000                          # the characters of log text in one request, shared by the failed jobs (GitHub's limit is 65536)
FAILURE = re.compile(r"(FAILED|E) |_{3,} \S.* _{3,}$")         # pytest's failure lines: the test's id, its assertion and its header
ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")                 # colour and cursor escapes: pytest colours its output on the runner
STAMP = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T[0-9:.]+Z ?")     # the timestamp that starts every line of a job's log


def blocking_of(findings):
    """The findings' `blocking` list, or None when the findings are not a mapping with a list of strings (which then blocks)."""
    if not isinstance(findings, dict):
        return None
    blocking = findings.get("blocking")
    if not isinstance(blocking, list) or not all(isinstance(b, str) for b in blocking):
        return None
    return [b for b in blocking if b.strip()]


def decide(*, head, findings, changed_paths):
    """The decision. Pure. Returns {approve, action, event: APPROVE | COMMENT, head, conditions: {name: bool}, reasons: [str]}."""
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
    return {"approve": approve, "action": action, "event": "APPROVE" if approve else "COMMENT", "head": head, "conditions": conditions, "reasons": reasons}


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


def rounds(comments, login=REVIEWER):
    """The automatic revision requests so far: the reviewer App's comments that begin `@claude`, each of which started a revision run."""
    return [c for c in comments if isinstance(c, dict) and isinstance(c.get("user"), dict) and c["user"].get("login") == login
            and str(c.get("body") or "").startswith("@claude")] if isinstance(comments, list) else []


def log_excerpt(text, tail=TAIL, budget=BUDGET):
    """What a revision request carries of one failed job's log, as GitHub's job-log endpoint returns it: without the timestamps, the
    terminal escapes and the runner's own clean-up; the last `tail` lines, after pytest's `FAILED` and `E ` lines from before them (at most
    KEPT). Over `budget` characters, the earliest lines go first, the last line never. "" when the log holds nothing."""
    lines = []
    for line in (text or "").splitlines():
        line = ESCAPE.sub("", STAMP.sub("", line, count=1)).rstrip()
        if line.startswith("Post job cleanup."):
            break
        lines.append(line[:WIDTH])
    while lines and not lines[-1].strip():
        lines.pop()
    if not any(line.strip() for line in lines):
        return ""
    before, last = (lines[:-tail], lines[-tail:]) if len(lines) > tail else ([], lines)
    kept = [line for line in before if FAILURE.match(line)][:KEPT]
    while (kept or len(last) > 1) and sum(len(line) + 1 for line in kept + last) + 200 > budget:
        (kept or last).pop(0)
    if not before:
        return "\n".join(last)
    return "\n".join([f"[the first {len(before)} lines of the log are cut; {len(kept)} pytest failure lines of them follow]"] + kept
                     + ["[the last lines of the log]"] + last)


def check_instruction(failed, logs):
    """(instruction, unread) for a red gates run: each failed job's name and its log's excerpt, and the names of the failed jobs whose log
    could not be read. `failed` holds the lines `id<TAB>name` the jobs API listed; `logs` the directory where `<id>.log` was saved. A run
    with no failed job listed is unread as a whole."""
    parts, unread = [], []
    rows = [row for row in failed if row.strip()]
    for row in rows:
        job, _, name = row.rstrip("\r\n").partition("\t")
        name = name.strip() or f"job {job}"
        try:
            text = (pathlib.Path(logs) / f"{job}.log").read_text(encoding="utf-8", errors="replace") if re.fullmatch(r"\d+", job) else ""
        except OSError:
            text = ""
        excerpt = log_excerpt(text, budget=BUDGET // len(rows))
        if not excerpt:
            unread.append(name)
            continue
        fence = "`" * max([3] + [len(run) + 1 for run in re.findall(r"`+", excerpt)])
        parts.append(f"### {name}\n\n{fence}text\n{excerpt}\n{fence}\n")
    return "\n".join(parts), (unread if rows else ["the run's failed jobs (the jobs API listed none)"])


def revision(pr, comments, head, reason, instruction, unread=()):
    """{action: request | cap | unreadable | skip, why, round}: whether to ask the agent to revise `pr` at `head`. Pure; anything unread
    is a skip, except a failed job's log (`unread`, its names): no request then, but `unreadable`, which labels the pull request."""
    pr = pr if isinstance(pr, dict) else {}
    h, base = pr.get("head") or {}, pr.get("base") or {}
    labels = {x.get("name") for x in pr.get("labels") or [] if isinstance(x, dict)}
    done = rounds(comments)
    skip = [why for bad, why in (
        (pr.get("state") != "open", "the pull request is not open"),
        ((pr.get("user") or {}).get("login") != AGENT, f"its author is not {AGENT}"),
        (not str(h.get("ref") or "").startswith("claude/"), "its branch is not an agent branch (claude/...)"),
        (not (h.get("repo") or {}).get("full_name") or (h.get("repo") or {}).get("full_name") != (base.get("repo") or {}).get("full_name"),
         "its head is not a branch of this repository"),
        (not re.fullmatch(r"[0-9a-f]{40}", head or "") or h.get("sha") != head, f"its head is not {head}"),
        (reason not in LEADS, f"'{reason}' is not a reason"),
        (not unread and not (instruction or "").strip(), "nothing to revise was read"),
        (NEEDS_HUMAN in labels, f"it carries {NEEDS_HUMAN}"),
        (any(f"<!-- {ROUND} head={head} " in str(c.get("body")) for c in done), "a revision was asked for at this head already"),
    ) if bad]
    if skip:
        return {"action": "skip", "why": skip[0], "round": len(done)}
    if unread:
        return {"action": "unreadable", "why": "the log of " + ", ".join(unread) + " could not be read", "round": len(done), "unread": list(unread)}
    if len(done) >= CAP:
        return {"action": "cap", "why": f"{len(done)} automatic rounds, the cap", "round": len(done)}
    return {"action": "request", "why": reason, "round": len(done) + 1}


def revision_comment(d, head, reason, instruction, run_url=None):
    """The comment to post: the request, which begins `@claude` and ends with the marker, the note at the cap, or the note on a log that
    could not be read. A note never begins `@claude`: it starts no run and is no round."""
    if d["action"] == "unreadable":
        return (f"No automatic revision at `{head}`: the log of {', '.join(f'`{n}`' for n in d['unread'])} could not be read, and a request "
                f"without the failure would leave the agent guessing. It carries `{NEEDS_HUMAN}` now; a person reads the run"
                + (f": {run_url}" if run_url else "") + ".\n")
    if d["action"] == "cap":
        return (f"The automatic revision loop stopped: {CAP} rounds were asked for and this pull request still needs changes. It carries "
                f"`{NEEDS_HUMAN}` now; a person decides. A comment that begins `@claude` still asks the agent for a revision by hand.\n")
    return f"@claude {LEADS[reason].format(head=head)}\n\n{instruction.strip()[:30000]}\n\n<!-- {ROUND} head={head} round={d['round']} -->\n"


def revision_main(argv=None):
    """Prints `action=request|cap|unreadable|skip` (a line for $GITHUB_OUTPUT) and writes the comment for any but a skip. Unread input
    skips; an unread log of a failed job (`--failed`, `--logs`) is `unreadable`."""
    ap = argparse.ArgumentParser(description=revision.__doc__.split("\n")[0])
    for flag in ("--pr", "--comments", "--head", "--reason", "--out"):
        ap.add_argument(flag, required=True)
    ap.add_argument("--instruction", help="what to revise (the review's body)")
    ap.add_argument("--failed", help="a red run's failed jobs, `id<TAB>name` a line; with --logs, the instruction is built from their logs")
    ap.add_argument("--logs", help="the directory of the failed jobs' logs, `<id>.log`")
    ap.add_argument("--run-url", help="the red run's link, for the note on a log that could not be read")
    a = ap.parse_args(argv)
    unread = ()
    if a.failed is not None:
        try:
            failed = pathlib.Path(a.failed).read_text(encoding="utf-8").splitlines()
        except OSError:
            failed = []
        instruction, unread = check_instruction(failed, a.logs or ".")
    else:
        try:
            instruction = pathlib.Path(a.instruction).read_text(encoding="utf-8") if a.instruction else ""
        except OSError:
            instruction = ""
    d = revision(_load_or_none(a.pr), _load_or_none(a.comments), a.head, a.reason, instruction, unread)
    if d["action"] != "skip":
        pathlib.Path(a.out).write_text(revision_comment(d, a.head, a.reason, instruction, a.run_url), encoding="utf-8")
    print(f"action={d['action']}")
    print(f"revision at {a.head}: {d['action']} ({d['why']}; round {d['round']} of {CAP})", file=sys.stderr)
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
    """The body of the advisory findings review: what the agent must address (`blocking:`), read alike by its revision and by people."""
    head = f"Automatic review: findings at `{decision['head']}` (advisory; the merge is gated by required checks and code owners)."
    return "\n".join([head, ""] + [f"- {r}" for r in decision["reasons"]]) + "\n"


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
    ap.add_argument("--review", help="write the body of the approval or of the advisory findings review here")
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
