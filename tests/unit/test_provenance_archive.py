"""Contract C21, the repository half: the commit of every published run is in this repository, in the archived history, or on the debt ledger (#492).

The warehouse half is the dbt test dbt/tests/contracts/c21_published_runs_are_the_committed_list_at_a_commit.sql: it holds the published runs of the run
register, read through canonical.v_published_run_commit (migrate_086), equal to the committed list in dbt/dbt_project.yml (var c21_published_run_commits).
This file proves that each commit of that list is somewhere we hold:
  * a commit of this repository (`git cat-file -e <sha>^{commit}`; the unit job checks out the whole history);
  * a commit of the archived history from before the re-root of 2026-12-04 (decision 0056), listed in governance/provenance_archive.txt with this
    repository's root, which superseded it;
  * or a run on the debt ledger governance/provenance_debt.txt, whose code exists nowhere (the ten v5R runs): a run may leave the ledger, never join it.
A ledger line or an archive line that no published run needs is stale and fails, so neither list outlives what it excuses. `problems` is the rule; the
planted faults show that it bites, and the C21 test runs it on the real files and this checkout's history.
"""
import pathlib
import re
import subprocess

import jinja2
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
ARCHIVE = REPO / "governance" / "provenance_archive.txt"
DEBT = REPO / "governance" / "provenance_debt.txt"
DBT_TEST = REPO / "dbt" / "tests" / "contracts" / "c21_published_runs_are_the_committed_list_at_a_commit.sql"
PUBLISHED = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["c21_published_run_commits"]
ROOT_SHA = yaml.safe_load((REPO / "governance" / "policies" / "merge_gate.yaml").read_text(encoding="utf-8"))["live_since"]
OLD = "1d94c5218dca8cd44b0bc99d4ea331e66db61b04"
AREAS = ("chubu", "chugoku", "hokkaido", "hokuriku", "kansai", "kyushu", "okinawa", "shikoku", "tepco", "tohoku")


def _lines(path):
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def _archive(text):
    return dict(ln.split()[:2] for ln in text.splitlines() if ln.strip() and not ln.startswith("#"))


def problems(published, archive, debt, roots, resolves):
    """What C21 finds wrong with `published` ({run_id: commit}) given the archive list ({archived commit: root}), the debt ledger ({"run@commit"}), this
    repository's root commits and `resolves` (does git hold the commit). Empty when every run's code is held or written down as a debt."""
    def archived(sha):
        return len(sha) >= 7 and any(o.startswith(sha) and r in roots for o, r in archive.items())

    orphans = {f"{rid}@{sha}" for rid, sha in published.items() if not archived(sha) and not resolves(sha)}
    used = {o for o in archive for sha in published.values() if archived(sha) and o.startswith(sha)}
    out = []
    if orphans - debt:
        out.append(f"newly published without provenance: {sorted(orphans - debt)}")
    if debt - orphans:
        out.append(f"the debt ledger is stale (published no longer, or its commit is held now): {sorted(debt - orphans)}")
    if set(archive) - used:
        out.append(f"provenance_archive.txt is stale (no published run at): {sorted(set(archive) - used)}")
    return out


def _git_resolves(sha):
    return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=REPO, capture_output=True).returncode == 0


def _roots():
    return set(subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.split())


def _runs(sha="1d94c52"):
    """The published runs as the repository records them: the ten v5R runs of the debt ledger and the ten runs of record at `sha`."""
    return {**{rid: s for rid, s in (ln.split("@") for ln in _lines(DEBT))}, **{f"stage2_pvaware_fy2024_{a}": sha for a in AREAS}}


def _judge(runs, archive_text=None, roots=(ROOT_SHA,), present=()):
    return problems(runs, _archive(archive_text or ""), set(_lines(DEBT)), set(roots), lambda sha: any(p.startswith(sha) for p in present))


# --- C21 on the real files and this checkout ---------------------------------------------------------------------------------------------------

def test_c21_every_published_runs_commit_is_in_this_repository_the_archived_history_or_the_debt_ledger():
    roots = _roots()
    assert ROOT_SHA in roots, f"this checkout does not reach the repository's root {ROOT_SHA}: a shallow clone cannot judge C21 (fetch the whole history)"
    assert problems(PUBLISHED, _archive(ARCHIVE.read_text(encoding="utf-8")), set(_lines(DEBT)), roots, _git_resolves) == []


def test_the_committed_list_is_run_ids_and_commit_names_the_dbt_test_can_quote():
    assert PUBLISHED and all(isinstance(rid, str) and isinstance(sha, str) for rid, sha in PUBLISHED.items())   # a YAML number would be a commit lost
    assert [rid for rid in PUBLISHED if not re.fullmatch(r"[a-z0-9_]+", rid)] == []
    assert [sha for sha in PUBLISHED.values() if not re.fullmatch(r"[0-9a-f]{7,40}", sha)] == []                 # the dbt test's own pattern


def test_the_debt_ledger_lines_are_runs_at_a_commit():
    assert [ln for ln in _lines(DEBT) if not re.fullmatch(r"[a-z0-9_]+@[0-9a-f]{7,40}", ln)] == []


# --- the rule bites ----------------------------------------------------------------------------------------------------------------------------

def test_the_runs_of_record_have_their_provenance_in_the_archived_history():
    assert _judge(_runs(), ARCHIVE.read_text(encoding="utf-8")) == []


def test_without_the_archive_list_the_runs_of_record_fail_as_they_did_on_the_public_repository():
    (found,) = _judge(_runs())
    assert found.startswith("newly published without provenance") and "stage2_pvaware_fy2024_tepco@1d94c52" in found


def test_an_archive_line_counts_only_under_this_repositorys_root():
    orphans, stale = _judge(_runs(), f"{OLD} {'0' * 40}\n")
    assert orphans.startswith("newly published without provenance") and "provenance_archive.txt is stale" in stale   # and the line excuses nothing


def test_an_archive_line_no_published_run_uses_is_stale():
    (found,) = _judge(_runs(), f"{OLD} {ROOT_SHA}\n{'a' * 40} {ROOT_SHA}\n")
    assert "provenance_archive.txt is stale" in found and "a" * 40 in found


def test_a_run_at_a_commit_of_this_repository_needs_no_line_and_one_nowhere_still_fails():
    assert _judge(_runs("0781d61a"), present=("0781d61ac97e0147c3ab6f2116b167679818aa72",)) == []
    (found,) = _judge({**_runs(), "stage2_new_run": "deadbee"}, ARCHIVE.read_text(encoding="utf-8"))
    assert found.startswith("newly published without provenance") and "stage2_new_run@deadbee" in found


def test_a_debt_line_that_no_longer_excuses_a_run_is_stale():
    runs = _runs()
    runs.pop("v5r_reconciled_fy2024_chubu")                                                        # withdrawn: its ledger line must go
    (found,) = _judge(runs, ARCHIVE.read_text(encoding="utf-8"))
    assert "the debt ledger is stale" in found and "v5r_reconciled_fy2024_chubu@f3e30fb" in found
    (found,) = _judge(_runs(), ARCHIVE.read_text(encoding="utf-8"), present=("f3e30fb" + "0" * 33,))    # its code found: the ledger shrinks
    assert "the debt ledger is stale" in found


def _form_faults(lines, root=ROOT_SHA):
    """The lines of the archive list that are not `<40 hex> <root>`: the list's form, held here on the file."""
    return [ln for ln in lines if not re.fullmatch(r"[0-9a-f]{40} [0-9a-f]{40}", ln) or ln.split()[1] != root]


def test_the_archive_list_form_is_full_shas_under_this_repositorys_root():
    planted = [f"{OLD} {'0' * 40}", f"{OLD[:7]} {ROOT_SHA}", f"{OLD} {ROOT_SHA} extra"]
    assert _form_faults(planted + [f"{OLD} {ROOT_SHA}"]) == planted


def test_every_line_of_the_archive_list_is_a_full_archived_commit_under_this_repositorys_root():
    lines = _lines(ARCHIVE)
    assert lines and not _form_faults(lines)
    assert ROOT_SHA in _roots()
    for old in (ln.split()[0] for ln in lines):
        if subprocess.run(["git", "cat-file", "-t", old], cwd=REPO, capture_output=True, text=True).stdout.strip() == "commit":   # a host that fetched the archive
            assert subprocess.run(["git", "merge-base", "--is-ancestor", old, "HEAD"], cwd=REPO, capture_output=True).returncode == 1, old


# --- the warehouse half's shape ----------------------------------------------------------------------------------------------------------------

def _render(published):
    return jinja2.Environment().from_string(DBT_TEST.read_text(encoding="utf-8")).render(
        var=lambda key: {"c21_published_run_commits": published}[key], source=lambda s, t: f"canonical.{t}")


def test_the_dbt_test_reads_the_view_and_the_committed_list_and_never_the_register():
    code = re.sub(r"--[^\n]*", "", DBT_TEST.read_text(encoding="utf-8"))
    assert code.count("{{ source('canonical_provenance', 'v_published_run_commit') }}") == 1
    assert code.count("var('c21_published_run_commits')") == 1
    assert "estimation_run" not in code and "is_published" not in code                         # the view's filter is the published runs
    assert "coalesce(git_commit !~ '^[0-9a-f]{7,40}$', true) as not_a_commit" in code             # a NULL commit is a violation, not unknown


def test_the_dbt_test_renders_one_committed_row_per_run_and_compares_both_ways():
    sql = _render({"run_a": "1d94c52", "run_b": "f3e30fb"})
    assert re.search(r"committed \(run_id, git_commit\) as \(\s*values\s*\('run_a', '1d94c52'\),\s*\('run_b', 'f3e30fb'\)\s*\)", sql), sql
    assert "a published run is not on the committed list at its commit" in sql and "a run of the committed list is not published at its commit" in sql
    assert re.search(r"from published\s+having count\(\*\) = 0\s*$", sql)
    assert "canonical.v_published_run_commit" in _render(PUBLISHED)


def test_the_dbt_tests_self_test_covers_each_case_with_its_expected_count():
    code = re.sub(r"--[^\n]*", "", DBT_TEST.read_text(encoding="utf-8"))
    rows = dict(re.findall(r"\('([a-z ]+)', 'r', (null::text|'[0-9a-zA-Z]+')\)", code))
    assert rows == {"null commit": "null::text", "not hex": "'g1d94c5'", "too short": "'1d94c5'", "upper case": "'1D94C52'", "too long": f"'{OLD}a'",
                    "abbreviated": "'1d94c52'", "full": f"'{OLD}'"}
    assert ("values ('null commit', 1), ('not hex', 1), ('too short', 1), ('upper case', 1), ('too long', 1), ('abbreviated', 0), ('full', 0)") in code
    assert "left join judged j on j.test_case = e.test_case" in code and "where found <> expected" in code   # a case with no row still fails
    assert "from self_test_rows\n    union all\n" in code                                                       # the live rows go through the same predicate


def test_the_contract_left_the_runner():
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert not re.search(r"^# C21\b", runner, re.M) and "C21" not in runner and "git_commit" not in runner
    assert "c21_published_runs_are_the_committed_list_at_a_commit.sql" in (REPO / "dbt" / "tests" / "contracts" / "README.md").read_text(encoding="utf-8")
