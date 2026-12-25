"""Applying the disclosure rules, and recording that they were applied.

The rules themselves are pure functions in dt/core/disclosure_rules.py, so they can
be tested and reasoned about. This package is the part that touches the world: it
loads the policy, evaluates a delivery, and writes an audit line.

The audit line is not bureaucracy. For grid data, "who received what, at what
resolution, when" is the question a regulator or a data owner asks first, and it
cannot be answered retrospectively unless it was recorded at the time.
"""

import json
import pathlib
import time

import yaml

from dt.core.disclosure_rules import Decision, decide

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY = ROOT / "governance" / "policies" / "disclosure.yaml"
AUDIT = (
    ROOT / "artifacts" / "disclosure_audit.jsonl"
)  # the default, used by the pipeline: a path inside the working tree
AUDIT_ENV = "PGDT_AUDIT_PATH"  # the served API's kept location (an absolute path outside the working tree); release() reads it on every call


def audit_path(env=None):
    """Where release() writes: PGDT_AUDIT_PATH when set, else the default."""
    import os

    value = ((env if env is not None else os.environ).get(AUDIT_ENV) or "").strip()
    return pathlib.Path(value) if value else AUDIT


def audit_problem(env=None):
    """None when the audit location is fit for a served route, else what is wrong (the name and the reason, never a value that is a secret: a path is not one).
    Fit means: the setting is present, absolute, outside the repository working tree, and a line can be appended to it. Appending is tried with an empty write,
    which creates the file if it is absent and changes nothing if it is not."""
    import os

    value = ((env if env is not None else os.environ).get(AUDIT_ENV) or "").strip()
    if not value:
        return f"{AUDIT_ENV} is not set: a served export would keep no record of who received what"
    path = pathlib.Path(value)
    if not path.is_absolute():
        return f"{AUDIT_ENV} is not an absolute path"
    try:
        path.resolve().relative_to(ROOT)
        return f"{AUDIT_ENV} is inside the working tree, which is not a kept location"
    except ValueError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
    except OSError as e:
        return f"{AUDIT_ENV} is not writable ({type(e).__name__})"
    return None


def policy():
    return yaml.safe_load(POLICY.read_text(encoding="utf-8"))


def evaluate(audience, grain, **kw):
    """Decide a delivery."""
    return decide(audience, grain, **kw)


def release(audience, grain, *, what, actor="pipeline", **kw):
    """Evaluate and record. Returns the decision; the caller must honour it.

    Deliberately not a decorator or a context manager that silently drops data: the
    caller has to look at the answer and act, because the right response to a refusal
    is usually to deliver something coarser, not to deliver nothing.
    """
    d = evaluate(audience, grain, **kw)
    path = audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "actor": actor,
                    "audience": audience,
                    "grain": grain,
                    "what": what,
                    "allowed": d.allowed,
                    "reason": d.reason,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    return d


# a submit's decisions, and a rename's (#1727): renamed, cleared, not-found (a run the organisation does not hold) and not-owner (a colleague's run,
# an object-level authorisation failure, #1951); a rename's line never holds the name. A cancel's (#2189): cancelled, not-cancellable (a run that has
# ended), and the rename's not-found and not-owner
WRITE_DECISIONS = (
    "accepted",
    "reused",
    "no-organisation",
    "invalid",
    "quota",
    "unavailable",
    "renamed",
    "cleared",
    "not-found",
    "not-owner",
    "cancelled",
    "not-cancellable",
)


def record_write(*, subject, organisation, spec_hash, decision, run_id, actor="api"):
    """Record one write request of the API (a scenario run submitted, decision 0081 point 6) as a line of the same audit file release() writes,
    refused requests included: who asked, for which organisation, which spec, what was decided and which run it names (None when none)."""
    if decision not in WRITE_DECISIONS:
        raise ValueError(f"decision {decision!r} is not one of {WRITE_DECISIONS}")
    path = audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "actor": actor,
        "subject": subject,
        "organisation": organisation,
        "spec_hash": spec_hash,
        "decision": decision,
        "run_id": run_id,
    }
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


__all__ = [
    "evaluate",
    "release",
    "record_write",
    "policy",
    "decide",
    "Decision",
    "audit_path",
    "audit_problem",
]
