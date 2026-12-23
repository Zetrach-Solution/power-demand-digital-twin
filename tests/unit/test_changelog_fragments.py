"""Changelog fragments (decision 0072, issue #772): each product's towncrier configuration, its fragments, and the release entry its template
renders. The entry's heading must be one conf/deploy/promote.py accepts, and C42's fixed sentence must come out once, byte for byte as the
newest released data-platform entry carries it. Every assertion on the entry is on the output of the real `towncrier build --draft`
(26.9.0, requirements_lock.txt), one run per product over a copy of changelog.d/. A stray file in a fragments folder is towncrier's own
refusal: each configuration ignores only towncrier.toml, so that build fails on any other file that is not a fragment."""
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PRODUCTS = ("data-platform", "grid")
TEMPLATE = ROOT / "changelog.d" / "release_entry.md.j2"
MARKER = "<!-- towncrier release notes start -->"
KEEP_A_CHANGELOG = ["added", "changed", "deprecated", "removed", "fixed", "security"]

_spec = importlib.util.spec_from_file_location("promote_for_fragments", ROOT / "conf" / "deploy" / "promote.py")
promote = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(promote)


def _config(product):
    return tomllib.loads((ROOT / "changelog.d" / product / "towncrier.toml").read_text(encoding="utf-8"))["tool"]["towncrier"]


def _released_sentence():
    """C42's fixed sentence as the newest released entry of docs/changelog/data-platform.md carries it."""
    text = (ROOT / "docs" / "changelog" / "data-platform.md").read_text(encoding="utf-8")
    newest = re.split(r"^## \[data-platform-[0-9.]+\]", text, flags=re.M)[1]
    newest = re.split(r"^## \[", newest, flags=re.M)[0]
    lines = [line for line in newest.splitlines() if line.startswith("The mesh-to-substation allocation is unchanged")]
    assert len(lines) == 1, "the newest released data-platform entry carries the fixed sentence once"
    return lines[0]


@pytest.mark.parametrize("product", PRODUCTS)
def test_each_product_has_its_configuration(product):
    cfg = _config(product)
    assert cfg["name"] == product
    assert (ROOT / "changelog.d" / product / cfg["directory"]).resolve() == (ROOT / "changelog.d" / product).resolve()
    assert (ROOT / "changelog.d" / product / cfg["filename"]).resolve() == (ROOT / "docs" / "changelog" / f"{product}.md").resolve()
    assert (ROOT / "changelog.d" / product / cfg["template"]).resolve() == TEMPLATE.resolve()
    assert cfg["start_string"] == MARKER + "\n"
    assert cfg["title_format"] == f"## [{product}-{{version}}] - {{project_date}}"
    assert cfg["issue_format"] == "#{issue}"
    assert [t["directory"] for t in cfg["type"]] == KEEP_A_CHANGELOG
    assert [t["name"] for t in cfg["type"]] == [k.capitalize() for k in KEEP_A_CHANGELOG]
    assert all(t["showcontent"] is True for t in cfg["type"])
    assert cfg["ignore"] == ["towncrier.toml"], "towncrier refuses every other file that is not a fragment"


@pytest.mark.parametrize("product", PRODUCTS)
def test_unreleased_holds_only_the_pointer_and_the_marker(product):
    text = (ROOT / "docs" / "changelog" / f"{product}.md").read_text(encoding="utf-8")
    unreleased = re.split(r"^## \[", text.split("## [Unreleased]\n", 1)[1], flags=re.M)[0]
    pointer = (f"Pending changes are fragments in changelog.d/{product}/; see them with towncrier build --draft --version next "
               f"--config changelog.d/{product}/towncrier.toml.")
    assert [line for line in unreleased.splitlines() if line.strip()] == [pointer, MARKER]


def test_the_fixed_sentence_in_the_template_is_the_released_one_byte_for_byte():
    assert TEMPLATE.read_text(encoding="utf-8").splitlines().count(_released_sentence()) == 1


@pytest.mark.parametrize("product", PRODUCTS)
def test_towncrier_build_draft_over_a_copy_with_planted_fragments(product, tmp_path):
    shutil.copytree(ROOT / "changelog.d", tmp_path / "changelog.d")
    (tmp_path / "docs" / "changelog").mkdir(parents=True)
    shutil.copy(ROOT / "docs" / "changelog" / f"{product}.md", tmp_path / "docs" / "changelog" / f"{product}.md")
    folder = tmp_path / "changelog.d" / product
    (folder / "9998.added.md").write_text("**A planted change** (#9998).\nIts second line.\n", encoding="utf-8")
    (folder / "9999.fixed.md").write_text("**A planted fix** (#9999).\n", encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "towncrier", "build", "--draft", "--config", str(folder / "towncrier.toml"),
                          "--version", "9.9.9", "--date", "2026-12-31"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    out = run.stdout
    assert promote.changelog_has_entry(out, f"{product}-9.9.9"), out
    assert promote.changelog_releases(out) == [f"{product}-9.9.9"], out
    assert out.count(_released_sentence()) == 1, out
    assert out.splitlines()[1] == "", "a blank line under the heading, as in the released entries"
    assert "\n- **A planted change** (#9998).\n  Its second line.\n" in out, out
    assert out.count("**A planted fix** (#9999).") == 1, out
    assert out.index("<summary:") < out.index(_released_sentence()) < out.index("### Added") < out.index("### Fixed"), out
    baseline = [line for line in out.splitlines() if line.startswith("<characterization baseline:")]
    assert len(baseline) == (product == "data-platform"), "a data-platform release names its baseline run (decision 0082 point 1)"
    for fragment in sorted(ROOT.joinpath("changelog.d", product).glob("*.md")):
        lead = fragment.read_text(encoding="utf-8").splitlines()[0]
        assert out.count(lead) == 1, f"{fragment.name} is listed once"
