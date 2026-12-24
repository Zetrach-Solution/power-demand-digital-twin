"""B5 of the public repository plan: the files with no redistribution right are out of Git, and what reads them stops clearly without them.

The third-party KML exports, the force-added area supply-demand copies and two utilities' publications are untracked and ignored, and stay
at their paths in the private data root. The one a build reads, data/matsuo_live/tepco.kml, is pinned in PRIVATE (governance/data_files.py),
and its pin is the data/MANIFEST.yaml entry for the same bytes. Each reader stops before any database call when its file is absent, and
names the file. The register's source documents (dbt/seeds/register_source_document.csv) say so on the row of each such source it lists, M1 today. No database:
the client is replaced by one that fails if it is called.
"""
import csv
import fnmatch
import pathlib
import runpy
import subprocess
import sys

import pytest
import yaml

import dt.db
import dt.db.client

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import data_files as df  # noqa: E402

OUT = ("data/matsuo_live/", "data/external/tepco_grid_kml.kml", "data/_area_jukyu/", "data/tohoku/published_hc/", "data/chubu/published/")
KML = "data/matsuo_live/tepco.kml"


def _refuse_db(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the database was called")

    monkeypatch.setattr(dt.db.client, "psql", refuse)
    monkeypatch.setattr(dt.db, "psql", refuse)


def _manifest():
    return yaml.safe_load((REPO / "data" / "MANIFEST.yaml").read_text(encoding="utf-8"))["files"]


def test_git_tracks_none_of_them_and_ignores_each_one_the_manifest_lists():
    tracked = df.tracked()
    assert not [f for f in tracked if f.startswith(OUT)]
    base, _ = df.load()
    assert not [f for f in base if f.startswith(OUT)]
    listed = sorted("data/" + rel for rel in _manifest() if ("data/" + rel).startswith(OUT))
    assert KML in listed and len(listed) > 59                  # the 59 files that left Git and their untracked siblings
    ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", "--stdin", "-z"], input="\0".join(listed).encode("utf-8"),
                             capture_output=True).stdout.decode("utf-8").split("\0")[:-1]
    assert sorted(ignored) == listed


def test_the_register_source_documents_say_which_sources_are_not_redistributed_and_git_holds_no_copy_of_them():
    with (REPO / "dbt" / "seeds" / "register_source_document.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    closed = {r["source_id"]: r["local_path"] for r in rows if r["note"].startswith("Not redistributed: ")}
    assert "M1" in closed and closed["M1"] == "data/matsuo_live/*.kml"          # the KML exports: no licence, the author asks first
    tracked = df.tracked()
    for sid, pattern in closed.items():
        assert pattern and not [f for f in tracked if fnmatch.fnmatch(f, pattern)], sid
        held = ["data/" + rel for rel in _manifest() if fnmatch.fnmatch("data/" + rel, pattern)]
        assert held, sid                                                         # the private data root holds it, fingerprinted
        assert not [f for f in held if not f.startswith(OUT)], sid               # and .gitignore names its folder (the test above)


def test_the_kml_a_build_reads_is_pinned_in_the_private_data_root_as_the_manifest_hashes_it():
    assert KML not in df.REQUIRED
    assert df.pins()[KML] == _manifest()[KML.removeprefix("data/")][1]


def test_a_checkout_without_the_kml_beside_another_private_file_fails_c16b(tmp_path, monkeypatch):
    monkeypatch.setattr(df, "PRIVATE", {KML: df.PRIVATE[KML], "data/other.csv": None})
    (tmp_path / "data").mkdir()
    assert df.judge(set(), {}, None, {}, required=(), private=df.private_state(tmp_path)) == {}       # a public clone
    (tmp_path / "data" / "other.csv").write_text("a\n", encoding="utf-8")
    assert df.judge(set(), {}, None, {}, required=(), private=df.private_state(tmp_path)) == {
        f"missing from the private data root, restore it: {df.RESTORE_COMMAND}": [KML]}


def test_the_roster_build_stops_before_any_write_without_the_kml(monkeypatch, tmp_path):
    from dt.foundation import build_canonical_roster as m
    _refuse_db(monkeypatch)
    listed = tmp_path / "list.csv"
    listed.write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(m, "PIPELINE_LIST", listed)
    monkeypatch.setattr(m, "TEPCO_KML", tmp_path / "tepco.kml")
    with pytest.raises(SystemExit) as e:
        m.main()
    assert "required input missing" in str(e.value.code) and str(tmp_path / "tepco.kml") in str(e.value.code)
    assert df.RESTORE_COMMAND in str(e.value.code) and m.RESTORE_PRIVATE == df.RESTORE_COMMAND


def test_the_chugoku_capacity_load_stops_before_any_query_without_its_kml(monkeypatch, tmp_path):
    from dt.ingest import ingest_chugoku_capacity as m
    _refuse_db(monkeypatch)
    monkeypatch.setattr(m, "KML", str(tmp_path / "chugoku.kml"))
    with pytest.raises(SystemExit) as e:
        m.main()
    assert "required input missing" in str(e.value.code) and "chugoku.kml" in str(e.value.code)
    assert df.RESTORE_COMMAND in str(e.value.code)


def test_the_area_load_stops_before_its_delete_when_a_named_file_is_absent(monkeypatch, tmp_path):
    _refuse_db(monkeypatch)
    script = REPO / "dt" / "ingest" / "ingest_area_jukyu.py"
    gone = str(tmp_path / "tepco_area-2023.csv")
    year = ["--fiscal-year", "2023"]
    for argv, said in (([str(script), *year, "tepco", gone], gone), ([str(script), *year, "tepco", gone], df.RESTORE_COMMAND),
                       ([str(script), *year, "tepco"], "lacks 2023-04")):   # no file named: the year's held months, none held
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as e:
            runpy.run_path(str(script), run_name="__main__")
        assert said in str(e.value.code)
