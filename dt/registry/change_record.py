"""The model change record check (decision 0082 points 4 and 6): `python -m dt change-record`.

It reads the pull request from the GitHub event (GITHUB_EVENT_PATH). A pull request labelled `experiment` fails unless its body names an
issue (`#<n>`) and links an MLflow run (a run's URL, `.../experiments/<id>/runs/<run id>`, or `runs:/<run id>`). With no event, no pull
request in it, or no such label, it passes. Point 4's model change rule extends this check when it lands; there is never a second one.

No gate runs it yet. The pre-commit hook that will (`model-change-record`) waits for the Lead, since agents cannot edit
`.pre-commit-config.yaml`, and it must run in a workflow that sets GITHUB_EVENT_PATH. Until then it is a command run by hand.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sys
from typing import Any

LABEL = "experiment"
ISSUE = re.compile(r"(?<![\w&/])#\d+\b")
RUN = re.compile(r"runs:/[0-9a-f]{32}\b|/experiments/\d+/runs/[0-9a-f]{32}\b")


def problems(event: dict[str, Any]) -> list[str]:
    """What the pull request of a GitHub event lacks; empty when it passes."""
    pr = event.get("pull_request") or {}
    labels = {label.get("name") for label in pr.get("labels") or []}
    if LABEL not in labels:
        return []
    body = pr.get("body") or ""
    found = []
    if not ISSUE.search(body):
        found.append("names no issue: write the experiment's issue as #<n>")
    if not RUN.search(body):
        found.append(
            "links no MLflow run: give the run's URL (.../experiments/<id>/runs/<run id>) or runs:/<run id>"
        )
    return [f"a pull request labelled '{LABEL}' {p} (docs/EXPERIMENTATION.md)" for p in found]


def main(argv: list[str] | None = None) -> int:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path or not pathlib.Path(path).is_file():
        return 0
    event = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    found = problems(event)
    for p in found:
        print(p, file=sys.stderr)
    return 1 if found else 0
