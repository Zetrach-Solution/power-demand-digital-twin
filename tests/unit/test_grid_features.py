"""dt/grid/features.py on synthetic raw files: the re-sum check and the hard stop on the 100 m order."""
import pathlib
import zipfile

import numpy as np
import pandas as pd
import pytest

from dt.grid import aggregate as agg
from dt.grid import features as gf
from dt.grid import jis_mesh

gpd = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")


def _dwelling_zip(path, rows):
    """An e-Stat style 250 m file: two header rows, then KEY_CODE and the household columns (cp932)."""
    lines = ["KEY_CODE,HTKSYORI,HTKSAKI,GASSAN,T001198001,T001198002",
             ",,,,　　住宅に住む一般世帯数,　一戸建世帯数"]  # cjk-ok: data
    lines += [",".join(map(str, r)) for r in rows]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("tblT001198Q0001.txt", "\r\n".join(lines).encode("cp932"))


def _landuse_zip(path, mesh8, swapped=False, rows=range(10), cols=range(10), lu_of=lambda r, c: "0700" if (r + c) % 3 == 0 else "0500"):
    """A KSJ L03-b style shapefile of the 100 m cells of one 1 km mesh. `swapped` writes the polygons with row and column exchanged."""
    lat_min, lat_max, lon_min, lon_max = jis_mesh.mesh_bounds(mesh8)
    dlat, dlon = (lat_max - lat_min) / 10, (lon_max - lon_min) / 10
    recs = []
    for r in rows:
        for c in cols:
            rr, cc = (c, r) if swapped else (r, c)
            recs.append({"mesh": f"{mesh8}{r}{c}", "lu": lu_of(r, c),
                         "geometry": shapely_geometry.box(lon_min + cc * dlon, lat_min + rr * dlat, lon_min + (cc + 1) * dlon, lat_min + (rr + 1) * dlat)})
    g = gpd.GeoDataFrame(recs, crs="EPSG:4612")
    import tempfile
    with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(path, "w") as zf:
        g.to_file(pathlib.Path(d) / "L03-b-16_x.shp")
        for p in pathlib.Path(d).iterdir():
            zf.write(p, p.name)


def _stored_landuse(mesh8, rows=range(10), cols=range(10), lu_of=lambda r, c: "0700" if (r + c) % 3 == 0 else "0500"):
    n_b = sum(lu_of(r, c) == "0700" for r in rows for c in cols)
    n = len(list(rows)) * len(list(cols))
    return pd.DataFrame({"mesh_1km": [mesh8], "n100": [float(n)], **{c: [0.0] for c in gf.LANDUSE_COLS}}).assign(building=float(n_b), forest=float(n - n_b))


@pytest.fixture
def raw(tmp_path):
    dw, lu = tmp_path / "dwelling", tmp_path / "landuse"
    dw.mkdir(), lu.mkdir()
    # two 1 km meshes; the 250 m codes are 8 digits + half digit + quarter digit; one field is suppressed
    # columns: KEY_CODE, HTKSYORI, HTKSAKI, GASSAN, T001198001 (households, total), T001198002 (households in detached houses)
    rows = [("5339000111", "", "", "", 3, 5), ("5339000112", "", "", "", "*", 4), ("5339000121", "", "", "", 2, 2),
            ("5339000144", "", "", "", 1, 1), ("5339000211", "", "", "", 7, 9)]
    _dwelling_zip(dw / "tblT001198_5339.zip", rows)
    _landuse_zip(lu / "5339.zip", "53390001")
    stored_dw = pd.DataFrame({"mesh_1km": ["53390001", "53390002"], "total_hh": [3.0 + 0 + 2 + 1, 7.0], "detached_hh": [5.0 + 4 + 2 + 1, 9.0]})
    # the file's column order is (total, detached): T001198001 = total, T001198002 = detached
    return dw, lu, stored_dw, _stored_landuse("53390001")


def _loader(stored_dw, stored_lu):
    return lambda table, cols: (stored_dw if table.startswith("census_dwelling") else stored_lu)[["mesh_1km", *cols]]


def test_the_dwelling_file_is_read_as_the_original_ingest_read_it(raw):
    dw, _, _, _ = raw
    fine = gf.read_dwelling_zip((dw / "tblT001198_5339.zip").read_bytes())
    assert fine["code"].tolist() == ["5339000111", "5339000112", "5339000121", "5339000144", "5339000211"]
    assert fine["total_hh"].tolist() == [3, 0, 2, 1, 7] and fine["detached_hh"].tolist() == [5, 4, 2, 1, 9]
    assert fine["n_suppressed"].tolist() == [0, 1, 0, 0, 0]               # '*' reads as zero and is counted


def test_a_dwelling_file_without_the_households_total_is_refused_loudly(tmp_path):
    CRLF, SPACE = chr(13) + chr(10), chr(0x3000)
    # the original ingest looked for the header 世帯総数, which the real files do not have, and quietly wrote NULL for the total; cjk-ok: data
    with zipfile.ZipFile(tmp_path / "t.zip", "w") as zf:
        zf.writestr("t.txt", ("KEY_CODE,A,B" + CRLF + "," + SPACE + "世帯総数," + SPACE + "一戸建世帯数" + CRLF + "5339000111,5,3" + CRLF).encode("cp932"))  # cjk-ok: data
    with pytest.raises(ValueError, match="住宅に住む一般世帯数"):  # cjk-ok: data
        gf.read_dwelling_zip((tmp_path / "t.zip").read_bytes())


def test_a_dwelling_file_without_the_column_is_refused_loudly(tmp_path):
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as zf:
        zf.writestr("t.txt", "KEY_CODE,A\r\n,他の列\r\n5339000111,1\r\n".encode("cp932"))  # cjk-ok: data
    with pytest.raises(ValueError, match="一戸建世帯数"):  # cjk-ok: data
        gf.read_dwelling_zip((tmp_path / "x.zip").read_bytes())


def test_the_500m_cells_resum_to_the_stored_1km_tables(raw, capsys):
    dw, lu, stored_dw, stored_lu = raw
    rc = gf.main(["--check", "--dwelling-dir", str(dw), "--landuse-dir", str(lu)], stored_loader=_loader(stored_dw, stored_lu))
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "100 cells checked, 0 mismatched" in out and "1 suppressed fields read as zero" in out and "ALL PASSED" in out


def test_a_swapped_100m_order_is_a_hard_stop_before_anything_is_compared(raw, tmp_path, capsys):
    dw, lu, stored_dw, stored_lu = raw
    bad = tmp_path / "bad"
    bad.mkdir()
    _landuse_zip(bad / "5339.zip", "53390001", swapped=True)
    rc = gf.main(["--check", "--dwelling-dir", str(dw), "--landuse-dir", str(bad)], stored_loader=_loader(stored_dw, stored_lu))
    out = capsys.readouterr().out
    assert rc == 2 and "STOP" in out and "90 would agree if row and column were the other way" in out
    assert "== 2." not in out                                             # nothing was compared
    # the 1 km re-sum alone would have passed: the swap leaves every 1 km total unchanged
    cells = gf.fold_landuse(gf.landuse_cells(next(iter(_unzip(bad / "5339.zip", tmp_path / "u")))))
    assert gf.resum_and_compare(cells, stored_lu, ["n100", *gf.LANDUSE_COLS]) == ([], [], [])


def _unzip(zip_path, to):
    to.mkdir(exist_ok=True)
    zipfile.ZipFile(zip_path).extractall(to)
    return sorted(to.glob("*.shp"))


def test_a_stored_value_that_differs_or_a_cell_on_one_side_only_fails(raw, capsys):
    dw, lu, stored_dw, stored_lu = raw
    rc = gf.main(["--check", "--dwelling-dir", str(dw), "--landuse-dir", str(lu)],
                 stored_loader=_loader(stored_dw.assign(detached_hh=stored_dw["detached_hh"] + [1, 0]), stored_lu))
    assert rc == 1 and "differing 1" in capsys.readouterr().out
    extra = pd.concat([stored_lu, stored_lu.assign(mesh_1km="53390009")], ignore_index=True)
    rc = gf.main(["--check", "--dwelling-dir", str(dw), "--landuse-dir", str(lu)], stored_loader=_loader(stored_dw, extra))
    assert rc == 1 and "only stored 1" in capsys.readouterr().out


def test_a_check_that_examines_nothing_does_not_pass(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    with zipfile.ZipFile(empty / "x.zip", "w") as zf:
        zf.writestr("README.txt", "no shapefile here")
    rc = gf.main(["--check", "--dwelling-dir", str(empty), "--landuse-dir", str(empty)], stored_loader=lambda t, c: None)
    assert rc == 2 and "examining nothing" in capsys.readouterr().out


def test_cells_of_the_wrong_size_stop_the_run(tmp_path, capsys):
    lu = tmp_path / "lu"
    lu.mkdir()
    lat_min, lat_max, lon_min, lon_max = jis_mesh.mesh_bounds("53390001")
    # 250 m style cells (5 by 5 of them) under 100 m codes: centres disagree and the size is wrong
    recs = [{"mesh": f"53390001{r}{c}", "lu": "0700",
             "geometry": shapely_geometry.box(lon_min + c * 0.0025, lat_min + r * 0.0016, lon_min + (c + 1) * 0.0025, lat_min + (r + 1) * 0.0016)}
            for r in range(5) for c in range(5)]
    import tempfile
    with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(lu / "a.zip", "w") as zf:
        gpd.GeoDataFrame(recs, crs="EPSG:4612").to_file(pathlib.Path(d) / "a.shp")
        for p in pathlib.Path(d).iterdir():
            zf.write(p, p.name)
    rc = gf.main(["--check", "--landuse-dir", str(lu), "--dwelling-dir", str(lu)], stored_loader=lambda t, c: None)
    assert rc == 2 and "STOP" in capsys.readouterr().out


def test_a_mode_is_required_and_the_two_cannot_be_combined():
    for argv in ([], ["--check", "--apply"]):
        with pytest.raises(SystemExit):
            gf.main(argv, stored_loader=lambda t, c: None)


def test_pick_files_spreads_and_keeps_the_ends():
    names = [f"f{i:03d}" for i in range(100)]
    picked = gf.pick_files(names, 8)
    assert len(picked) == 8 and picked[0] == "f000" and picked[-1] == "f099"
    assert gf.pick_files(names, None) == names and gf.pick_files(names[:3], 8) == names[:3]


def test_a_table_that_is_exactly_twice_its_source_is_reported_as_a_uniform_factor(raw, capsys):
    dw, lu, stored_dw, stored_lu = raw
    doubled = stored_lu.assign(**{c: stored_lu[c] * 2 for c in ["n100", *gf.LANDUSE_COLS]})
    rc = gf.main(["--check", "--dwelling-dir", str(dw), "--landuse-dir", str(lu), "--only", "landuse"], stored_loader=_loader(stored_dw, doubled))
    out = capsys.readouterr().out
    assert rc == 1 and "median 2.0000" in out and "a uniform factor" in out
    assert "dwelling:" not in out                                         # --only skips the other product, not the geometry stop
    assert "100 cells checked" in out


def test_ratio_summary_names_a_scatter_differently():
    new = pd.DataFrame({"k": ["a", "b", "c"], "v": [10.0, 10.0, 10.0]})
    old = pd.DataFrame({"k": ["a", "b", "c"], "v": [20.0, 20.0, 31.0]})
    rs = agg.ratio_summary(new, old, "k", ["v"])
    assert rs["pairs"] == 3 and rs["min"] == 2.0 and rs["max"] == 3.1 and rs["exactly_median"] == 2
    assert agg.ratio_summary(new, new, "k", ["v"]) is None


# ---- --apply: the loader's refusals, its order, and the script it sends -----------------------------------------

def _registry():
    return [f"53390001{d}" for d in "1234"] + ["533900031"]       # the four halves of one mesh, and one with no PV data


def _sources():
    census = pd.DataFrame({"mesh_1km": ["53390001", "53390009"], "population": [400.0, 7.0], "households": [160.0, 3.0]})
    climate = pd.DataFrame({"mesh_1km": ["53390001"], "solar_annual_mj": [4500.0], "temp_annual_c": [15.5], "temp_aug_c": [27.0],
                            "temp_jan_c": [4.0], "snow_max_cm": [np.nan]})
    return census, climate


class _Spy:
    def __init__(self, rc=0, out=""):
        self.scripts, self.rc, self.out = [], rc, out

    def __call__(self, script):
        self.scripts.append(script)
        return self.rc, self.out


def _apply(raw, spy, env=None, lock=None, registry=_registry, extra=()):
    dw, lu, _, _ = raw
    return gf.main(["--apply", "--dwelling-dir", str(dw), "--landuse-dir", str(lu), *extra], registry_loader=registry,
                   source_loader=_sources, writer=spy, lock=(lock or (lambda: None)),
                   environ={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"} if env is None else env)


def test_apply_refuses_without_allow_db_write_and_writes_nothing(raw, capsys):
    spy = _Spy()
    for env in ({}, {"ALLOW_DB_WRITE": "0"}, {"ALLOW_DB_WRITE": "true"}):
        assert _apply(raw, spy, env=env) == 3
    assert spy.scripts == [] and "ALLOW_DB_WRITE=1" in capsys.readouterr().out


def test_apply_takes_the_database_lock_and_only_after_the_flag_and_a_named_target(raw):
    taken = []
    assert _apply(raw, _Spy(), env={}, lock=lambda: taken.append("lock")) == 3 and taken == []   # refused before the lock
    assert _apply(raw, _Spy(), env={"ALLOW_DB_WRITE": "1"}, lock=lambda: taken.append("lock")) == 3 and taken == []
    assert _apply(raw, _Spy(), lock=lambda: taken.append("lock")) == 0 and taken == ["lock"]


def test_apply_refuses_an_unnamed_target_and_prints_the_one_it_has(raw, capsys):
    spy = _Spy()
    assert _apply(raw, spy, env={"ALLOW_DB_WRITE": "1"}) == 3 and spy.scripts == []
    assert "name the target" in capsys.readouterr().out
    assert _apply(raw, spy) == 0 and "target database container: pgdt_grid" in capsys.readouterr().out


def test_the_loader_writes_only_to_the_warehouse_or_a_pgdt_throwaway_never_a_dsn(raw, capsys):
    from dt.db import retired_names

    spy, taken = _Spy(), []
    base = {"ALLOW_DB_WRITE": "1"}
    refused = [
        {**base, "DT_DB_CONTAINER": "other_db"},
        {**base, "DT_DB_CONTAINER": "Other_Db"},
        {**base, "DT_DB_CONTAINER": "pgdt-db", "DT_DSN": "postgresql://postgres@localhost:5432/lab_database"},
        {**base, "DT_DB_CONTAINER": "pgdt_grid", "DT_DSN": "x"},
        {**base, "DT_DB_CONTAINER": "postgres"},
        {**base, "DT_DB_CONTAINER": "pgdt-dbx"},
        {**base, "DT_DB_CONTAINER": "pgdt-dbx"},
        {**base, "DT_DB_CONTAINER": "pgdt_UPPER"},
        {**base, "DT_DB_CONTAINER": "pgdt_grid; drop"},
        {**base, "DT_DB_CONTAINER": ""},
    ]
    for env in refused:
        assert _apply(raw, spy, env=env, lock=lambda: taken.append("lock")) == 3, env
    assert spy.scripts == [] and taken == []                              # refused before the lock, before any read
    for ok in ("pgdt-db", "pgdt-db", "pgdt_grid", "pgdt_rehearsal_w1"):        # the warehouse by its pgdt name or the name it carries today
        assert _apply(raw, spy, env={**base, "DT_DB_CONTAINER": ok}, lock=lambda: None) == 0, ok
    out = capsys.readouterr().out
    assert "DT_DSN is set" in out and f"neither the warehouse container ({retired_names.live('pgdt-db')}) nor a pgdt_ throwaway" in out    # the live name until B6


def test_the_loader_writes_as_the_ingest_login_never_the_superuser_or_another_role(raw, capsys):
    # migrate_202612152200: pgdt_ingest holds INSERT and TRUNCATE on the five tables, and pgdt_platform, dt/db's default, uses them (decision 0065)
    spy, taken = _Spy(), []
    base = {"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"}
    for env in ({**base, "DT_DB_SUPERUSER": "1"}, {**base, "DT_DB_SUPERUSER": "0"}, {**base, "DT_DB_ROLE": "pgdt_estimation"},
                {**base, "DT_DB_ROLE": "pgdt_engine"}, {**base, "DT_DB_ROLE": "pgdt_ci_ro"}):
        assert _apply(raw, spy, env=env, lock=lambda: taken.append("lock")) == 3, env
    assert spy.scripts == [] and taken == []                              # refused before the lock, before any read
    out = capsys.readouterr().out
    assert "never as the superuser" in out and "DT_DB_ROLE=pgdt_estimation" in out and "migrate_202612152200" in out
    for ok in (base, {**base, "DT_DB_ROLE": "pgdt_platform"}, {**base, "DT_DB_ROLE": "", "DT_DB_SUPERUSER": ""}):
        assert _apply(raw, spy, env=ok) == 0, ok
    assert gf.check_write_role({}) is None and gf.WRITE_ROLE == "pgdt_platform"
    assert "DT_DB_SUPERUSER=1" not in gf.__doc__.split("Two checks")[0]   # the usage line no longer asks for the superuser


def test_check_write_target_is_a_pure_answer():
    assert gf.check_write_target({"DT_DB_CONTAINER": "pgdt-db"}) is None
    assert gf.check_write_target({"DT_DB_CONTAINER": "pgdt_x1"}) is None
    assert "neither the warehouse container" in gf.check_write_target({"DT_DB_CONTAINER": "other_db"})
    assert "DT_DSN" in gf.check_write_target({"DT_DB_CONTAINER": "pgdt-db", "DT_DSN": "x"})
    assert "name the target" in gf.check_write_target({})


def test_the_warehouse_by_the_name_this_host_gives_it_is_a_write_target(monkeypatch, tmp_path):
    """DT_DB_CONTAINER names the warehouse by its physical name, as every account did before the rename: accepted when the host setting gives
    that name, from the environment passed, the process environment or the host env file; refused with the setting named when it does not."""
    monkeypatch.delenv("PGDT_DB_CONTAINER_NAME", raising=False)
    physical = {"DT_DB_CONTAINER": "warehouse_on_host"}
    why = gf.check_write_target(physical)
    assert "neither the warehouse container (pgdt-db)" in why and "set PGDT_DB_CONTAINER_NAME" in why
    assert gf.check_write_target({**physical, "PGDT_DB_CONTAINER_NAME": "warehouse_on_host"}) is None      # in the environment passed
    monkeypatch.setenv("PGDT_DB_CONTAINER_NAME", "warehouse_on_host")
    assert gf.check_write_target(physical) is None                                                       # in the process environment
    assert gf.check_write_target({"DT_DB_CONTAINER": "pgdt-db"}) is None                                 # the role name resolves to it
    assert "PGDT_DB_CONTAINER_NAME" not in gf.check_write_target({"DT_DB_CONTAINER": "other"})            # set: no hint, still refused
    monkeypatch.delenv("PGDT_DB_CONTAINER_NAME")
    env = tmp_path / "host.env"
    env.write_text("PGDT_DB_CONTAINER_NAME=warehouse_on_host\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(env))
    assert gf.check_write_target(physical) is None                                                       # in the host env file


def test_the_default_lock_is_taken_under_the_tool_name(raw, monkeypatch, tmp_path):
    from dt.db import lock as _dblock
    seen = []
    monkeypatch.setattr(_dblock, "acquire_for_process", lambda tool, **kw: seen.append(tool))
    gf._acquire_lock()
    assert seen == ["grid_features"]


def test_apply_stops_on_the_geometry_before_it_builds_or_writes(raw, tmp_path, capsys):
    dw, lu, _, _ = raw
    bad = tmp_path / "bad"
    bad.mkdir()
    _landuse_zip(bad / "5339.zip", "53390001", swapped=True)
    spy, asked = _Spy(), []
    rc = gf.main(["--apply", "--dwelling-dir", str(dw), "--landuse-dir", str(bad)],
                 registry_loader=lambda: asked.append("registry") or _registry(), source_loader=_sources, writer=spy,
                 lock=lambda: None, environ={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"})
    assert rc == 2 and spy.scripts == [] and asked == []                  # the registry is not even read
    assert "STOP" in capsys.readouterr().out


def test_apply_sends_one_transaction_in_the_right_order(raw, capsys):
    spy = _Spy()
    assert _apply(raw, spy) == 0
    assert len(spy.scripts) == 1
    text = spy.scripts[0].decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "BEGIN;" and lines[-1] == "COMMIT;"
    assert lines[1].startswith("TRUNCATE grid.feature_report, grid.feature_dwelling_500m, grid.feature_landuse_500m")
    copies = [l for l in lines if l.startswith("COPY grid.")]
    assert [c.split()[1] for c in copies] == [f"grid.{t}" for t in gf.APPLY_TABLES]
    assert text.count("\\.\n") == 4                                       # one terminator per table
    # the report and the invariants come after the data, and 'loaded' is the very last statement before COMMIT
    assert text.index("DO $$") > text.rindex("\\.\n") and "'loaded'" in lines[-2]
    assert "INSERT INTO grid.feature_report" in text and "'rows_census'" in text and "'rows_climate'" in text
    assert "ON_ERROR_STOP" not in text                                     # that is the writer's flag, not the script's


def test_apply_loads_the_labels_and_the_registry_restriction(raw, capsys):
    spy = _Spy()
    assert _apply(raw, spy) == 0
    text = spy.scripts[0].decode("utf-8")
    rows = {}
    current = None
    for line in text.splitlines():
        if line.startswith("COPY grid."):
            current = line.split()[1].split(".")[1]
            rows[current] = []
        elif line == "\\." or line.startswith(("INSERT", "DO", "COMMIT")):
            current = None if line == "\\." else current
        elif current:
            rows[current].append(line.split(","))
    # land use: four 500 m cells of one mesh, 25 cells of 100 m each, nested from 100 m
    assert sorted(r[0] for r in rows["feature_landuse_500m"]) == [f"53390001{d}" for d in "1234"]
    assert all(r[-2:] == ["100m", "nested_sum"] for r in rows["feature_landuse_500m"])
    assert all(float(r[1]) == 25.0 for r in rows["feature_landuse_500m"])
    # dwellings: the 250 m codes of mesh 53390001 land on registry cells, mesh 53390002's does not and is counted
    assert {r[0] for r in rows["feature_dwelling_500m"]} == {"533900011", "533900012", "533900014"}
    assert all(r[-2:] == ["250m", "nested_sum"] for r in rows["feature_dwelling_500m"])
    # census split in four, climate copied to four, with an empty field for the missing snow value
    assert sorted(float(r[1]) for r in rows["feature_census_500m"]) == [100.0] * 4
    assert all(r[-2:] == ["1km", "equal_split"] for r in rows["feature_census_500m"])
    assert all(r[-2:] == ["1km", "replicated"] and r[1] == "4500.0" and r[5] == "" for r in rows["feature_climate_500m"])
    out = capsys.readouterr().out
    assert "report dwelling_cells_outside_registry: 1" in out and "report census_orphan_meshes: 1" in out
    assert "report census_orphan_population: 7" in out and "report undefined_zero_weight_rows: 0" in out


def test_a_failed_load_is_reported_as_nothing_written(raw, capsys):
    spy = _Spy(rc=3, out="ERROR: grid features: 4 land-use cells hold more than 25 source cells")
    assert _apply(raw, spy) == 1
    out = capsys.readouterr().out
    assert "FAILED, nothing was written" in out and "more than 25" in out and "LOADED" not in out


def test_an_empty_registry_stops_the_load(raw, capsys):
    spy = _Spy()
    assert _apply(raw, spy, registry=lambda: []) == 2 and spy.scripts == [] and "registry" in capsys.readouterr().out


def test_only_belongs_to_check():
    with pytest.raises(SystemExit):
        gf.main(["--apply", "--only", "landuse"], environ={"ALLOW_DB_WRITE": "1", "DT_DB_CONTAINER": "pgdt_grid"})


def test_apply_script_refuses_a_wrong_table_set_a_missing_column_and_a_repeated_cell():
    good = {t: pd.DataFrame({c: ["533900011"] if c in ("mesh_code", "native_resolution", "derivation") else [1.0] for c in cols})
            for t, cols in gf.APPLY_TABLES.items()}
    assert gf.apply_script(good, {"x": 1.0})
    with pytest.raises(ValueError):
        gf.apply_script({k: v for k, v in good.items() if k != "feature_census_500m"}, {})
    with pytest.raises(ValueError, match="missing columns"):
        gf.apply_script({**good, "feature_census_500m": good["feature_census_500m"].drop(columns=["households"])}, {})
    with pytest.raises(ValueError, match="twice"):
        gf.apply_script({**good, "feature_census_500m": pd.concat([good["feature_census_500m"]] * 2)}, {})


def test_restrict_to_registry_reports_what_it_leaves_out():
    f = pd.DataFrame({"mesh_code": ["533900011", "533900021", "533900022"], "n100": [1.0, 2.0, 3.0]})
    inside, n_out, outside = gf.restrict_to_registry(f, ["533900011"])
    assert inside["n100"].tolist() == [1.0] and n_out == 2 and outside["n100"].sum() == 5.0
