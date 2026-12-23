"""dt/ingest/ingest_area_jukyu.py, the year-scoped load of the area supply-and-demand files (#1529): no database.

The parser reads the demand, PV and PV curtailment columns of synthetic CSVs in the three header layouts it handles (one header row with DATE
and TIME; a parent header over child headers, in 10 MW units; one DATE_TIME column). The load script is run against duckdb tables holding FY2024
and FY2025 rows of two areas: a FY2025 load replaces this area's FY2025 rows of both tables and leaves every other row as it was. The header words
are written by code point, so this file adds no CJK character.
"""

import re

import duckdb
import pytest

from dt.ingest import ingest_area_jukyu as jukyu


def _w(*codes):
    return "".join(map(chr, codes))


AREA_DEMAND = _w(0x30A8, 0x30EA, 0x30A2, 0x9700, 0x8981)  # "area demand"
ACTUAL = _w(0x5B9F, 0x7E3E)  # "actual"
GENERATION = _w(0x767A, 0x96FB)  # "generation"
OUTPUT_CONTROL = _w(0x51FA, 0x529B, 0x5236, 0x5FA1, 0x91CF)  # "output control amount"
CURTAILED = _w(0x6291, 0x5236, 0x91CF)  # "curtailed amount"
UNIT_10MW = _w(0x4E07) + "kW"  # "10 MW"
PV, WIND = jukyu.PV, jukyu.WIND

ONE_ROW = (  # Tohoku: one header row, DATE and TIME, MW
    f"DATE,TIME,{AREA_DEMAND},{PV}{GENERATION}{ACTUAL},{PV}{OUTPUT_CONTROL}\n"
    "2025/3/31,23:30,7900,0,0\n"
    "2025/4/1,0:00,8000,0,0\n"
    "2025/4/1,12:00,7000,3000,150\n"
    "2025/4/1,12:30,7100,-,\n"
    "2026/3/31,23:30,7800,0,0\n"
    "2026/4/1,0:00,7700,0,0\n"
)
PARENT_CHILD = (  # Kansai and TEPCO: a unit line, a parent header row over a child row, 10 MW units
    f"unit [{UNIT_10MW}]\n"
    f"DATE,TIME,{AREA_DEMAND},{PV},,{WIND},\n"
    f",,,{ACTUAL},{CURTAILED},{ACTUAL},{CURTAILED}\n"
    "2025/4/1,12:00,1500,300,12,40,5\n"
    "2025/4/1,13:00,1510,290,0,41,0\n"
)
DATE_TIME = (  # one DATE_TIME column, MW
    f"DATE_TIME,{AREA_DEMAND},{PV}{ACTUAL},{PV}{CURTAILED}\n"
    "2025/4/1 12:00,7000,2500,300\n"
    "2025/4/1 13:00,6900,2400,0\n"
)
NO_CURTAILMENT = f"DATE,TIME,{AREA_DEMAND},{PV}{ACTUAL}\n2025/4/1,12:00,7000,2500\n"


def _file(tmp_path, name, text, encoding="cp932"):
    path = tmp_path / name
    path.write_text(text, encoding=encoding)
    return path


def test_one_header_row_gives_demand_pv_and_curtailment(tmp_path):
    rows = jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW))
    assert rows[2] == ("2025-04-01 12:00:00", "7000.0", "3000.0", "150.0")
    assert rows[3] == ("2025-04-01 12:30:00", "7100.0", "", "")  # an empty or dash cell is no value
    assert len(rows) == 6


def test_a_parent_header_over_child_headers_takes_the_pv_curtailment_not_the_wind_one_in_10_mw_units(
    tmp_path,
):
    rows = jukyu.parse(_file(tmp_path, "kansai.csv", PARENT_CHILD))
    assert rows == [
        ("2025-04-01 12:00:00", "15000.0", "3000.0", "120.0"),
        ("2025-04-01 13:00:00", "15100.0", "2900.0", "0.0"),
    ]


def test_one_date_time_column_in_utf8(tmp_path):
    rows = jukyu.parse(_file(tmp_path, "kyushu.csv", DATE_TIME, encoding="utf-8-sig"))
    assert rows == [
        ("2025-04-01 12:00:00", "7000.0", "2500.0", "300.0"),
        ("2025-04-01 13:00:00", "6900.0", "2400.0", "0.0"),
    ]


def test_a_file_with_no_curtailment_column_gives_none(tmp_path):
    assert jukyu.parse(_file(tmp_path, "no_cut.csv", NO_CURTAILMENT)) == [
        ("2025-04-01 12:00:00", "7000.0", "2500.0", None)
    ]


def test_only_the_fiscal_years_rows_are_kept(tmp_path):
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2025)
    assert [r[0] for r in rows] == [
        "2025-04-01 00:00:00",
        "2025-04-01 12:00:00",
        "2025-04-01 12:30:00",
        "2026-03-31 23:30:00",
    ]


def _warehouse():
    """The two tables in an in-memory duckdb, never a shared database: the schema bears the warehouse's name only
    because the load script names it."""
    con = duckdb.connect()
    schema = "public_data"
    con.execute(f"CREATE SCHEMA {schema}")
    con.execute(
        f"CREATE TABLE {schema}.occto_supply_demand (area_code INT, ts TIMESTAMP, demand_mw DOUBLE, pv_actual_mw DOUBLE)"
    )
    con.execute(
        f"CREATE TABLE {schema}.pv_curtailment (utility TEXT, ts TIMESTAMP, pv_actual_mw DOUBLE, pv_curtail_mw DOUBLE)"
    )
    for ac, util in ((2, "TOHOKU"), (9, "KYUSHU")):
        for ts in (
            "2024-04-01 12:00:00",
            "2025-03-31 23:30:00",
            "2025-04-01 12:00:00",
            "2025-06-01 12:00:00",
        ):
            con.execute("INSERT INTO public_data.occto_supply_demand VALUES (?, ?, 1, 1)", [ac, ts])
            con.execute("INSERT INTO public_data.pv_curtailment VALUES (?, ?, 1, 1)", [util, ts])
    return con


def _run(con, script):
    """The script as psql runs it: its DELETEs as they are, each COPY block's rows inserted; nothing else may write."""
    lines = iter(script.splitlines())
    for line in lines:
        if line.startswith("DELETE "):
            con.execute(line)
        elif line.startswith("COPY "):
            table, cols = re.match(r"COPY (\S+)\(([^)]*)\)", line).groups()
            for row in iter(lambda: next(lines), r"\."):
                values = [None if v == r"\N" else v for v in row.split("\t")]
                con.execute(
                    f"INSERT INTO {table}({cols}) VALUES ({', '.join('?' * len(values))})", values
                )
        else:
            assert line in ("BEGIN;", "SET LOCAL TIME ZONE 'Asia/Tokyo';", "COMMIT;"), line


def _table(con, name):
    return sorted(con.execute(f"SELECT * FROM public_data.{name}").fetchall(), key=str)


def test_a_fy2025_load_leaves_the_fy2024_rows_of_both_tables_and_other_areas_untouched(tmp_path):
    con = _warehouse()
    before = {t: _table(con, t) for t in ("occto_supply_demand", "pv_curtailment")}
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2025)
    _run(con, jukyu.load_script("tohoku", 2025, rows))
    for table, key in (("occto_supply_demand", 2), ("pv_curtailment", "TOHOKU")):
        after = _table(con, table)
        kept = [r for r in before[table] if not (r[0] == key and r[1].isoformat() >= "2025-04-01")]
        assert [
            r for r in after if r in kept
        ] == kept  # FY2024 of this area and every row of the other one
        fy2025 = sorted(str(r[1]) for r in after if r[0] == key and str(r[1]) >= "2025-04-01")
        assert fy2025 == [r[0] for r in rows]  # this area's FY2025 is the file's, and nothing else
    assert ("TOHOKU", "2025-04-01 12:00:00", 3000.0, 150.0) in [
        (u, str(t), a, c) for u, t, a, c in _table(con, "pv_curtailment")
    ]


def test_a_file_with_no_curtailment_column_leaves_the_curtailment_table_alone(tmp_path):
    con = _warehouse()
    before = _table(con, "pv_curtailment")
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "no_cut.csv", NO_CURTAILMENT)), 2025)
    script = jukyu.load_script("tohoku", 2025, rows)
    assert "pv_curtailment" not in script
    _run(con, script)
    assert _table(con, "pv_curtailment") == before


def test_a_fy2024_load_leaves_the_curtailment_rows_of_record_alone(tmp_path):
    con = _warehouse()
    before = _table(con, "pv_curtailment")
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2024)
    assert any(r[3] is not None for r in rows)  # the file has a curtailment column
    script = jukyu.load_script("tohoku", 2024, rows)
    assert "pv_curtailment" not in script
    _run(con, script)
    assert _table(con, "pv_curtailment") == before


def test_the_script_is_one_transaction_scoped_to_the_area_and_year():
    script = jukyu.load_script("tokyo", 2025, [("2025-04-01 12:00:00", "1.0", "", "2.0")])
    lines = script.splitlines()
    assert lines[:2] == ["BEGIN;", "SET LOCAL TIME ZONE 'Asia/Tokyo';"] and lines[-1] == "COMMIT;"
    assert [line for line in lines if line.startswith("DELETE")] == [
        "DELETE FROM public_data.occto_supply_demand WHERE area_code=3 AND ts >= '2025-04-01' AND ts < '2026-04-01';",
        "DELETE FROM public_data.pv_curtailment WHERE utility='TEPCO' AND ts >= '2025-04-01' AND ts < '2026-04-01';",
    ]
    assert "TEPCO\t2025-04-01 12:00:00\t\\N\t2.0" in lines


def test_the_fiscal_year_is_required(tmp_path, capsys):
    with pytest.raises(SystemExit):
        jukyu.main(["tohoku", str(_file(tmp_path, "tohoku.csv", ONE_ROW))])
    assert "--fiscal-year" in capsys.readouterr().err


def test_a_year_the_files_do_not_hold_is_refused_before_the_database(tmp_path, monkeypatch):
    monkeypatch.setattr(jukyu._db, "psql", lambda *a, **k: pytest.fail("the database was called"))
    with pytest.raises(SystemExit) as e:
        jukyu.main(["--fiscal-year", "2023", "tohoku", str(_file(tmp_path, "tohoku.csv", ONE_ROW))])
    assert "no row of FY2023" in str(e.value.code)
