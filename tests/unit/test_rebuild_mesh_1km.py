"""dt/grid/rebuild_mesh_1km.py (D28): fix the doubled land-use counts and the empty total_hh, and nothing else.

Synthetic raw files only; the SQL itself is rehearsed on the labelled throwaway database, not here.
"""
import pathlib
import re
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_grid_features as tgf  # noqa: E402  (its synthetic raw-file builders)

from dt.grid import features as feat  # noqa: E402
from dt.grid import rebuild_mesh_1km as rb  # noqa: E402

pytest.importorskip("geopandas")


@pytest.fixture
def raw(tmp_path):
    dw, lu = tmp_path / "dwelling", tmp_path / "landuse"
    dw.mkdir(), lu.mkdir()
    rows = [("5339000111", "", "", "", 3, 5), ("5339000112", "", "", "", "*", 4), ("5339000121", "", "", "", 2, 2),
            ("5339000144", "", "", "", 1, 1), ("5339000211", "", "", "", 7, 9)]
    tgf._dwelling_zip(dw / "tblT001198_5339.zip", rows)
    tgf._landuse_zip(lu / "5339.zip", "53390001")
    return dw, lu


def _stored(rebuilt_lu, rebuilt_dw):
    """What the live database holds today: land use doubled, detached right, total_hh empty."""
    lu = rebuilt_lu.copy()
    for c in rb.LANDUSE_COLUMNS:
        lu[c] = lu[c] * 2
    dw = rebuilt_dw.copy()
    dw["total_hh"] = np.nan
    return lu, dw


def test_the_rebuild_gives_the_sources_own_counts_and_fills_the_total(raw):
    dw_dir, lu_dir = raw
    lu, dw = rb.rebuild_frames(dw_dir, lu_dir)
    row = lu.set_index("mesh_1km").loc["53390001"]
    assert row["n100"] == 100 and sum(row[c] for c in feat.LANDUSE_COLS) == 100          # 100 cells in a 1 km mesh, not 200
    d = dw.set_index("mesh_1km")
    assert d.loc["53390001", "detached_hh"] == 12 and d.loc["53390001", "total_hh"] == 6   # 5+4+2+1 and 3+0+2+1 ('*' read as zero)
    assert d.loc["53390002", "detached_hh"] == 9 and d.loc["53390002", "total_hh"] == 7


def test_plan_goes_ahead_only_for_exactly_the_two_found_defects(raw):
    lu, dw = rb.rebuild_frames(*raw)
    stored_lu, stored_dw = _stored(lu, dw)
    verdict = rb.plan(lu, stored_lu, dw, stored_dw)
    assert verdict["refusals"] == [] and any("median 2.0000" in n for n in verdict["notes"])


def test_plan_refuses_everything_else(raw):
    lu, dw = rb.rebuild_frames(*raw)
    stored_lu, stored_dw = _stored(lu, dw)

    def refusals(**kw):
        a, b, c, d = kw.get("rl", lu), kw.get("sl", stored_lu), kw.get("rd", dw), kw.get("sd", stored_dw)
        return rb.plan(a, b, c, d)["refusals"]

    tripled = stored_lu.assign(**{c: lu[c] * 3 for c in rb.LANDUSE_COLUMNS})
    assert any("factor of 2" in r for r in refusals(sl=tripled))
    assert any("already agree" in r for r in refusals(sl=lu))                              # already rebuilt: nothing to do
    one_off = stored_lu.copy()
    one_off.loc[0, "forest"] = one_off.loc[0, "forest"] + 1
    assert any("not exactly twice" in r for r in refusals(sl=one_off))
    assert any("key sets differ" in r for r in refusals(sl=stored_lu.iloc[1:]))
    assert any("detached_hh differs" in r for r in refusals(sd=stored_dw.assign(detached_hh=stored_dw["detached_hh"] + [1, 0])))
    assert any("key sets differ" in r for r in refusals(sd=stored_dw.iloc[1:]))
    assert any("already filled" in r for r in refusals(sd=stored_dw.assign(total_hh=[6.0, 7.0])))


def test_check_goes_ahead_refuses_and_stops_on_the_geometry(raw, tmp_path, capsys):
    dw_dir, lu_dir = raw
    lu, dw = rb.rebuild_frames(dw_dir, lu_dir)
    args = ["--check", "--dwelling-dir", str(dw_dir), "--landuse-dir", str(lu_dir)]
    assert rb.main(args, stored_loader=lambda: _stored(lu, dw)) == 0
    assert "OK: the change is exactly the doubling" in capsys.readouterr().out
    assert rb.main(args, stored_loader=lambda: (lu, dw)) == 1                              # nothing to rebuild
    assert "REFUSED" in capsys.readouterr().out
    bad = tmp_path / "bad"
    bad.mkdir()
    tgf._landuse_zip(bad / "5339.zip", "53390001", swapped=True)
    called = []
    assert rb.main(["--check", "--dwelling-dir", str(dw_dir), "--landuse-dir", str(bad)],
                   stored_loader=lambda: called.append(1) or _stored(lu, dw)) == 2 and called == []      # stopped before anything was read


class _Spy:
    def __init__(self, rc=0, out=""):
        self.scripts, self.rc, self.out = [], rc, out

    def __call__(self, script):
        self.scripts.append(script)
        return self.rc, self.out


def _apply(raw, spy, env=None, lock=None, stored=None):
    lu, dw = rb.rebuild_frames(*raw)
    return rb.main(["--apply", "--dwelling-dir", str(raw[0]), "--landuse-dir", str(raw[1])],
                   stored_loader=stored or (lambda: _stored(lu, dw)), writer=spy, lock=(lock or (lambda: None)),
                   environ={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"} if env is None else env)


def test_apply_refuses_without_the_flag_and_for_any_target_but_the_warehouse_or_a_throwaway(raw, capsys):
    spy, taken = _Spy(), []
    for env in ({}, {"ALLOW_DB_WRITE": "1"}, {"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "frozen_baseline"},
                {"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt-db", "DT_DSN": "x"},
                {"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "postgres"}):
        assert _apply(raw, spy, env=env, lock=lambda: taken.append(1)) == 3, env
    assert spy.scripts == [] and taken == []
    assert _apply(raw, spy, env={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt-db"}) == 0


@pytest.mark.parametrize("extra", [{"DT_DB_SUPERUSER": "1"}, {"DT_DB_ROLE": "pgdt_ops_ro"}, {"DT_DB_ROLE": "pgdt_projection"},
                                   {"DT_DB_ROLE": "pgdt_estimation"}])
def test_apply_refuses_the_superuser_and_any_role_but_the_ingest_login_before_the_lock(raw, extra, capsys):
    """#479 slice 3: every write is pgdt_ingest's, so --apply runs as pgdt_platform through features.py's own guard, never the superuser."""
    spy, taken = _Spy(), []
    assert _apply(raw, spy, env={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt-db", **extra}, lock=lambda: taken.append(1)) == 3
    assert spy.scripts == [] and taken == [] and "refused: " in capsys.readouterr().out
    assert _apply(raw, spy, env={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt-db", "DT_DB_ROLE": feat.WRITE_ROLE}) == 0


def test_the_guard_is_features_own_and_no_usage_line_asks_for_the_superuser():
    env = {"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt-db", "DT_DB_SUPERUSER": "1"}
    assert feat.check_write_role(env) and "DT_DB_SUPERUSER" in feat.check_write_role(env)          # a dict environment: no database
    source = pathlib.Path(rb.__file__).read_text(encoding="utf-8")
    assert "DT_DB_SUPERUSER=1" not in source and "feat.check_write_role(env)" in source
    assert "def check_write_role" not in source                                                    # reused, not copied


def test_apply_takes_the_lock_after_the_flag_and_the_target_and_before_it_reads_anything(raw):
    order = []
    lu, dw = rb.rebuild_frames(*raw)
    rc = rb.main(["--apply", "--dwelling-dir", str(raw[0]), "--landuse-dir", str(raw[1])],
                 stored_loader=lambda: order.append("read stored") or _stored(lu, dw), writer=_Spy(),
                 lock=lambda: order.append("lock"), environ={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"})
    assert rc == 0 and order == ["lock", "read stored"]


def test_apply_refuses_to_write_when_the_plan_refuses(raw, capsys):
    lu, dw = rb.rebuild_frames(*raw)
    spy = _Spy()
    assert _apply(raw, spy, stored=lambda: (lu, dw)) == 1 and spy.scripts == []
    assert "nothing was written" in capsys.readouterr().out


def test_the_script_is_one_transaction_that_writes_only_the_found_columns_and_proves_detached_is_unchanged(raw):
    spy = _Spy()
    assert _apply(raw, spy) == 0
    text = spy.scripts[0].decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "BEGIN;" and lines[-1] == "COMMIT;"
    # the checksum is taken before the updates and compared after them
    assert text.index("CREATE TEMP TABLE _before") < text.index("UPDATE public_data.landuse_mesh_1km") < text.index("detached_hh changed")
    # exactly twice, and unfilled, are checked in SQL before anything is written
    assert text.index("not exactly twice the rebuilt values") < text.index("UPDATE public_data.landuse_mesh_1km")
    # the comparison itself, not only its message: a text test cannot run the SQL, so it pins the condition
    assert "IF a_h IS DISTINCT FROM b.h OR a_n <> b.n THEN" in text and "RAISE EXCEPTION 'rebuild: detached_hh changed" in text
    assert text.index("total_hh is already filled") < text.index("UPDATE public_data.census_dwelling_mesh_1km")
    updates = re.findall(r"UPDATE ([a-z_\.0-9]+) \w+ SET ([^;]*?) FROM", text)
    assert [u[0] for u in updates] == ["public_data.landuse_mesh_1km", "public_data.census_dwelling_mesh_1km"]
    assert updates[1][1] == "total_hh = s.total_hh" and "detached_hh" not in updates[1][1]
    assert set(re.findall(r"(\w+) = s\.\1", updates[0][1])) == set(rb.LANDUSE_COLUMNS)
    for banned in (r"TRUNCATE", r"DROP (TABLE|SCHEMA|VIEW|INDEX)", r"DELETE FROM", r"ALTER TABLE", r"CREATE TABLE (?!_)", r"CREATE TEMP TABLE (?!_)"):
        assert not re.search(banned, text), banned                       # only temporary _tables are created; ON COMMIT DROP is theirs
    assert "INSERT INTO metadata.table_catalog" in text and "INSERT INTO canonical.correction_log" in text
    assert "'reference'" in text and "COUNTS ARE EXACTLY DOUBLED" not in text      # the warning goes, the history stays


def test_the_csv_blocks_are_integers_and_a_missing_value_is_an_empty_field(raw):
    lu, dw = rb.rebuild_frames(*raw)
    dw.loc[0, "total_hh"] = np.nan
    rb_lu, rb_dw = lu, dw
    script = rb.apply_script(rb_lu, rb_dw).decode("utf-8")
    block = script.split("COPY _dw (mesh_1km, total_hh) FROM STDIN WITH (FORMAT csv);\n", 1)[1].split("\n\\.", 1)[0].splitlines()
    assert block == ["53390001,", "53390002,7"]
    lu_block = script.split("FROM STDIN WITH (FORMAT csv);\n", 1)[1].split("\n\\.", 1)[0].splitlines()
    assert lu_block[0].startswith("53390001,100,") and "." not in lu_block[0]


def test_a_failed_rebuild_is_reported_as_nothing_written(raw, capsys):
    spy = _Spy(rc=3, out="ERROR: rebuild: detached_hh changed (checksum a before, b after)")
    assert _apply(raw, spy) == 1
    out = capsys.readouterr().out
    assert "FAILED, nothing was written" in out and "detached_hh changed" in out and "REBUILT" not in out


def test_mode_is_required():
    with pytest.raises(SystemExit):
        rb.main([])


def test_both_tools_start_when_run_as_scripts_from_another_directory(tmp_path):
    # The unit tests import these modules; a window runs them as `python dt/grid/<tool>.py`, where the repository root is
    # not on sys.path. The first rehearsal on the throwaway found the rebuild tool failing at its imports (nothing written).
    import subprocess
    repo = pathlib.Path(__file__).resolve().parents[2]
    for tool in ("dt/grid/rebuild_mesh_1km.py", "dt/grid/features.py"):
        p = subprocess.run([sys.executable, str(repo / tool), "--help"], cwd=tmp_path, capture_output=True, timeout=120)
        assert p.returncode == 0 and b"--check" in p.stdout and b"--apply" in p.stdout, (tool, p.stderr.decode("utf-8", "replace")[-400:])
