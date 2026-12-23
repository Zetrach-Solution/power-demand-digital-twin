"""A commit-pinned action names its release in a trailing comment, and gates.yml's token is read-only unless a job asks for more (issue #346).

The pin itself, every non-local `uses:` by a full commit, is zizmor's `unpinned-uses` audit in pre-commit, with zizmor.yml's `hash-pin`
policy for every action (actions/* included), not a test here. The trailing
comment stays a test: zizmor's `ref-version-mismatch` is an online audit, off under `--offline`. Read as text and YAML; nothing runs.
"""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_a_pinned_action_names_its_release_in_a_trailing_comment():
    bad = []
    for wf in WORKFLOWS:
        for i, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"uses:\s*(\S+)@([0-9a-f]{40})(.*)$", line)
            if m and not re.search(r"#\s*v\d", m.group(3)):
                bad.append(f"{wf.name}:{i}")
    assert not bad, bad


def test_gates_has_a_workflow_level_read_only_token_and_only_the_changes_job_asks_for_more():
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))
    assert doc["permissions"] == {"contents": "read"}
    asking = {name: job["permissions"] for name, job in doc["jobs"].items() if "permissions" in job}
    assert asking == {"changes": {"contents": "read", "pull-requests": "read"}}
