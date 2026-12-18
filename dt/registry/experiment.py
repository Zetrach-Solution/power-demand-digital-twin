"""`python -m dt experiment new`: an experimentation workspace, rendered by Copier from templates/experiment/ (decision 0082 points 5-6).

    .venv/bin/python -m dt experiment new --issue 1300 --slug pv-shape --hypothesis "Per-substation PV shapes cut the midday error" \
        --engine substation-load

writes experiments/1300-pv-shape/ on the experiment's branch: model.py (the variant, an MLflow model from code), run.py (one MLflow run
per variant in the experiment `experiment-<issue>`, scored by the evaluation harness), dbt_vars.yml (the sandbox schema
`sandbox_<issue>`) and a README whose sections are the experiment brief's. The brief (docs/charter/templates/experiment-brief.md) is read
here, when the workspace is rendered, and passed to Copier as data: the template holds no copy of it. The guide is
docs/EXPERIMENTATION.md. Workspaces stay on their branch; only the template, the guide and the check are on main.
"""

from __future__ import annotations

import argparse
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "templates" / "experiment"
BRIEF = ROOT / "docs" / "charter" / "templates" / "experiment-brief.md"
WORKSPACES = ROOT / "experiments"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def brief_body(text: str) -> str:
    """The brief from its first horizontal rule down: the issue's sections, without the template's own heading and preface."""
    lines = text.splitlines()
    if "---" not in lines:
        raise ValueError("the experiment brief has no horizontal rule ('---') before its sections")
    return "\n".join(lines[lines.index("---") :]).strip() + "\n"


def headings(text: str) -> list[str]:
    """The second-level headings of a Markdown text, in order."""
    return [line for line in text.splitlines() if line.startswith("## ")]


def new(
    issue: int,
    slug: str,
    hypothesis: str,
    engine: str,
    *,
    workspaces: pathlib.Path = WORKSPACES,
) -> pathlib.Path:
    """Render the workspace `<workspaces>/<issue>-<slug>/` with Copier's `run_copy`, asking nothing; returns its folder."""
    if issue <= 0:
        raise ValueError(f"issue must be a GitHub issue number, not {issue}")
    if not SLUG.fullmatch(slug):
        raise ValueError(f"slug {slug!r}: lower-case letters, digits and single hyphens only")
    if not hypothesis.strip():
        raise ValueError("the hypothesis is the brief's claim in one line; it may not be empty")
    dst = workspaces / f"{issue}-{slug}"
    if dst.exists():
        raise FileExistsError(f"{dst} exists: one workspace per experiment")
    from copier import run_copy

    data = {
        "issue": issue,
        "slug": slug,
        "hypothesis": hypothesis.strip(),
        "engine": engine,
        "brief": brief_body(BRIEF.read_text(encoding="utf-8")),
    }
    run_copy(str(TEMPLATE), str(dst), data=data, defaults=True, unsafe=False, quiet=True)
    return dst


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dt experiment")
    sub = ap.add_subparsers(dest="action", required=True)
    n = sub.add_parser("new", help="render an experimentation workspace (docs/EXPERIMENTATION.md)")
    n.add_argument("--issue", type=int, required=True, help="the experiment's GitHub issue number")
    n.add_argument("--slug", required=True, help="a short name, lower case and hyphens")
    n.add_argument("--hypothesis", required=True, help="the brief's claim in one line")
    n.add_argument("--engine", required=True, help="the model package, packages/<engine>/")
    n.add_argument("--workspaces", type=pathlib.Path, default=WORKSPACES, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    dst = new(a.issue, a.slug, a.hypothesis, a.engine, workspaces=a.workspaces)
    print(dst)
    return 0
