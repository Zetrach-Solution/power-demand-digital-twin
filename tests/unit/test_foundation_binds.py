"""dt/training and nine dt/foundation scripts bind their values (#345, slice 6a of docs/proposals/2026-12-15_db_client_psycopg.md): level 1 of the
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


# ── dt/training/dd_monthly_factor.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
DD = "dt/training/dd_monthly_factor.py"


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


# ── dt/training/p0_phantom_lf.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
P0 = "dt/training/p0_phantom_lf.py"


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
    from dt.training import regen_check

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


# ══ slice 6b: six mesh and geometry builders of dt/foundation and two of dt/grid ═════════════════════════════════════════════════════════════
# The same proof for slice 6b. The named changes, each tested where it arises:
# - an identifier taken from the command line is composed with psycopg.sql and quoted: build_mesh_allocation_v2's tables
#   ("<schema>"."<prefix>mesh_substation_allocation", "<schema>"."<prefix>mesh_allocation_unallocated") and register (f'"{E}"."substation_master"'),
#   and build_substation_voronoi's schema ("<schema>"._vclass, "<schema>".substation_voronoi) and register (the same quoted name);
# - a value with a backslash is an E-string (build_admin_simplified's names, build_isj_chomoku's names);
# - a prefecture or city name with an apostrophe, which build_isj_chomoku wrote unescaped (a broken statement), is now bound: 'O''Hara'.
# A name fixed in the module (features.py's and rebuild_mesh_1km's tables and columns, build_admin_simplified's two tables) stays as it was,
# under a noqa for S608 naming its table, so those scripts are byte for byte main's.
ADMIN = "dt/foundation/build_admin_simplified.py"
ISJ = "dt/foundation/build_isj_chomoku.py"
GRID = "dt/foundation/build_mesh_grid_national.py"
PV_COM = "dt/foundation/build_pv_com_mesh.py"

# What the code on main (529f9362e) gave on the fixture, recorded by running it before the change (sha256).
PINS_6B = {
    "admin_inputs": "0225cf6fce907c35672f611c6843122bc83bb4e3e8254f9a13e854a087e5e12d",  # E-strings written back as main's literals
    "admin_sent": "f26bf5b74289a32e098a69237c410a09e87aa74409309a4579eeefad1e190e2d",
    "isj_inputs": "2045dc17b1c8b85306fcc402e2f3e6ca9df076d0f64b74ffbec128bc0e773a11",  # E-strings written back as main's literals
    "grid_statements": "68387a474393ef9431b7cbb507ed5c697a8d4157a62b6d2b793105c6a78d203a",
    "pv_com_inputs": "7cccb1c51c6c26a45cbe218347870447278116c1c3b7b318b97129a729888f37",
    "pv_com_sent": "5a2e635c3b923d67884a9fb11290eb50f635803ec48d824b44a3a7bcc43d4234",
    "alloc_frames": "636ecf292742b02f877aa53fb2a5d01ee634a1dddb15f63a4728fa66669f1e47",
    "alloc_reads": "daef1d67e1521b7c72bb1c1f6f0d41fdcfb105e84c8166a93081f57d4f504d48",  # the quoted names written back as main's
    "alloc_main": "733045b44c945973adb49cb93013860497c5c1c51bcf85d44beb5f2947332d36",  # the quoted names written back as main's
    "alloc_read_back": "926b197f0f036c8ac94e9fc67400d9e1d00bd945ff78773e5d0dae4b545a08ab",
    "alloc_write_scratch": "50e8aae8fed76d25920af96af749f9d52420eb0f7ad4ceed1b16d5cf0c1b7d6e",  # the quoted names written back as main's
    "alloc_scratch_reads": "737d3b742317dcbd521c80c69f562324250463df9bde64dc3e78b5d37824fc34",  # the quoted names written back as main's
    "voronoi_canonical": "8b018cbe8d05df154653f8214fb2474d7fcf8b59b74cc4bf0ff6124000531ba5",  # the quoted schema written back as main's
    "voronoi_exp_estimation": "d005f0a74b5ff6109fc90fd2798b4d1a1f9b293b3cd7d61c99fea6c276657531",  # the quoted schema written back
    "features_apply": "da673213dd1cea7917035740c81b02bad97035d421d1c5e7db154e6c68605cf5",
    "features_frames": "0f28ec81a2da5b1b8fd63ed98a2402bff6a7a29697910279d4a17d6ccaef07f3",
    "rebuild_apply": "be38ecf91e19366fef474f15e9261df346e3c70abe510ae1d179a182be7ad3b9",
    "rebuild_frames": "05f420f91921b17cc7ee25afa10081c1985c90a8dd729a6dc83b14a3a7f444a5",
}


def _pin(name, value):
    assert PINS_6B[name] == value, f"{name!r}: {value!r},"


def _unname_e(text):
    """The text with every E-string written back as the plain literal main wrote (the backslash single): main's text, for a pin."""
    return re.sub(r" E'((?:[^']|'')*)'", lambda m: "'" + m.group(1).replace("\\\\", "\\") + "'", text)


def _e_named(text, values):
    """Main's text with each value of `values` (a value holding a backslash) written as psycopg writes it, an E-string: the named change."""
    for v in dict.fromkeys(values):
        text = text.replace("'" + v.replace("'", "''") + "'", _e_string(v))
    return text


def _rows(template, n):
    """A multi-row VALUES statement as the modules compose it: `template`'s {} filled with n copies of `row`."""
    from dt.db import sql

    insert, row = template
    return sql.SQL(insert).format(sql.SQL(",").join([sql.SQL(row)] * n))


def _run_path(monkeypatch, path, *argv):
    monkeypatch.setattr(sys, "argv", [str(path), *argv])
    monkeypatch.setattr(sys, "path", list(sys.path))  # the scripts put the repository root on sys.path; it goes back after the test
    try:
        return runpy.run_path(str(path), run_name="__main__")
    except SystemExit as e:
        return e


# ── dt/foundation/build_admin_simplified.py ───────────────────────────────────────────────────────────────────────────────────────────────────
def old_admin_load(table, fc, keycols):
    """main's load(): the statements it gave psql on stdin, and its count read."""
    coldef = ",".join(f"{c} text" for c in keycols) + ", geom geometry(MultiPolygon,4326)"
    vals = []
    for f in fc["features"]:
        p = f["properties"]
        g = json.dumps(f["geometry"], separators=(",", ":")).replace("'", "''")
        kv = ",".join("'" + str(p.get(k, "")).replace("'", "''") + "'" for k in keycols)
        vals.append(f"({kv}, ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON('{g}'),4326)),3)))")
    inputs = [f"DROP TABLE IF EXISTS {table}; CREATE TABLE {table}({coldef});"]
    inputs += [f"INSERT INTO {table}({','.join(keycols)},geom) VALUES " + ",".join(vals[i : i + 300]) + ";" for i in range(0, len(vals), 300)]
    inputs.append(f"CREATE INDEX ON {table} USING gist(geom);")
    return inputs, f"SELECT count(*), round(avg(ST_NPoints(geom))) FROM {table}"


def test_admin_simplified_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    from dt.core import repo

    monkeypatch.setattr(repo, "repo_root", lambda: tmp_path)  # its cache and mapshaper's files go to tmp_path
    monkeypatch.setattr(subprocess, "run", F.fake_mapshaper(subprocess.run))
    db = F.FakeDB(F.admin_serve).install(monkeypatch)
    assert not isinstance(run_script(monkeypatch, ADMIN), SystemExit)
    _pin("admin_inputs", F.sha("\n;;\n".join(_unname_e(s) for s in db.inputs)))
    _pin("admin_sent", F.sha("\n;;\n".join(db.sent)))
    out = tmp_path / "data" / "admin_simplified"
    city = json.loads((out / "city_simp.geojson").read_text(encoding="utf-8"))
    pref = json.loads((out / "pref_simp.geojson").read_text(encoding="utf-8"))
    ci, cc = old_admin_load("canonical.admin_city_simplified", city, ["pref_name", "city_name"])
    pi, pc = old_admin_load("canonical.admin_pref_simplified", pref, ["pref_name"])
    assert len(ci) == 4 and len(pi) == 3  # the 301 municipalities in two batches of 300 and 1
    # the one change: a name with a backslash is an E-string; a name with an apostrophe binds as main quoted it
    backslashed = [v for f in city["features"] + pref["features"] for v in f["properties"].values() if "\\" in v]
    assert backslashed and any("'" in v for v in backslashed)
    assert db.inputs == [_e_named(s, backslashed) for s in ci + pi]
    assert db.sent[1] == cc and db.sent[3] == pc


# ── dt/foundation/build_isj_chomoku.py ────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_isj_inserts(raw):
    """main's loop body for one archive: the INSERT batches into isj_chomoku and isj_city."""
    import csv
    import zipfile
    from collections import defaultdict

    z = zipfile.ZipFile(io.BytesIO(raw))
    cn = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
    txt = z.read(cn).decode("cp932", "replace")
    agg = defaultdict(lambda: [0.0, 0.0, 0])
    cagg = defaultdict(lambda: [0.0, 0.0, 0])
    rd = csv.reader(io.StringIO(txt))
    next(rd, None)
    for row in rd:
        if len(row) < 10:
            continue
        pref, city, oaza = row[0], row[1], row[2]
        try:
            lat = float(row[8])
            lon = float(row[9])
        except Exception:
            continue
        if not (20 < lat < 46 and 122 < lon < 154):
            continue
        a = agg[(pref, city, oaza)]
        a[0] += lat
        a[1] += lon
        a[2] += 1
        c = cagg[(pref, city)]
        c[0] += lat
        c[1] += lon
        c[2] += 1
    vals = [f"('{k[0]}','{k[1]}','{k[2].replace(chr(39), chr(39) * 2)}',{v[0] / v[2]:.6f},{v[1] / v[2]:.6f},{v[2]})" for k, v in agg.items() if v[2] > 0]
    out = ["INSERT INTO public_data.isj_chomoku(pref,city,oaza,lat,lon,n) VALUES " + ",".join(vals[i : i + 2000]) + " ON CONFLICT DO NOTHING;" for i in range(0, len(vals), 2000)]
    cvals = [f"('{k[0]}','{k[1]}',{v[0] / v[2]:.6f},{v[1] / v[2]:.6f},{v[2]})" for k, v in cagg.items() if v[2] > 0]
    if cvals:
        out.append("INSERT INTO public_data.isj_city(pref,city,lat,lon,n) VALUES " + ",".join(cvals) + " ON CONFLICT DO NOTHING;")
    return out


def test_isj_chomoku_on_the_fixture_gives_what_main_gave(monkeypatch, tmp_path):
    import time

    import requests

    # run from a copy whose repository root is tmp_path, so the archives it saves go there; the downloads are the fixture's
    shutil.copy(ROOT / ISJ, tmp_path / "build_isj_chomoku.py")
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(requests, "Session", F.IsjSession)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    db = F.FakeDB(F.isj_serve).install(monkeypatch)
    assert not isinstance(_run_path(monkeypatch, tmp_path / "build_isj_chomoku.py"), SystemExit)
    _pin("isj_inputs", F.sha("\n;;\n".join(_unname_e(s) for s in db.inputs)))
    old = [s for p in (1, 2) for s in old_isj_inserts(F.isj_zip(p))]
    assert len(old) == 5  # prefecture 1: chome in two batches of 2,000 and 3, then its municipalities; prefecture 2: one and one
    # the one change: a name with a backslash is an E-string (the fixture has no apostrophe in a prefecture or municipality name: main broke on it)
    assert db.inputs[1:] == [_e_named(s, ["Naka\\ku", "Back\\slash"]) for s in old]
    assert db.sent == ["SELECT (SELECT count(*) FROM public_data.isj_chomoku), (SELECT count(*) FROM public_data.isj_city)"]


def test_isj_chomoku_binds_names_coordinates_and_counts():
    from decimal import Decimal

    cho = (_statement(ISJ, "isj_chomoku(pref", placeholder="{}"), _statement(ISJ, "(%s,%s,%s,%s,%s,%s)"))
    city = (_statement(ISJ, "isj_city(pref", placeholder="{}"), _statement(ISJ, "(%s,%s,%s,%s,%s)"))
    rows = [("Kita-ken", "Aoba-shi", APOSTROPHE, 35.12345649, 139.0000005, 2), ("Kita-ken", "Aoba-shi", "Chuo", 35.9999996, 139.25, 7)]
    old = old_isj_rows(rows)
    params = [v for p, c, o, la, lo, n in rows for v in (p, c, o, Decimal(f"{la:.6f}"), Decimal(f"{lo:.6f}"), n)]
    assert bind(_rows(cho, len(rows)), params) == old[0]
    params = [v for p, c, _o, la, lo, n in rows for v in (p, c, Decimal(f"{la:.6f}"), Decimal(f"{lo:.6f}"), n)]
    assert bind(_rows(city, len(rows)), params) == old[1]
    # the named changes: a prefecture or municipality name with an apostrophe (main broke the statement) and one with a backslash
    for name in (APOSTROPHE, BACKSLASH):
        got = bind(_rows(city, 1), [name, name, Decimal("35.000000"), Decimal("139.000000"), 1])
        lit = "'" + name.replace("'", "''") + "'" if "\\" not in name else _e_string(name)
        assert got == f"INSERT INTO public_data.isj_city(pref,city,lat,lon,n) VALUES ({lit},{lit},35.000000,139.000000,1) ON CONFLICT DO NOTHING;"


def old_isj_rows(rows):
    vals = [f"('{p}','{c}','{o.replace(chr(39), chr(39) * 2)}',{la:.6f},{lo:.6f},{n})" for p, c, o, la, lo, n in rows]
    cvals = [f"('{p}','{c}',{la:.6f},{lo:.6f},{n})" for p, c, _o, la, lo, n in rows]
    return (
        "INSERT INTO public_data.isj_chomoku(pref,city,oaza,lat,lon,n) VALUES " + ",".join(vals) + " ON CONFLICT DO NOTHING;",
        "INSERT INTO public_data.isj_city(pref,city,lat,lon,n) VALUES " + ",".join(cvals) + " ON CONFLICT DO NOTHING;",
    )


# ── dt/foundation/build_mesh_grid_national.py ─────────────────────────────────────────────────────────────────────────────────────────────────
def old_grid_count(lat0):
    return f"SELECT count(*) FROM canonical.mesh_grid WHERE geom && ST_MakeEnvelope(122,{lat0},149,{lat0 + 1},4326)"


def old_grid_insert(lat0):
    return f"""INSERT INTO canonical.mesh_grid(mesh_1km, geom)
SELECT lpad((ilat/80)::text,2,'0')||lpad((ilon/80)::text,2,'0')||
       ((ilat%80)/10)::text||((ilon%80)/10)::text||(ilat%10)::text||(ilon%10)::text,
       env
FROM (
  SELECT ilat, ilon,
    ST_MakeEnvelope(100+ilon/80.0, ilat/120.0, 100+(ilon+1)/80.0, (ilat+1)/120.0, 4326) env
  FROM generate_series({lat0 * 120},{(lat0 + 1) * 120 - 1}) ilat
  CROSS JOIN generate_series({(122 - 100) * 80},{(149 - 100) * 80 - 1}) ilon
) c
WHERE EXISTS (SELECT 1 FROM staging._pref_simpl p WHERE p.g && c.env AND ST_Intersects(p.g, c.env))
ON CONFLICT (mesh_1km) DO NOTHING;"""


@pytest.mark.parametrize("lat0", range(24, 46))
def test_mesh_grid_national_binds_every_band_with_the_same_text(lat0):
    assert bind(_statement(GRID, "ST_MakeEnvelope(122,%s"), [lat0, lat0 + 1]) == old_grid_count(lat0)
    assert bind(_statement(GRID, "generate_series(%s"), [lat0 * 120, (lat0 + 1) * 120 - 1, 1760, 3919]) == old_grid_insert(lat0)


def test_mesh_grid_national_on_the_fixture_sends_what_main_sent(monkeypatch):
    db = F.FakeDB(F.grid_serve).install(monkeypatch)
    assert not isinstance(run_script(monkeypatch, GRID), SystemExit)
    _pin("grid_statements", F.sha("\n;;\n".join(db.sent + ["<stdin>"] + db.inputs)))  # the correction_log row's action holds the count
    bands = range(24, 46)
    assert db.sent[1:-1] == [s for lat0 in bands for s in (old_grid_count(lat0), old_grid_count(lat0))]
    assert db.inputs[2:-2] == [old_grid_insert(lat0) for lat0 in bands]
    assert "380512" in db.inputs[-1]


# ── dt/foundation/build_pv_com_mesh.py ────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_pv_com_inserts(items):
    vals = [f"('{m}',{kw:.1f},{n})" for m, kw, n in items]
    return ["INSERT INTO public_data.pv_com_mesh_1km(mesh_1km,pv_com_kw,n_sites) VALUES " + ",".join(vals[i : i + 2000]) + " ON CONFLICT DO NOTHING;" for i in range(0, len(vals), 2000)]


def test_pv_com_mesh_binds_its_rows_with_the_same_text():
    from decimal import Decimal

    items = [("53394611", 1234.5678, 3), ("53394612", 0.04999, 1), ("53394613", 10.25, 12), ("53394614", 99999.95, 2)]
    template = (_statement(PV_COM, "pv_com_mesh_1km(mesh_1km", placeholder="{}"), _statement(PV_COM, "(%s,%s,%s)"))
    params = [v for m, kw, n in items for v in (m, Decimal(f"{kw:.1f}"), n)]
    assert bind(_rows(template, len(items)), params) == old_pv_com_inserts(items)[0]


def test_pv_com_mesh_on_the_fixture_gives_what_main_gave(monkeypatch):
    db = F.FakeDB(F.pv_com_serve).install(monkeypatch)
    assert not isinstance(run_script(monkeypatch, PV_COM), SystemExit)
    _pin("pv_com_inputs", F.sha("\n;;\n".join(db.inputs)))  # the table, the two INSERT batches and the correction_log row
    assert "fiscal_year" in db.sent[0]                      # the one-year check (#1684) is read first; the rest is main's
    _pin("pv_com_sent", F.sha("\n;;\n".join(db.sent[1:])))
    inserts = [s for s in db.inputs if s.startswith("INSERT INTO public_data.pv_com_mesh_1km")]
    assert len(inserts) == 2 and len(db.inputs) == 4


def test_pv_com_mesh_refuses_a_table_of_two_fiscal_years_before_it_reads_anything_else(monkeypatch):
    monkeypatch.setattr(F, "PV_COM_YEARS", ["2025", "NULL"])
    db = F.FakeDB(F.pv_com_serve).install(monkeypatch)
    got = run_script(monkeypatch, PV_COM)
    assert isinstance(got, SystemExit) and "2025, NULL" in str(got.code)       # names the values; never picks one
    assert len(db.sent) == 1 and "fiscal_year" in db.sent[0] and db.inputs == []


# ── dt/foundation/build_mesh_allocation_v2.py ─────────────────────────────────────────────────────────────────────────────────────────────────
def old_read_stations(master):
    return f"""SELECT utility, station_id, coalesce(station_name, ''), ST_Y(geom), ST_X(geom) FROM {master}
      WHERE node_type = 'haihen' AND geom IS NOT NULL ORDER BY utility COLLATE "C", station_id COLLATE "C" """


def old_read_back(alloc_t, un_t):
    return [
        f'SELECT mesh_code, utility, station_id FROM {alloc_t} ORDER BY mesh_code COLLATE "C"',
        f'SELECT mesh_code, reason, households, employees FROM {un_t} ORDER BY mesh_code COLLATE "C"',
    ]


def old_write_sql(alloc_t, un_t, master, allocated, un, log_on):
    """main's write_sql with the three names as written into the text: plain is main's text; quoted is the named change."""
    from dt.foundation import area_allocation as aa
    from dt.foundation import build_mesh_allocation_v2 as bm

    a = io.StringIO()
    allocated[["mesh_code", "utility", "station_id", "method"]].to_csv(a, index=False, header=False, lineterminator="\n")
    u = io.StringIO()
    un[["mesh_code", "pref", "utilities", "households", "employees", "nearest_utility", "nearest_station", "reason"]].to_csv(
        u, index=False, header=False, lineterminator="\n"
    )
    log = (
        (
            f"INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES ('build_mesh_allocation_v2.py', "
            f"'canonical.mesh_substation_allocation', 'rebuilt within utility areas: {len(allocated)} allocated, {len(un)} unallocated', "
            f"'#1240: a mesh goes only to a station of its own area connected through the land grid');\n"
        )
        if log_on
        else ""
    )
    return f"""\\set ON_ERROR_STOP on
BEGIN;
DROP TABLE IF EXISTS {alloc_t};
CREATE TABLE {alloc_t}(
  mesh_code text PRIMARY KEY, utility text NOT NULL, station_id text NOT NULL,
  weight double precision DEFAULT 1.0, method text NOT NULL, version text DEFAULT '{bm.VERSION}', dist_km numeric);
COPY {alloc_t}(mesh_code, utility, station_id, method) FROM STDIN WITH (FORMAT csv);
{a.getvalue()}\\.
UPDATE {alloc_t} a
   SET dist_km = round((ST_Distance(ST_Centroid(g.geom)::geography, m.geom::geography) / 1000.0)::numeric, 2)
  FROM canonical.mesh_grid g, {master} m
 WHERE g.mesh_1km = a.mesh_code AND m.utility = a.utility AND m.station_id = a.station_id;
CREATE INDEX ON {alloc_t}(utility, station_id);
COMMENT ON TABLE {alloc_t} IS
 '1 km land mesh to distribution substation: nearest station of a utility serving the mesh''s prefecture and connected to it through the land grid (dt/foundation/area_allocation.py, #1240). Meshes with none are in mesh_allocation_unallocated.';
DROP TABLE IF EXISTS {un_t};
CREATE TABLE {un_t}(
  mesh_code text PRIMARY KEY, pref_code text, utilities text, households numeric NOT NULL, employees numeric NOT NULL,
  nearest_utility text, nearest_station text, nearest_km numeric, reason text NOT NULL);
COPY {un_t}(mesh_code, pref_code, utilities, households, employees, nearest_utility, nearest_station, reason) FROM STDIN WITH (FORMAT csv);
{u.getvalue()}\\.
UPDATE {un_t} a
   SET nearest_km = round((ST_Distance(ST_Centroid(g.geom)::geography, m.geom::geography) / 1000.0)::numeric, 2)
  FROM canonical.mesh_grid g, {master} m
 WHERE g.mesh_1km = a.mesh_code AND m.utility = a.nearest_utility AND m.station_id = a.nearest_station;
COMMENT ON TABLE {un_t} IS
 'Land meshes with no station of their own utility area connected through the land grid, or with no municipality (#1240). With mesh_substation_allocation they cover every mesh of canonical.mesh_grid.';
COMMENT ON COLUMN {un_t}.utilities IS
 'The utilities serving the mesh''s prefecture, comma-separated. Null exactly when no municipality covers the mesh (reason ''{aa.REASON_NO_PREFECTURE}''), as pref_code is: there is no prefecture to serve, which is not an empty list.';
{log}COMMIT;
"""


def _alloc_names(schema, prefix, master):
    """(plain, quoted): the two tables and the register as main wrote them, and as psycopg.sql composes them now."""
    s, m = master.split(".")
    plain = (f"{schema}.{prefix}mesh_substation_allocation", f"{schema}.{prefix}mesh_allocation_unallocated", master)
    quoted = (f'"{schema}"."{prefix}mesh_substation_allocation"', f'"{schema}"."{prefix}mesh_allocation_unallocated"', f'"{s}"."{m}"')
    return plain, quoted


def _plain(text, names):
    plain, quoted = names
    for p, q in zip(plain, quoted, strict=True):
        text = text.replace(q, p)
    return text


MASTER = f"{E}.substation_master"
SCRATCH = ("exp_estimation", "h1240_b_", "exp_estimation.substation_master_h1240")


def _allocation(monkeypatch):
    bm = importlib.import_module("dt.foundation.build_mesh_allocation_v2")
    db = F.FakeDB(F.mesh_serve, stdin=True).install(monkeypatch)
    allocated, un, *_ = bm.build()
    return bm, db, allocated, un


def test_mesh_allocation_on_the_fixture_gives_what_main_gave(monkeypatch):
    from dt.db import lock

    bm, db, allocated, un = _allocation(monkeypatch)
    canonical, scratch = _alloc_names("canonical", "", MASTER), _alloc_names(*SCRATCH)
    reads = list(db.inputs)
    # main(): read, write into canonical, read back and check
    db = F.FakeDB(lambda t: F.mesh_serve(t, allocated, un), stdin=True).install(monkeypatch)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(lock, "acquire_for_process", lambda tool: None)
    monkeypatch.setattr(sys, "argv", ["build_mesh_allocation_v2.py", "--schema", "canonical", "--write"])
    assert bm.main() == 0
    assert len(db.inputs) == 6
    a, u = bm.read_back("canonical")
    # the scratch build: a prefix and a scratch register
    sql = bm.write_sql(SCRATCH[0], allocated, un, prefix=SCRATCH[1], master=SCRATCH[2])
    bm.read_stations(SCRATCH[2])
    bm.read_back(*SCRATCH[:2])
    _pin("alloc_frames", F.sha(F.frame_sha(allocated) + F.frame_sha(un)))
    _pin("alloc_reads", F.sha("\n;;\n".join(_plain(s, canonical) for s in reads)))
    _pin("alloc_main", F.sha("\n;;\n".join(_plain(s, canonical) for s in db.inputs[:6])))
    _pin("alloc_read_back", F.sha(F.frame_sha(a) + F.frame_sha(u)))
    _pin("alloc_write_scratch", F.sha(_plain(sql, scratch)))
    _pin("alloc_scratch_reads", F.sha("\n;;\n".join(_plain(s, scratch) for s in db.inputs[-3:])))
    assert set(un.reason) == {"no municipality covers the mesh", "no station of its area connected through the land grid"}
    # the one change: the tables and the register are quoted identifiers; everything else, the COPY bodies included, is main's
    assert reads[1] == bm.READ + old_read_stations(canonical[1][2])
    assert db.inputs[3] == old_write_sql(*canonical[1], allocated, un, True)
    assert db.inputs[4:6] == [bm.READ + s for s in old_read_back(*canonical[1][:2])]
    assert sql == old_write_sql(*scratch[1], allocated, un, False)
    assert db.inputs[-3:] == [bm.READ + old_read_stations(scratch[1][2])] + [bm.READ + s for s in old_read_back(*scratch[1][:2])]


def test_the_copy_check_reads_the_quoted_tables(monkeypatch):
    bm, _db, allocated, un = _allocation(monkeypatch)
    for schema, prefix, master in (("canonical", "", MASTER), SCRATCH):
        sql = bm.write_sql(schema, allocated, un, prefix, master)
        _plain_names, (alloc_t, un_t, _m) = _alloc_names(schema, prefix, master)
        assert [n for n, _b in bm._TABLE.findall(sql)] == [alloc_t, un_t]
        assert [c[0] for c in bm._COPY.findall(sql)] == [alloc_t, un_t]
        assert bm.copy_problems(sql) == []
        assert bm.copy_problems(sql.replace("utilities text,", "utilities text NOT NULL,"))  # and still bites


# ── dt/foundation/build_substation_voronoi.py ─────────────────────────────────────────────────────────────────────────────────────────────────
def old_voronoi_reads(s):
    return (
        f'SELECT mesh_code, utility, station_id FROM {s}.mesh_substation_allocation ORDER BY mesh_code COLLATE "C"',
        f"""SELECT count(*), count(*) FILTER (WHERE NOT ST_IsEmpty(geom)), round(sum(ST_Area(geom::geography)) / 1e6)
                     FROM {s}.substation_voronoi""",
    )


def old_voronoi_scripts(s, mclass, elig):
    a, b = io.StringIO(), io.StringIO()
    mclass.to_csv(a, index=False, header=False, lineterminator="\n")
    elig.to_csv(b, index=False, header=False, lineterminator="\n")
    return [
        f"""SET max_parallel_workers_per_gather=0;
DROP TABLE IF EXISTS {s}._vclass, {s}._velig, {s}._vregion, {s}._vland, {s}._vcells;
CREATE TABLE {s}._vclass(mesh_code text PRIMARY KEY, class_id int NOT NULL);
COPY {s}._vclass FROM STDIN WITH (FORMAT csv);
{a.getvalue()}\\.
CREATE TABLE {s}._velig(class_id int NOT NULL, utility text NOT NULL, station_id text NOT NULL);
COPY {s}._velig FROM STDIN WITH (FORMAT csv);
{b.getvalue()}\\.
CREATE TABLE {s}._vregion AS
  SELECT c.class_id, ST_UnaryUnion(ST_Collect(g.geom)) AS geom
    FROM {s}._vclass c JOIN canonical.mesh_grid g ON g.mesh_1km = c.mesh_code GROUP BY c.class_id;
CREATE TABLE {s}._vland AS
  SELECT r.class_id, ST_Subdivide(ST_CollectionExtract(ST_MakeValid(ST_Intersection(r.geom, l.geom)), 3), 128) AS geom
    FROM {s}._vregion r JOIN (SELECT ST_Subdivide(ST_MakeValid(geom), 128) AS geom FROM canonical.japan_land) l ON ST_Intersects(r.geom, l.geom);
CREATE INDEX ON {s}._vland USING gist(geom);
CREATE INDEX ON {s}._vland(class_id);""",
        f"""SET max_parallel_workers_per_gather=0;
CREATE TABLE {s}._vcells AS
  WITH pts AS (
    SELECT e.class_id, e.utility, e.station_id, m.geom FROM {s}._velig e
      JOIN {E}.substation_master m ON m.utility = e.utility AND m.station_id = e.station_id),
  one AS (SELECT class_id FROM pts GROUP BY class_id HAVING count(*) = 1),
  many AS (
    SELECT p.class_id, (ST_Dump(ST_VoronoiPolygons(ST_Collect(p.geom), 0.0,
             ST_Expand(ST_Envelope(ST_Collect(ST_Envelope(r.geom), ST_Envelope(ST_Collect(p.geom)))), 1.0)))).geom AS cell
      FROM pts p JOIN {s}._vregion r ON r.class_id = p.class_id
     WHERE p.class_id NOT IN (SELECT class_id FROM one) GROUP BY p.class_id, r.geom)
  SELECT p.class_id, p.utility, p.station_id, c.cell FROM many c JOIN pts p ON p.class_id = c.class_id AND ST_Contains(c.cell, p.geom)
  UNION ALL
  SELECT p.class_id, p.utility, p.station_id, ST_Expand(ST_Envelope(r.geom), 1.0) FROM pts p JOIN one USING (class_id) JOIN {s}._vregion r USING (class_id);
CREATE INDEX ON {s}._vcells USING gist(cell);
DROP TABLE IF EXISTS {s}.substation_voronoi;
CREATE TABLE {s}.substation_voronoi AS
  SELECT c.utility, c.station_id,
         ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(ST_Intersection(c.cell, l.geom))), 3)) AS geom
    FROM {s}._vcells c JOIN {s}._vland l ON l.class_id = c.class_id AND ST_Intersects(c.cell, l.geom)
   GROUP BY c.utility, c.station_id;
CREATE INDEX ON {s}.substation_voronoi USING gist(geom);
DROP TABLE {s}._vclass, {s}._velig, {s}._vregion, {s}._vland, {s}._vcells;
COMMENT ON TABLE {s}.substation_voronoi IS
 'Estimated service areas: Voronoi cells of the station points per region (land-grid component x prefecture set), clipped to the region and to canonical.japan_land, so no cell crosses a utility area or the sea beyond reach (#1240). build_substation_voronoi.py';""",
    ]


@pytest.mark.parametrize("schema", ["canonical", "exp_estimation"])
def test_voronoi_on_the_fixture_gives_what_main_gave(monkeypatch, schema):
    from dt.db import lock

    bm, _db, allocated, un = _allocation(monkeypatch)
    bv = importlib.import_module("dt.foundation.build_substation_voronoi")
    F.FakeDB(lambda t: F.mesh_serve(t, allocated, un), stdin=True).install(monkeypatch)
    mclass, elig, _keys = bv.regions(schema)
    db = F.FakeDB(lambda t: F.mesh_serve(t, allocated, un), stdin=True).install(monkeypatch)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(lock, "acquire_for_process", lambda tool: None)
    monkeypatch.setattr(sys, "argv", ["build_substation_voronoi.py", "--schema", schema, "--write"])
    assert bv.main() == 0
    assert len(db.inputs) == 7  # japan_land, meshes, allocation, stations, the two scripts, the summary
    # the quoted schema and register (read through build_mesh_allocation_v2.read_stations) written back as main wrote them
    quoted_master = f'"{E}"."substation_master"'
    _pin(f"voronoi_{schema}", F.sha("\n;;\n".join(s.replace(f'"{schema}".', f"{schema}.").replace(quoted_master, MASTER) for s in db.inputs)))
    # the two changes: the schema, from the command line, and the register are quoted identifiers
    alloc_read, summary = old_voronoi_reads(f'"{schema}"')
    assert db.inputs[2] == bm.READ + alloc_read and db.inputs[6] == bm.READ + summary
    assert db.inputs[3] == bm.READ + old_read_stations(quoted_master)
    assert f"JOIN {quoted_master} m ON" in db.inputs[5]
    assert [s.replace(quoted_master, MASTER) for s in db.inputs[4:6]] == old_voronoi_scripts(f'"{schema}"', mclass, elig)


# ── every template of slice 6b composed with the names its caller passes ─────────────────────────────────────────────────────────────────────
# A template that was the body of an f-string and is now a plain string keeps any {name} the f-string filled; psycopg's SQL.format then
# raises KeyError for it, but only when the script runs. Each module-level template of the slice's modules is listed with the names its
# composer passes (None: it goes to dt.db.bind alone and must hold no {field} at all); a field outside them fails, and so does a template
# the list misses.
SLICE_6B = [
    "dt.foundation.build_admin_simplified",
    "dt.foundation.build_isj_chomoku",
    "dt.foundation.build_mesh_allocation_v2",
    "dt.foundation.build_mesh_grid_national",
    "dt.foundation.build_pv_com_mesh",
    "dt.foundation.build_substation_voronoi",
    "dt.grid.features",
    "dt.grid.rebuild_mesh_1km",
]
RUN_ON_IMPORT = (  # scripts without a __main__ guard (they query or download when imported): their templates are read from the source
    "dt.foundation.build_admin_simplified",
    "dt.foundation.build_isj_chomoku",
    "dt.foundation.build_mesh_grid_national",
    "dt.foundation.build_pv_com_mesh",
)
VORONOI_NAMES = ("s", "master")  # build_substation_voronoi.names()
ALLOC_NAMES = ("alloc", "un", "master")  # build_mesh_allocation_v2.write_sql's names
TEMPLATES_6B = {
    ("dt.foundation.build_isj_chomoku", "CHOMOKU_SQL"): ("",),  # the VALUES list, one positional {}
    ("dt.foundation.build_isj_chomoku", "CITY_SQL"): ("",),
    ("dt.foundation.build_mesh_allocation_v2", "_ALLOCATION_SQL"): ALLOC_NAMES,
    ("dt.foundation.build_mesh_allocation_v2", "_UNALLOCATED_SQL"): ALLOC_NAMES,
    ("dt.foundation.build_mesh_allocation_v2", "_UNALLOCATED_END_SQL"): ALLOC_NAMES,
    ("dt.foundation.build_mesh_allocation_v2", "_LOG_SQL"): None,
    ("dt.foundation.build_mesh_grid_national", "BAND_COUNT_SQL"): None,
    ("dt.foundation.build_mesh_grid_national", "BAND_INSERT_SQL"): None,
    ("dt.foundation.build_pv_com_mesh", "MESH_SQL"): ("",),
    ("dt.foundation.build_pv_com_mesh", "YEARS_SQL"): None,                # #1684: the one-year check, no name passed
    ("dt.foundation.build_substation_voronoi", "_CLASSES_SQL"): VORONOI_NAMES,
    ("dt.foundation.build_substation_voronoi", "_ELIGIBLE_SQL"): VORONOI_NAMES,
    ("dt.foundation.build_substation_voronoi", "_REGIONS_SQL"): VORONOI_NAMES,
    ("dt.foundation.build_substation_voronoi", "_CELLS_SQL"): VORONOI_NAMES,
    ("dt.grid.features", "_INVARIANTS_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_BEFORE_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_DWELLING_COPY_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_CHECKS_BEFORE_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_WRITES_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_CHECKS_AFTER_SQL"): None,
    ("dt.grid.rebuild_mesh_1km", "_RECORD_SQL"): None,
}


def _module_assignments(module):
    """The module-level assignments of `module`'s source, by name."""
    tree = ast.parse((ROOT / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8"))
    return {t.id: node for node in tree.body if isinstance(node, ast.Assign) for t in node.targets if isinstance(t, ast.Name)}


def _template_text(module, name):
    """The template's value: a literal read from the source for a module that runs when imported, else the imported constant."""
    if module in RUN_ON_IMPORT:
        return ast.literal_eval(_module_assignments(module)[name].value)
    return getattr(importlib.import_module(module), name)


def test_every_template_of_slice_6b_is_listed():
    found = {(m, n) for m in SLICE_6B for n in _module_assignments(m) if n.endswith("_SQL")}
    assert found == set(TEMPLATES_6B)


@pytest.mark.parametrize(("module", "name"), sorted(TEMPLATES_6B))
def test_a_template_composes_with_the_names_its_caller_passes(module, name):
    import string

    from dt.db import sql

    text = _template_text(module, name)
    fields = {f for _lit, f, _spec, _conv in string.Formatter().parse(text) if f is not None}
    names = TEMPLATES_6B[(module, name)]
    if names is None:
        assert fields == set(), f"{name} goes to dt.db.bind alone but holds {sorted(fields)}"
        return
    assert fields and fields <= set(names), f"{name} takes {sorted(fields)}; its composer passes {sorted(names)}"
    positional = [sql.SQL("(1)")] if "" in names else []
    keywords = {n: sql.Identifier("x") for n in names if n}
    bind(sql.SQL(text).format(*positional, **keywords), ["v"] * text.count("%s") or None)  # raises on a name no one passes


def test_the_voronoi_register_is_composed_as_a_quoted_identifier():
    bv = importlib.import_module("dt.foundation.build_substation_voronoi")
    assert tuple(bv.names("exp_estimation")) == VORONOI_NAMES
    cells = bind(bv.db.sql.SQL(bv._CELLS_SQL).format(**bv.names("exp_estimation")))
    assert cells.count(f'JOIN "{E}"."substation_master" m ON') == 1


# ── dt/grid/features.py ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_features_apply_script(gf, tables, report):
    out = ["BEGIN;", "TRUNCATE grid.feature_report, " + ", ".join(f"grid.{t}" for t in gf.APPLY_TABLES) + ";"]
    for t, cols in gf.APPLY_TABLES.items():
        out.append(f"COPY grid.{t} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv);")
        out.append(gf._csv_block(tables[t], cols).rstrip("\n"))
        out.append("\\.")
    items = {**{f"rows_{t.split('_')[1]}": float(len(tables[t])) for t in gf.APPLY_TABLES}, **report}
    for item, value in items.items():
        out.append(f"INSERT INTO grid.feature_report (item, value) VALUES ('{item}', {float(value)!r});")
    out.append(gf._INVARIANTS_SQL)
    out.append("INSERT INTO grid.feature_report (item, value, note) VALUES ('loaded', 1, 'dt/grid/features.py --apply');")
    out.append("COMMIT;")
    return ("\n".join(out) + "\n").encode("utf-8")


def _feature_tables(gf):
    out = {}
    for t, cols in gf.APPLY_TABLES.items():
        rows = []
        for k in range(3):
            row = {}
            for j, c in enumerate(cols):
                if c == "mesh_code":
                    row[c] = f"5339460{k}1"
                elif c in ("native_resolution", "derivation"):
                    row[c] = ("250m", "nested_sum")[c == "derivation"]
                else:
                    row[c] = (k * 7 + j) * 0.5 if (k + j) % 4 else float("nan")
            rows.append(row)
        out[t] = pd.DataFrame(rows, columns=cols)
    return out


# the report's values as a load gives them: counts, sums with a fraction, a float repr cannot shorten, a large total
FEATURE_REPORT = {
    "census_orphan_meshes": 3,
    "census_orphan_population": 1234.5,
    "census_orphan_households": 0.1 + 0.2,
    "census_1km_population_total": 126146099.0,
    "dwelling_cells_outside_registry": 0,
    "landuse_n100_outside_registry": 1e20,
}


def test_grid_features_apply_script_is_main_byte_for_byte():
    gf = importlib.import_module("dt.grid.features")
    tables = _feature_tables(gf)
    script = gf.apply_script(tables, FEATURE_REPORT)
    _pin("features_apply", F.sha(script))
    assert script == old_features_apply_script(gf, tables, FEATURE_REPORT)


def test_grid_features_reads_are_main_byte_for_byte(monkeypatch):
    gf = importlib.import_module("dt.grid.features")
    db = F.FakeDB(F.select_serve).install(monkeypatch)
    frames = [
        gf._stored_from_db("census_dwelling_mesh_1km", ["detached_hh", "total_hh"]),
        gf._stored_from_db("landuse_mesh_1km", ["n100", *gf.LANDUSE_COLS]),
        *gf._census_climate_from_db(),
    ]
    _pin("features_frames", F.sha("".join(F.frame_sha(f) for f in frames)))
    assert db.sent == [
        "SELECT mesh_1km, detached_hh, total_hh FROM public_data.census_dwelling_mesh_1km",
        "SELECT mesh_1km, n100, " + ", ".join(gf.LANDUSE_COLS) + " FROM public_data.landuse_mesh_1km",
        "SELECT mesh_1km, population, households FROM public_data.census_mesh_1km",
        "SELECT mesh_1km, " + ", ".join(gf.CLIMATE_COLS) + " FROM public_data.climate_mesh_1km",
    ]


# ── dt/grid/rebuild_mesh_1km.py ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_rebuild_apply_script(rb, rebuilt_lu, rebuilt_dw):
    LANDUSE, DWELLING, LANDUSE_COLUMNS = "public_data.landuse_mesh_1km", "public_data.census_dwelling_mesh_1km", rb.LANDUSE_COLUMNS
    _LU_DDL = ", ".join(f"{c} int" for c in LANDUSE_COLUMNS)
    _LU_SET = ", ".join(f"{c} = s.{c}" for c in LANDUSE_COLUMNS)
    lu_csv = rb._csv(rebuilt_lu, ["mesh_1km", *LANDUSE_COLUMNS])
    dw_csv = rb._csv(rebuilt_dw, ["mesh_1km", "total_hh"])
    checks_before = f"""
CREATE TEMP TABLE _before ON COMMIT DROP AS
  SELECT md5(string_agg(mesh_1km || ':' || coalesce(detached_hh::text, 'NULL'), ',' ORDER BY mesh_1km)) AS h, count(*) AS n
    FROM {DWELLING};
CREATE TEMP TABLE _lu (mesh_1km text PRIMARY KEY, {_LU_DDL}) ON COMMIT DROP;
COPY _lu (mesh_1km, {", ".join(LANDUSE_COLUMNS)}) FROM STDIN WITH (FORMAT csv);
{lu_csv}
\\.
CREATE TEMP TABLE _dw (mesh_1km text PRIMARY KEY, total_hh int) ON COMMIT DROP;
COPY _dw (mesh_1km, total_hh) FROM STDIN WITH (FORMAT csv);
{dw_csv}
\\.
DO $$
DECLARE bad bigint;
BEGIN
  SELECT count(*) INTO bad FROM {LANDUSE} l FULL JOIN _lu s USING (mesh_1km) WHERE l.mesh_1km IS NULL OR s.mesh_1km IS NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: the land-use key sets differ (% meshes on one side only)', bad; END IF;
  SELECT count(*) INTO bad FROM {LANDUSE} l JOIN _lu s USING (mesh_1km)
   WHERE {" OR ".join(f"l.{c} IS DISTINCT FROM 2 * s.{c}" for c in LANDUSE_COLUMNS)};
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % land-use rows are not exactly twice the rebuilt values; refusing to touch the table', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} d FULL JOIN _dw s USING (mesh_1km) WHERE d.mesh_1km IS NULL OR s.mesh_1km IS NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: the dwelling key sets differ (% meshes on one side only)', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} WHERE total_hh IS NOT NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: total_hh is already filled on % rows; refusing to overwrite', bad; END IF;
END $$;
"""
    writes = f"""
UPDATE {LANDUSE} l SET {_LU_SET} FROM _lu s WHERE l.mesh_1km = s.mesh_1km;
UPDATE {DWELLING} d SET total_hh = s.total_hh FROM _dw s WHERE d.mesh_1km = s.mesh_1km;
"""
    checks_after = f"""
DO $$
DECLARE bad bigint; b record; a_h text; a_n bigint;
BEGIN
  SELECT h, n INTO b FROM _before;
  SELECT md5(string_agg(mesh_1km || ':' || coalesce(detached_hh::text, 'NULL'), ',' ORDER BY mesh_1km)), count(*) INTO a_h, a_n FROM {DWELLING};
  IF a_h IS DISTINCT FROM b.h OR a_n <> b.n THEN
    RAISE EXCEPTION 'rebuild: detached_hh changed (checksum % before, % after); it must stay byte-identical', b.h, a_h;
  END IF;
  SELECT count(*) INTO bad FROM {LANDUSE} WHERE n100 > 100 OR n100 <> paddy + agri + forest + waste + building + road + rail + other + water + beach + sea + golf;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % land-use rows hold more than 100 cells or classes that do not sum to n100', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} d JOIN _dw s USING (mesh_1km) WHERE d.total_hh IS DISTINCT FROM s.total_hh;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % total_hh values differ from the rebuilt ones', bad; END IF;
  RAISE NOTICE 'rebuild: detached_hh checksum % unchanged over % rows', a_h, a_n;
END $$;
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, owner, usage)
VALUES ('public_data', 'landuse_mesh_1km', '{rb._LANDUSE_DESCRIPTION}', 'rebuild_mesh_1km', 'public', 'platform', 'reference'),
       ('public_data', 'census_dwelling_mesh_1km', '{rb._DWELLING_DESCRIPTION}', 'rebuild_mesh_1km', 'public', 'platform', 'reference')
ON CONFLICT (schema_name, table_name) DO UPDATE SET description = EXCLUDED.description, usage = EXCLUDED.usage, updated_at = now();
INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
  ('dt/grid/rebuild_mesh_1km.py', '{LANDUSE}', 'counts rebuilt from the raw files (were exactly doubled)', 'D28, IWA-154: n100 was 200 on every row; stored / rebuilt 2.0000 on all differing values'),
  ('dt/grid/rebuild_mesh_1km.py', '{DWELLING}', 'total_hh filled from the raw files; detached_hh unchanged (checksum proved)', 'D28, IWA-154: total_hh was NULL on every row (the ingest searched for a label the files do not have)');
"""
    return ("BEGIN;\n" + checks_before + writes + checks_after + "COMMIT;\n").encode("utf-8")


def _rebuild_frames(rb):
    import numpy as np

    codes = ["53390001", "53390002", "53390003"]
    lu = pd.DataFrame({"mesh_1km": codes, **{c: [float(3 * k + j) for k in range(3)] for j, c in enumerate(rb.LANDUSE_COLUMNS)}})
    dw = pd.DataFrame({"mesh_1km": codes, "detached_hh": [4.0, 5.0, 6.0], "total_hh": [7.0, np.nan, 9.4]})
    return lu, dw


def test_rebuild_mesh_1km_apply_script_is_main_byte_for_byte():
    rb = importlib.import_module("dt.grid.rebuild_mesh_1km")
    lu, dw = _rebuild_frames(rb)
    script = rb.apply_script(lu, dw)
    _pin("rebuild_apply", F.sha(script))
    assert script == old_rebuild_apply_script(rb, lu, dw)
    assert rb.LANDUSE == "public_data.landuse_mesh_1km" and rb.DWELLING == "public_data.census_dwelling_mesh_1km"


def test_rebuild_mesh_1km_reads_are_main_byte_for_byte(monkeypatch):
    rb = importlib.import_module("dt.grid.rebuild_mesh_1km")
    db = F.FakeDB(F.select_serve).install(monkeypatch)
    lu, dw = rb._stored_from_db()
    _pin("rebuild_frames", F.sha(F.frame_sha(lu) + F.frame_sha(dw)))
    assert db.sent == [
        f"SELECT mesh_1km, {', '.join(rb.LANDUSE_COLUMNS)} FROM public_data.landuse_mesh_1km",
        "SELECT mesh_1km, detached_hh, total_hh FROM public_data.census_dwelling_mesh_1km",
    ]
