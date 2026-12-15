"""dt/calib and nine dt/foundation scripts bind their values (#345, slice 6a of docs/proposals/2026-12-15_db_client_psycopg.md): level 1 of the
plan's proof.

For every statement converted, the text sent (dt.db.bind, what `frame` and psql receive) is compared with the text the old code built by
interpolation, for the values production passes: the ten utility codes, FY2024, the recorded run ids and prefixes (`stage2_pvaware`,
`stage2_pvaware_fy2024_<utility>`, `v5r_reconciled_fy2024_<utility>`), FROZEN, ROSTER_AREAS and a station name that holds an apostrophe. The old
builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names the change:

- a hand-joined `IN (...)` list is now one array, `= ANY('{...}')`: the station keys of dd_monthly_factor and keitozu_integrate, the areas of
  build_canonical_roster's DELETE, and compute_pv_regional_fy2024's weather points (integers: psycopg types the array, `'{...}'::int2[]`);
- a value with a backslash is written by psycopg as an E-string (` E'a\\\\b'`), the same value: a station name of p4_hokuriku_repair or of
  build_canonical_roster's TEPCO fill;
- an identifier composed with psycopg.sql is quoted: pv1_haihen_alloc's VALUE_COLS (`"ac_lt10_mw"::text`, `sum("ac_lt10_mw")::text`) and
  build_canonical_roster's coverage column (`coalesce("src_v_pri",'')`).

Every other statement is the same text, byte for byte. Each script is also driven on a fixed fixture (tests/unit/foundation_binds_fixture.py:
a fake dt.db that records each statement and serves fixed rows), through runpy for the scripts that query when they run, and the sha256 of
everything it produces is pinned to what the code on main gave on the same fixture (PINS). No database."""

import ast
import importlib
import io
import json
import pathlib
import re
import runpy
import shutil
import subprocess
import sys

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

import foundation_binds_fixture as F  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  (the estimates schema, named once: the naming registry retires its spelling)

UTILITIES = F.UTILITIES
FY = 2024
APOSTROPHE = "O'Hara"
BACKSLASH = "Kita\\Minami"

# What the code on main gave on the fixture, recorded by running it before the change (sha256).
PINS = {
    "dd_report": "6b3d88fa73c2ac456b351f9c104da5b915dd5f2f01b7a541de666ced20604eb2",
    "dd_json": "c5e6f98cd9d65dc24c918bc2de27df21a15afb95fdba2c1048368f605c6281ce",
    "p0_levels": "ce5724c02bb5712a4ddd873173a457f80f698fc884a36d31f3777f84209a3c7f",
    "p0_verdict": "78060c2b64c99e7903d134433ef669eedb9a80b59b4b95d8b19f2eba08da96a9",
    "p0_recorded": "b1e99b0db2027df939b9d853dc70473d4c8c9af6370b3105075d7b2135dc7211",
    "hc_copy": "9d46224fbe7f5f69c6a0bee45750860d51ec418940cf73ce1df08b126ec92c88",
    "keitozu_edges": "ee0874cc6793a264d1df79cd8f553c98dbe88686caa0f9577a39e995b1f6207d",
    "keitozu_adjudication": "2a9fee2b7584335ad001085ec2eb455ab663798d5d42e7402462cf3bf5feb532",
    "v5r_statements": "cfd299c0936c1ca52ff79585234b64917e1bc0e2eabeb8e68fa88936ce50f873",
    "pv_rows": "e83d4ec7111df0203311357a28558a6ab0e5708b1f64b607280b572563d3df73",
    "pv_apply": "885991f6754c284cfa0ebca6a0f47339664d0ae6e97cc90aa1e70d9bd3bdcd41",
    "pv1_csv": "1d10c0b08b32596183f0ffa0ac96cab4b74b1fcc843854ffd1996680f41d55fc",
    "pv1_problems": "f10e3499cfecc8a52baceaa90a27b0a081e1900945c243091d334ea380f4ffc2",
    "p4_statements": "af7fac3574ecfce1a0e3c82783dd9bdc5e1545a8119ce147bca6747f13dbd2b0",
    "roster_master": "c73f53c3f6002e5921ededd8e3e65b51aaf047cb1832a24f6ab9fd2af488bb9a",
    "roster_copy": "482d3a01ae735c7973e2f2e40bb66243bed45765365b14c2eed930eafa6f4f55",  # main's script, its DELETE as main wrote it
}


def _any(values):
    """The array a list of text binds to, for the values of these tests: what `= ANY(%s)` reads."""
    return "= ANY('{" + ",".join(values) + "}')"


def _e_string(value):
    """How psycopg writes a text value with a backslash: an E-string, the backslash doubled, after a space."""
    return " E'" + value.replace("'", "''").replace("\\", "\\\\") + "'"


def _source(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _statement(rel, needle, placeholder="%s"):
    """The one string constant of the module at `rel` that holds `needle` and a placeholder: a statement as the module sends it."""
    found = [
        n.value
        for n in ast.walk(ast.parse(_source(rel)))
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and needle in n.value and placeholder in n.value
    ]
    assert len(found) == 1, (rel, needle, found)
    return found[0]


def run_script(monkeypatch, rel, *argv):
    """Run the script at `rel` as __main__, as its command line does; a SystemExit is returned, not raised."""
    path = ROOT / rel
    monkeypatch.setattr(sys, "argv", [str(path), *argv])
    try:
        return runpy.run_path(str(path), run_name="__main__")
    except SystemExit as e:
        return e


def _engine():
    """The engine package as a script will import it now. Another test may drop it from sys.modules, so a reference taken at import goes stale."""
    return importlib.import_module("dt.engine.estimate.v6_5")


def _engine_root(monkeypatch, tmp_path, *files):
    """The engine's ROOT moved to tmp_path, with these files of artifacts/out copied there: what the script reads and writes goes there."""
    out = tmp_path / "artifacts" / "out"
    out.mkdir(parents=True)
    for f in files:
        shutil.copy(ROOT / "artifacts" / "out" / f, out)
    monkeypatch.setattr(_engine(), "ROOT", str(tmp_path))
    assert sys.modules["dt.engine.estimate.v6_5"].ROOT == str(tmp_path)  # nothing of the run reaches the repository's artifacts/out
    return out


def test_a_name_with_an_apostrophe_or_a_backslash_binds_as_the_old_quoting_or_an_e_string():
    assert bind("x = %s", [APOSTROPHE]) == "x = 'O''Hara'"
    assert bind("x = %s", [BACKSLASH]) == "x = " + _e_string(BACKSLASH)  # the statement's own space, then psycopg's
    assert bind("x = ANY(%s)", [[APOSTROPHE, "a b"]]) == """x = ANY('{O''Hara,"a b"}')"""


# ── dt/calib/dd_monthly_factor.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
DD = "dt/calib/dd_monthly_factor.py"


def old_dd_z2(u):
    return f"""SELECT to_char(ts,'YYYY-MM'), sum(demand_net_mw)/count(DISTINCT ts)
        FROM {E}.estimated_demand_fy2024
        WHERE utility='{u}' AND run_id LIKE 'stage2_pvaware%' AND src='z2'
        GROUP BY 1 ORDER BY 1"""


def old_dd_truth(U):
    return f"""SELECT equipment_name, to_char(ts,'YYYY-MM-DD HH24:00'), sum(flow_mw)
                  FROM validation.flow_lt_truth WHERE utility='{U}' AND fiscal_year=2024
                  GROUP BY 1,2"""


def old_dd_estimate(U, keys):
    keys = "','".join(pd.Index(keys).str.replace("'", "''"))
    return f"""SELECT station_id, src, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw
                  FROM {E}.estimated_demand_fy2024
                  WHERE utility='{U}' AND run_id LIKE 'stage2_pvaware%' AND station_id IN ('{keys}')"""


@pytest.mark.parametrize("U", UTILITIES)
def test_dd_monthly_factor_binds_the_utility_and_lists_the_keys_as_one_array_on_purpose(U):
    keys = ["Alpha", "Delta1", APOSTROPHE]
    assert bind(_statement(DD, "src='z2'"), [U]) == old_dd_z2(U)
    assert bind(_statement(DD, "flow_lt_truth"), [U]) == old_dd_truth(U)
    # the one change: the hand-quoted IN list is now = ANY('{...}'), the same keys in the same order
    old = old_dd_estimate(U, keys).replace("IN ('Alpha','Delta1','O''Hara')", """= ANY('{Alpha,Delta1,O''Hara}')""")
    assert bind(_statement(DD, "station_id, src"), [U, keys]) == old


def test_dd_monthly_factor_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    out = _engine_root(monkeypatch, tmp_path, "monthly_factor_tepco.json")
    real = pd.read_csv

    def read_csv(path, *a, **k):  # the cite temperatures the script reads (no longer on disk anywhere): the fixture's
        if str(path).endswith("cite_daily_temp.csv"):
            return real(io.StringIO(F.dd_temperature_csv()), *a, **k)
        return real(path, *a, **k)

    monkeypatch.setattr(pd, "read_csv", read_csv)
    db = F.FakeDB(F.dd_serve).install(monkeypatch)
    run_script(monkeypatch, DD)
    assert F.file_sha(out / "dd_gate_report.csv") == PINS["dd_report"]
    assert F.file_sha(out / "monthly_factor_dd.json") == PINS["dd_json"]
    keys = sorted(F.DD_STATIONS)
    z2 = [old_dd_z2(u) for u in sorted(UTILITIES) if u != "TEPCO"]
    judged = [s for U in F.DD_JUDGED for s in (old_dd_truth(U), old_dd_estimate(U, keys).replace("IN ('" + "','".join(keys) + "')", _any(keys)))]
    assert db.sent[3:] == z2 + judged
    assert "validation.flow_lt_truth" not in "".join(db.sent[:3])  # the truth read is where it was, one per judged area


# ── dt/calib/p0_phantom_lf.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
P0 = "dt/calib/p0_phantom_lf.py"


def old_p0_roster(U):
    return f"""SELECT name, coalesce(equip_mw,opcap_mw) cap, coalesce(units,0) units,
                       coalesce(sec_kv,'') sec, coalesce(pri_kv,'') pri
                FROM canonical.haihen_roster
                WHERE utility='{U}' AND coalesce(equip_mw,opcap_mw) BETWEEN 0.1 AND 150
                ORDER BY name COLLATE "C", cap DESC, official_code COLLATE "C"
                """


def old_p0_cov(U):
    return f"""SELECT coalesce(m.station_name,m.station_id) nm,
           sum(a.weight*coalesce(c.households,0)) hh,
           sum(a.weight*(coalesce(e.emp_total,0)-coalesce(e.emp_manu,0))) tert,
           sum(a.weight*coalesce(e.emp_manu,0)) manu
      FROM canonical.mesh_substation_allocation a
      JOIN {E}.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
      LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km=a.mesh_code
      LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
      WHERE a.utility='{U}' GROUP BY 1 ORDER BY coalesce(m.station_name,m.station_id) COLLATE "C"
    """


@pytest.mark.parametrize("U", UTILITIES)
def test_p0_binds_the_utility_with_the_same_text(U):
    assert bind(_statement(P0, "FROM canonical.haihen_roster"), [U]) == old_p0_roster(U)
    assert bind(_statement(P0, "a.utility=%s"), [U]) == old_p0_cov(U)


def test_p0_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    out = _engine_root(monkeypatch, tmp_path, "national_verdict_v5.csv")
    recorded = []
    from dt.registry import derived

    monkeypatch.setattr(derived, "record", lambda *a, **k: recorded.append((a, k)))
    db = F.FakeDB(F.p0_serve).install(monkeypatch)
    run_script(monkeypatch, P0)
    # the calibration output: the level file, the national verdict and the two derived constants (LF_REAL, PLOAD_SCALE) as recorded
    assert F.file_sha(out / "station_levels_v6.csv") == PINS["p0_levels"]
    assert F.file_sha(out / "national_verdict_v6.csv") == PINS["p0_verdict"]
    assert [a[1] for a, _ in recorded] == ["LF_REAL", "PLOAD_SCALE"]
    assert F.sha(json.dumps(recorded, sort_keys=True)) == PINS["p0_recorded"]
    assert db.sent[4:] == [s for U in _engine().REGIONS for s in (old_p0_roster(U), old_p0_cov(U))]


# ── dt/foundation/hc_engine.py ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
HC = "dt/foundation/hc_engine.py"


def old_hc_master(U):
    return f"SELECT station_id, sub_norm FROM {E}.substation_master WHERE utility='{U}' AND sub_norm IS NOT NULL"


@pytest.mark.parametrize("U", UTILITIES)
def test_hc_engine_binds_the_utility_with_the_same_text(U):
    assert bind(_statement(HC, "sub_norm IS NOT NULL"), [U]) == old_hc_master(U)


def test_hc_engine_on_the_fixture_gives_what_main_gave(monkeypatch):
    db = F.FakeDB(F.hc_serve).install(monkeypatch)
    run_script(monkeypatch, HC)
    assert F.sha(db.inputs[-1]) == PINS["hc_copy"]  # the COPY body of canonical.hosting_capacity
    assert [s for s in db.sent if "sub_norm" in s] == [old_hc_master(U) for U in UTILITIES]


# ── dt/foundation/keitozu_integrate.py ────────────────────────────────────────────────────────────────────────────────────────────────────────
KEITOZU = "dt/foundation/keitozu_integrate.py"


def old_keitozu_estimate(chk):
    keys = "','".join(chk)
    return f"""SELECT station_id, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw FROM {E}.estimated_demand
      WHERE fiscal_year = 2024 AND utility='TEPCO' AND run_id LIKE 'stage2_pvaware%' AND station_id IN ('{keys}')"""


def test_keitozu_lists_the_keys_as_one_array_on_purpose():
    keys = ["Kita", "Higashi1"]
    old = old_keitozu_estimate(keys).replace("IN ('Kita','Higashi1')", _any(keys))
    assert bind(_statement(KEITOZU, "station_id = ANY"), [keys]) == old


def test_keitozu_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    out = _engine_root(monkeypatch, tmp_path)
    (out / "keitozu_far_proposals.csv").write_text(F.KEITOZU_PROPOSALS, encoding="utf-8")
    (out / "tepco_edges_raw_v1.csv").write_text(F.KEITOZU_EDGES, encoding="utf-8")
    monkeypatch.setattr(_engine(), "compute_region", F.keitozu_region)
    db = F.FakeDB(F.keitozu_serve).install(monkeypatch)
    run_script(monkeypatch, KEITOZU)
    assert F.file_sha(out / "tepco_edges_raw.csv") == PINS["keitozu_edges"]
    assert F.file_sha(out / "keitozu_adjudication.csv") == PINS["keitozu_adjudication"]
    assert db.sent[-1] == old_keitozu_estimate(["Kita", "Higashi"]).replace("IN ('Kita','Higashi')", _any(["Kita", "Higashi"]))


# ── dt/foundation/build_v5r_reconciled.py ─────────────────────────────────────────────────────────────────────────────────────────────────────
V5R = "dt/foundation/build_v5r_reconciled.py"


def old_v5r_reads(U):
    return [
        f"""SELECT to_char(year_month,'YYYY-MM'),
        sum(demand_gwh)*1000.0/max(extract(epoch FROM (year_month+interval '1 month')-year_month)/3600.0)
        FROM public_data.area_demand_by_voltage WHERE utility='{U}' AND voltage_class IN ('high','low')
        AND year_month>='2024-04-01' AND year_month<'2025-04-01' GROUP BY 1 ORDER BY 1""",
        f"""SELECT to_char(ts,'YYYY-MM'), sum(demand_net_mw)/count(DISTINCT ts)
        FROM {E}.estimated_demand_fy2024 WHERE utility='{U}' AND run_id='stage2_pvaware_fy2024_{U.lower()}'
        GROUP BY 1 ORDER BY 1""",
    ]


def old_v5r_factor_rows(U, fac, rid, alpha, beta):
    vals = ",".join(f"('{U}','{m}',{fac[m]},'{rid}',{alpha},{beta})" for m in fac)
    return [
        f"DELETE FROM {E}.v5r_monthly_factor WHERE utility='{U}'",
        f"INSERT INTO {E}.v5r_monthly_factor(utility,ym,factor,run_id,alpha,beta) VALUES {vals}",
        f"SELECT count(*) FROM {E}.v5r_monthly_factor WHERE utility='{U}'",
    ]


@pytest.mark.parametrize("U", UTILITIES)
def test_v5r_binds_the_utility_and_the_run_id_with_the_same_text(U):
    reads = [bind(_statement(V5R, "area_demand_by_voltage"), [U]), bind(_statement(V5R, "run_id=%s"), [U, f"stage2_pvaware_fy2024_{U.lower()}"])]
    assert reads == old_v5r_reads(U)
    assert bind(_statement(V5R, "DELETE FROM"), [U]) == old_v5r_factor_rows(U, {}, "", 0, 0)[0]
    assert bind(_statement(V5R, "SELECT count(*)"), [U]) == old_v5r_factor_rows(U, {}, "", 0, 0)[2]


def test_v5r_on_the_fixture_sends_what_main_sent(monkeypatch):
    """Every statement of the ten areas, the factor rows and the run register's rows with their JSON included, byte for byte as main sent
    them on the fixture (the wall-clock timestamp written as <TS>; the git commit is the fixture's)."""
    monkeypatch.setattr(subprocess, "run", F.fake_git(subprocess.run))
    db = F.FakeDB(F.v5r_serve).install(monkeypatch)
    run_script(monkeypatch, V5R)
    assert F.sha("\n;;\n".join(F.without_timestamp(s) for s in db.sent)) == PINS["v5r_statements"]
    per = (len(db.sent) - 4) // len(_engine().REGIONS)
    assert per == 7
    for i, U in enumerate(_engine().REGIONS):
        sent = db.sent[i * per : (i + 1) * per]
        assert sent[:2] == old_v5r_reads(U)
        assert sent[3] == old_v5r_factor_rows(U, {}, "", 0, 0)[0] and sent[5] == old_v5r_factor_rows(U, {}, "", 0, 0)[2]
        assert f"'v5r_reconciled_fy2024_{U.lower()}'" in sent[4] and f"'v5r_reconciled_fy2024_{U.lower()}'," in sent[6]
        assert '"base_run": "stage2_pvaware_fy2024_' + U.lower() + '"' in sent[6]


def test_v5r_factor_rows_bind_with_the_same_text():
    import numpy as np

    fac = {m: np.float64(v) for m, v in zip(F.MONTHS, [1.0234, 0.9871, 1.1, 1.0, 0.95, 1.2345, 1.01, 0.99, 1.0, 1.05, 0.9, 1.0001], strict=True)}
    rid, alpha, beta = "v5r_reconciled_fy2024_kansai", 0.45, 1.035
    # the statement as the module composes it: its INSERT with {} for the VALUES rows, each row its six-placeholder tuple, joined by ","
    insert = _statement(V5R, "v5r_monthly_factor(utility", placeholder="{}").format(",".join([_statement(V5R, "(%s,%s,%s,%s,%s,%s)")] * len(fac)))
    params = [v for m in fac for v in ("KANSAI", m, fac[m], rid, alpha, beta)]
    assert bind(insert, params) == old_v5r_factor_rows("KANSAI", fac, rid, alpha, beta)[1]
    # the register's JSON was hand-quoted (.replace("'", "''")); bound, a value with an apostrophe reads the same
    assert bind("VALUES (%s::jsonb)", [json.dumps({"method": APOSTROPHE})]) == "VALUES ('" + json.dumps({"method": APOSTROPHE}).replace("'", "''") + "'::jsonb)"


# ── dt/foundation/compute_pv_regional_fy2024.py ───────────────────────────────────────────────────────────────────────────────────────────────
def old_pv_weather(y, m, cites):
    nxt = f"{y + 1}-01-01" if m == 12 else f"{y}-{m + 1:02d}-01"
    need = ",".join(str(c) for c in cites)
    sql = (
        f"SELECT cite, to_char(datetime,'YYYY-MM-DD HH24:MI:SS'), tmp_k, dswrf FROM public_data.msm_weather "
        f"WHERE datetime>='{y}-{m:02d}-01' AND datetime<'{nxt}' AND cite IN ({need}) ORDER BY cite, datetime"
    )
    return f"COPY ({sql}) TO STDOUT WITH CSV"


def old_pv_table(table, fy):
    return (
        f"COPY (SELECT utility, to_char(ts,'YYYY-MM-DD HH24:MI:SS'), "
        f"to_char(pv_potential_mw,'FM999999990.0') FROM {table} WHERE fy='{fy}' "
        f"ORDER BY utility, ts) TO STDOUT WITH CSV"
    )


def old_pv_apply(rows, table, fy):
    body = "".join(f"{u},{ts},{v:.1f},{fy}\n" for u, ts, v in sorted(rows, key=lambda r: (r[0], r[1])))
    return (
        f"BEGIN;\nDELETE FROM {E}.pv_regional_gen WHERE fy='{fy}';\n"
        f"COPY {E}.pv_regional_gen(utility, ts, pv_potential_mw, fy) FROM STDIN WITH (FORMAT csv);\n"
        + body
        + "\\.\n"
        f"INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES "
        f"('compute_pv_regional_fy2024.py', '{table}', 'rebuilt {len(rows)} values ({fy})', "
        f"'zero-fit JIS PV from FIT municipal capacity and MSM weather (IWA-83)');\nCOMMIT;\n"
    )


def test_compute_pv_regional_on_the_fixture_gives_what_main_gave(monkeypatch):
    from dt.db import lock
    from dt.foundation import compute_pv_regional_fy2024 as P

    db = F.FakeDB(F.pv_serve).install(monkeypatch)
    rows = P.rebuild()
    assert F.sha(P.canonical_csv(rows)) == PINS["pv_rows"]
    cites = sorted(c for c, *_r in F.PV_SITES)
    # the one change: the weather points are one integer array, typed by psycopg, = ANY('{...}'::int2[])
    in_list = "cite IN (" + ",".join(map(str, cites)) + ")"
    any_ints = "cite = ANY('{" + ",".join(map(str, cites)) + "}'::int2[])"
    assert db.sent[3:] == [old_pv_weather(y, m, cites).replace(in_list, any_ints) for y, m in P.MONTHS]
    P.table_csv()
    assert db.sent[-1] == old_pv_table(P.TABLE, P.FY)  # TABLE spelled out, FY bound: the same text
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(lock, "acquire_for_process", lambda tool: None)
    P.apply(rows)
    assert db.inputs[-1] == old_pv_apply(rows, P.TABLE, P.FY)
    assert F.sha(db.inputs[-1]) == PINS["pv_apply"]
    assert P.TABLE == f"{E}.pv_regional_gen" and P.FY == "FY2024"


# ── dt/foundation/pv1_haihen_alloc.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────
VALUE_COLS = ("ac_lt10_mw", "ac_10_50_mw", "ac_50_2000_mw", "dc_lowhi_mw", "ac_lowhi_mw", "pv_avg_mw")
OLD_SELECT = ", ".join(["utility", "station_id"] + [f"{c}::text" for c in VALUE_COLS])


def old_pv1_check(frozen):
    nine = (
        f"SELECT {OLD_SELECT} FROM {E}.pv1_haihen_capacity WHERE fy = 'FY2024' AND utility <> '{frozen}' "
        'ORDER BY utility COLLATE "C", station_id COLLATE "C"'
    )
    totals = (
        "SELECT utility, "
        + ", ".join(f"sum({c})::text" for c in VALUE_COLS)
        + f" FROM {E}.pv1_haihen_capacity WHERE fy = 'FY2024' AND utility = '{frozen}' GROUP BY 1"
    )
    return [
        f"COPY ({nine}) TO STDOUT WITH CSV",
        f"COPY (SELECT {OLD_SELECT} FROM {E}.pv1_haihen_capacity WHERE utility = '{frozen}' "
        f"AND fy = 'FY2024' ORDER BY station_id COLLATE \"C\") TO STDOUT WITH CSV",
        f"COPY ({totals}) TO STDOUT WITH CSV",
    ]


def _quoted(text):
    """The change on purpose: each of VALUE_COLS is a quoted identifier."""
    for c in VALUE_COLS:
        text = text.replace(f"{c}::text", f'"{c}"::text').replace(f"sum({c})", f'sum("{c}")')
    return text


def test_pv1_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    from dt.calib import regen_check

    monkeypatch.setattr(regen_check, "output_paths", lambda check, prefix, paths: {p: tmp_path / p.name for p in paths})
    seen = []
    monkeypatch.setattr(regen_check, "report", lambda problems, what, against="": seen.append(problems) or 0)
    db = F.FakeDB(F.pv1_serve).install(monkeypatch)
    run_script(monkeypatch, "dt/foundation/pv1_haihen_alloc.py", "--check")
    assert F.file_sha(tmp_path / "pv1_haihen_capacity_fy2024.csv") == PINS["pv1_csv"]
    assert F.sha(json.dumps(seen)) == PINS["pv1_problems"]  # the check's findings on the fixture
    assert db.sent[3:] == [_quoted(s) for s in old_pv1_check("HOKURIKU")]


# ── dt/foundation/build_canonical_roster.py ───────────────────────────────────────────────────────────────────────────────────────────────────
OLD_ROSTER_AREAS = "('TEPCO','KANSAI','CHUGOKU','HOKKAIDO','SHIKOKU','TOHOKU','KYUSHU','HOKURIKU','CHUBU','OKINAWA')"


def old_roster_master(u):
    return (
        "SELECT station_id,station_name,coalesce(lon::text,''),coalesce(lat::text,''),"
        f"CASE node_type WHEN 'haihen' THEN 0 ELSE 1 END FROM {E}.substation_master "
        f"WHERE utility='{u}' AND node_type IN ('haihen','intermediate') ORDER BY station_id COLLATE \"C\""
    )


def old_roster_count(u):
    return f"SELECT count(*) FROM canonical.haihen_roster WHERE utility='{u}'"


def old_roster_coverage(col):
    return f"SELECT utility, count(*) FILTER (WHERE coalesce({col},'')<>'')||'/'||count(*) FROM canonical.haihen_roster GROUP BY utility ORDER BY utility"


def old_tepco_fill(sid, name, nt, is22, op, lon, lat, pref, at):
    def esc(s):
        return str(s).replace("'", "''")

    lonv = str(lon) if lon is not None else "NULL"
    latv = str(lat) if lat is not None else "NULL"
    geomv = f"ST_SetSRID(ST_MakePoint({lon},{lat}),4326)" if lon is not None else "NULL"
    return f"""INSERT INTO {E}.substation_master(utility,station_id,station_name,node_type,voltage_kv,opcap_mva,lon,lat,geom,pref,source,attrs)
          VALUES('TEPCO','{esc(sid)}','{esc(name)}','{nt}',{22 if is22 else 6.6},{op if op else "NULL"},{lonv},{latv},{geomv},{("'" + esc(pref) + "'") if pref else "NULL"},'haihen_list','{esc(at)}'::jsonb)"""


@pytest.fixture
def roster():
    from dt.foundation import build_canonical_roster as R

    return R


@pytest.mark.parametrize("U", UTILITIES)
def test_roster_binds_the_utility_with_the_same_text(roster, U):
    assert bind(roster.MASTER_SQL, [U]) == old_roster_master(U)
    assert bind(roster.COUNT_SQL, [U]) == old_roster_count(U)


@pytest.mark.parametrize("col", ["src_v_pri", "src_v_sec", "src_capacity", "src_coord"])
def test_roster_coverage_quotes_its_column_on_purpose(roster, col):
    assert col in roster.COLS
    got = bind(roster._db.sql.SQL(roster.COVERAGE_SQL).format(roster._db.sql.Identifier(col)))
    assert got == old_roster_coverage(col).replace(f"coalesce({col},", f'coalesce("{col}",')


ATTRS = json.dumps({"source": "haihen_list", "ax_voltage_class": "high"})


@pytest.mark.parametrize(
    "args",
    [
        ("HL_0012", APOSTROPHE, "haihen", False, 12.5, 139.7012, 35.6895, "Tokyo-to", ATTRS),
        ("HL_0013", "Minami", "intermediate", True, None, None, None, "", ATTRS),
        ("HL_0014", "Kita", "haihen", True, 30.0, 140.1, 36.05, "", ATTRS),
    ],
)
def test_roster_tepco_fill_binds_its_values_with_the_same_text(roster, args):
    assert roster.tepco_fill_insert(*args) == old_tepco_fill(*args)


def test_roster_tepco_fill_writes_a_name_with_a_backslash_as_an_e_string(roster):
    args = ("HL_0015", BACKSLASH, "haihen", False, 1.5, 139.0, 35.0, "", ATTRS)
    assert roster.tepco_fill_insert(*args) == old_tepco_fill(*args).replace(f"'{BACKSLASH}'", _e_string(BACKSLASH))


def test_roster_on_the_fixture_gives_what_main_gave(monkeypatch, roster):
    from dt.db import lock

    db = F.FakeDB(F.roster_master_serve).install(monkeypatch)
    got = [roster.master_rows(u, {(u, f"{u[:2]}02")}) for u in UTILITIES]
    assert F.sha(json.dumps(got)) == PINS["roster_master"]
    assert db.sent == [old_roster_master(u) for u in UTILITIES]
    copy = F.FakeDB(lambda t: "").install(monkeypatch)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(lock, "acquire_for_process", lambda tool: None)
    monkeypatch.setattr(roster, "LIVE", True)
    rows = [tuple(u if c == "utility" else f"{c}{i}" for c in roster.COLS) for i, u in enumerate(UTILITIES)]
    roster.copy_rows(rows)
    script = copy.inputs[-1]
    # the one change: the ten areas of the DELETE are one array, = ANY('{...}'); the COPY body and the rest are main's, byte for byte
    new = "WHERE utility = " + _any(roster.ROSTER_AREAS)[2:]
    assert script.count(new) == 1
    assert F.sha(script.replace(new, f"WHERE utility IN {OLD_ROSTER_AREAS}")) == PINS["roster_copy"]
    assert "(" + ",".join(f"'{a}'" for a in roster.ROSTER_AREAS) + ")" == OLD_ROSTER_AREAS


# ── dt/foundation/p4_hokuriku_repair.py ───────────────────────────────────────────────────────────────────────────────────────────────────────
P4 = "dt/foundation/p4_hokuriku_repair.py"
# the source value stored with each row, read from the module (it holds characters this test file does not)
P4_SOURCE = re.search(r"'roster_gold_repair_20260717[^']*'", _source(P4)).group(0)


def old_p4_insert(i, nm, lat, lon):
    nm = nm.replace("'", "''")
    return f"""INSERT INTO {E}.substation_master
      (utility, station_id, station_name, node_type, lat, lon, is_active, source)
      VALUES ('HOKURIKU','RKFIX_{i:03d}','{nm}','haihen',{lat},{lon},true,
              {P4_SOURCE})
      ON CONFLICT DO NOTHING"""


def test_p4_on_the_fixture_sends_what_main_sent(monkeypatch):
    db = F.FakeDB(F.p4_serve).install(monkeypatch)
    run_script(monkeypatch, P4)
    assert F.sha("\n;;\n".join(db.sent)) == PINS["p4_statements"]
    assert db.sent[2:] == [old_p4_insert(0, "Kita-Kanazawa", 36.6, 136.66), old_p4_insert(1, APOSTROPHE, 36.7, 136.7)]


def test_p4_writes_a_name_with_a_backslash_as_an_e_string():
    assert bind(_statement(P4, "ON CONFLICT DO NOTHING"), ["RKFIX_002", BACKSLASH, 36.5, 136.5]) == old_p4_insert(2, BACKSLASH, 36.5, 136.5).replace(f"'{BACKSLASH}'", _e_string(BACKSLASH))
