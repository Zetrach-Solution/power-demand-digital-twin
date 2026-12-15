"""Contract C21 and governance/provenance_archive.txt: a run made before the re-root of 2026-12-04 has its provenance in the archived history (decision 0056).

The C21 section of the runner is run here on its own, with the database query and git answered by fakes, so the rule is held without a database."""
import pathlib
import re
import shutil
import subprocess
import types

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8").replace("\r\n", "\n")
ARCHIVE = REPO / "governance" / "provenance_archive.txt"
ROOT_SHA = yaml.safe_load((REPO / "governance" / "policies" / "merge_gate.yaml").read_text(encoding="utf-8"))["live_since"]
OLD = "1d94c5218dca8cd44b0bc99d4ea331e66db61b04"
AREAS = ("chubu", "chugoku", "hokkaido", "hokuriku", "kansai", "kyushu", "okinawa", "shikoku", "tepco", "tohoku")


def _lines(path):
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def _rows(sha="1d94c52"):
    """What the run registry holds today, as far as the repository records it: the ten v5R runs of the debt ledger and the ten runs of record."""
    debt = [ln.split("@") for ln in _lines(REPO / "governance" / "provenance_debt.txt")]
    return [(rid, s, "t") for rid, s in debt] + [(f"stage2_pvaware_fy2024_{a}", sha, "t") for a in AREAS]


def _c21(tmp_path, rows, archive=None, roots=(ROOT_SHA,), present=()):
    """Run the C21 section with `rows` from the registry, `archive` as the list's text (None: no file), `roots` as this repository's root commits and
    `present` as the commits git can resolve. Returns (ok, detail)."""
    gov = tmp_path / "governance"
    gov.mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO / "governance" / "provenance_debt.txt", gov / "provenance_debt.txt")
    if archive is not None:
        (gov / "provenance_archive.txt").write_text(archive, encoding="utf-8")

    def run(argv, **_kw):
        if argv[:2] == ["git", "rev-list"]:
            return types.SimpleNamespace(returncode=0, stdout="\n".join(roots) + "\n")
        assert argv[:3] == ["git", "cat-file", "-t"], argv
        return types.SimpleNamespace(returncode=0 if any(p.startswith(argv[3]) for p in present) else 1, stdout="")

    out = []
    section = SRC[SRC.index("\n# C21 ") + 1:SRC.index("\n# C33 ")]
    exec(compile(section, "check_contracts.py", "exec"), {"q": lambda _sql: rows, "check": lambda _n, ok, d: out.append((ok, d)), "_root": tmp_path,
                                                          "_sp": types.SimpleNamespace(run=run)})
    assert len(out) == 1
    return out[0]


def test_the_runs_of_record_have_their_provenance_in_the_archived_history(tmp_path):
    ok, detail = _c21(tmp_path, _rows(), ARCHIVE.read_text(encoding="utf-8"))
    assert ok, detail
    assert "20 published, 10 without provenance" in detail and "10 at 1 commit(s) of the archived history" in detail


def test_without_the_list_the_runs_of_record_fail_as_they_did_on_the_public_repository(tmp_path):
    ok, detail = _c21(tmp_path, _rows(), archive=None)
    assert not ok and "newly published without provenance" in detail and "10 runs at ['1d94c52']" in detail


def _form_faults(lines, root=ROOT_SHA):
    """The lines of the list that are not `<40 hex> <root>`: the list's form, held here on the file and not by the runner."""
    return [ln for ln in lines if not re.fullmatch(r"[0-9a-f]{40} [0-9a-f]{40}", ln) or ln.split()[1] != root]


def test_the_list_counts_only_under_this_repositorys_root_and_only_full_shas(tmp_path):
    ok, detail = _c21(tmp_path, _rows(), f"{OLD} {'0' * 40}\n")       # the runner: a line under another root gives no run its provenance
    assert not ok and "newly published without provenance" in detail
    planted = [f"{OLD} {'0' * 40}", f"{OLD[:7]} {ROOT_SHA}", f"{OLD} {ROOT_SHA} extra"]
    assert _form_faults(planted + [f"{OLD} {ROOT_SHA}"]) == planted


def test_a_line_no_published_run_uses_is_stale(tmp_path):
    ok, detail = _c21(tmp_path, _rows(), f"{OLD} {ROOT_SHA}\n{'a' * 40} {ROOT_SHA}\n")
    assert not ok and "provenance_archive.txt is stale" in detail and "a" * 40 in detail


def test_a_run_at_a_commit_of_this_repository_needs_no_line_and_one_nowhere_still_fails(tmp_path):
    ok, detail = _c21(tmp_path / "a", _rows("0781d61a"), archive=None, present=("0781d61ac97e0147c3ab6f2116b167679818aa72",))
    assert ok and "0 at 0 commit(s)" in detail, detail
    ok, detail = _c21(tmp_path / "b", _rows() + [("stage2_new_run", "deadbee", "t")], ARCHIVE.read_text(encoding="utf-8"))
    assert not ok and "stage2_new_run@deadbee" in detail


def test_every_line_of_the_list_is_a_full_archived_commit_under_this_repositorys_root():
    lines = _lines(ARCHIVE)
    assert lines and not _form_faults(lines)
    roots = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.split()
    assert ROOT_SHA in roots
    for old in (ln.split()[0] for ln in lines):
        if subprocess.run(["git", "cat-file", "-t", old], cwd=REPO, capture_output=True, text=True).stdout.strip() == "commit":   # a host that fetched the archive
            assert subprocess.run(["git", "merge-base", "--is-ancestor", old, "HEAD"], cwd=REPO, capture_output=True).returncode == 1, old
