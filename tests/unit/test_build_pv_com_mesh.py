"""dt/foundation/build_pv_com_mesh.py: one fiscal year's commercial PV cells, written by #1522's rule for a derived year (#1963).

The database is foundation_binds_fixture's FakeDB (dt.db.frame) on the fixture's location reference and facility rows; a write is recorded,
never sent. A missing year is added, an equal one is left alone, a differing one fails with nothing written, and a year with no facility rows
is refused.
"""

import importlib

import foundation_binds_fixture as F
import pytest

bp = importlib.import_module("dt.foundation.build_pv_com_mesh")


class Warehouse:
    """The fixture's rows; `stored` the cells the table holds for the year, `facilities` False for a year with none. Records every write."""

    def __init__(self, monkeypatch, stored=(), facilities=True):
        from dt.db import lock

        self.stored, self.facilities, self.copied, self.executed = list(stored), facilities, [], []
        F.FakeDB(self.serve).install(monkeypatch)
        monkeypatch.setattr(bp._db, "copy_from_csv", self.copy)
        monkeypatch.setattr(
            bp._db, "execute", lambda sql, params=None: self.executed.append((sql, params))
        )
        monkeypatch.setattr(lock, "acquire_for_process", lambda tool: None)
        monkeypatch.setenv("ALLOW_DB_WRITE", "1")

    def serve(self, text):
        if "pv_capacity_commercial_cells" in text:
            return self.stored
        if "fit_setsubi_pv" in text and not self.facilities:
            return []
        return F.pv_com_serve(text)

    def copy(self, target, path):
        body = open(path, encoding="utf-8").read()
        self.copied.append((target.as_string(), body))
        self.stored = [
            tuple(line.split(",")[1:]) for line in body.splitlines()
        ]  # what the table then holds: mesh, kW, sites


def _built():
    return [(m, f"{kw:.1f}", n) for m, kw, n in bp.build(2025, log=lambda s: None)[0]]


def test_a_missing_year_is_added_with_its_correction_log_row(monkeypatch):
    wh = Warehouse(monkeypatch)
    assert bp.main(["--fiscal-year", "2025", "--apply"]) == 0
    ((target, body),) = wh.copied
    assert (
        target
        == '"public_data"."pv_capacity_commercial_cells" ("fiscal_year", "mesh_1km", "pv_com_kw", "n_sites")'
    )
    lines = body.splitlines()
    assert len(lines) == 2012 and all(line.startswith("2025,") for line in lines)
    ((sql, params),) = wh.executed
    assert "canonical.correction_log" in sql and params[:3] == [
        "dt.foundation.build_pv_com_mesh",
        bp.TABLE,
        "built 2012 cells (FY2025)",
    ]


def test_an_equal_year_is_left_alone(monkeypatch, capsys):
    Warehouse(monkeypatch)
    built = _built()
    wh = Warehouse(monkeypatch, stored=list(reversed(built)))  # the stored order does not matter
    assert bp.main(["--fiscal-year", "2025", "--apply"]) == 0
    assert wh.copied == [] and wh.executed == [] and "nothing written" in capsys.readouterr().out


def test_a_differing_year_fails_naming_both_sides_and_writes_nothing(monkeypatch):
    Warehouse(monkeypatch)
    built = _built()
    wh = Warehouse(monkeypatch, stored=built[:-1] + [(built[-1][0], "99999.9", 1)])
    with pytest.raises(SystemExit) as e:
        bp.main(["--fiscal-year", "2025", "--apply"])
    assert (
        "differs from the build" in str(e.value.code)
        and str(e.value.code).count("2,012 cells") == 2
    )
    assert "kW" in str(e.value.code) and wh.copied == [] and wh.executed == []


def test_a_year_with_no_facility_rows_is_refused_naming_it(monkeypatch):
    wh = Warehouse(monkeypatch, facilities=False)
    with pytest.raises(SystemExit) as e:
        bp.main(["--fiscal-year", "2031", "--apply"])
    assert "FY2031 refused" in str(e.value.code) and "fiscal year 2031" in str(e.value.code)
    assert wh.copied == [] and wh.executed == []


def test_apply_needs_allow_db_write_and_a_check_writes_nothing(monkeypatch):
    wh = Warehouse(monkeypatch)
    assert bp.main(["--fiscal-year", "2025"]) == 1 and wh.copied == []
    monkeypatch.delenv("ALLOW_DB_WRITE")
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        bp.main(["--fiscal-year", "2025", "--apply"])
    with pytest.raises(SystemExit):
        bp.main(["--apply"])  # no year is defaulted


def test_the_location_reference_tables_it_reads_are_declared_in_dbt_with_the_builders_columns_in_order():
    """#2044, #2075: isj_chomoku and isj_city, which CHOMOKU_SQL and CITY_SQL read, are declared sources whose columns are the reader's SELECT
    lists, with the loader's `edition` after them, and the CREATE TABLE lists of the migration that makes them, read as text."""
    import pathlib
    import re

    import yaml

    from dt.ingest import isj_location_reference as isj

    root = pathlib.Path(__file__).resolve().parents[2]
    sources = yaml.safe_load((root / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))
    public = {
        t["name"]: t
        for src in sources["sources"]
        if src["name"] == "public_data"
        for t in src["tables"]
    }
    migration = (root / "db" / "migrate_202612242200_isj_location_reference.sql").read_text(encoding="utf-8")
    for table, read in (("isj_chomoku", bp.CHOMOKU_SQL), ("isj_city", bp.CITY_SQL)):
        selected = (
            re.fullmatch(rf"SELECT (\S+) FROM public_data\.{table}", read).group(1).split(",")
        )
        ddl = re.search(rf"CREATE TABLE IF NOT EXISTS public_data\.{table} \((.*?), PRIMARY KEY", migration).group(1)
        created = [col.split()[0] for col in ddl.split(", ")]
        # `edition`, the loader's lineage column (dt/ingest/isj_location_reference.py), and dlt's two row columns are declared and created
        # but not read; the loader writes them all (isj.COLUMNS)
        assert [c["name"] for c in public.get(table, {}).get("columns", [])] == created, table
        assert selected + ["edition", "_dlt_load_id", "_dlt_id"] == created == list(isj.COLUMNS[table]), table
        assert f"ALTER TABLE public_data.{table} ADD COLUMN IF NOT EXISTS edition text;" in migration, table
        assert f"ALTER TABLE public_data.{table} ADD COLUMN IF NOT EXISTS _dlt_load_id text, ADD COLUMN IF NOT EXISTS _dlt_id text;" in migration
        staged = re.search(rf"CREATE TABLE staging\.{table} \((.*?)\);", migration).group(1)
        assert [col.split()[0] for col in staged.split(", ")] == created, table


def test_nothing_runs_at_import(monkeypatch):
    db = F.FakeDB(F.pv_com_serve).install(monkeypatch)
    importlib.reload(bp)
    assert db.sent == [] and db.inputs == []
