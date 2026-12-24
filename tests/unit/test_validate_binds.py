"""The validator's nine readers and writers bind their values (#345, slice 5 of docs/proposals/2026-12-15_db_client_psycopg.md, third part): level 1 of the plan's proof.

For every statement converted in dt/validate, the text sent (dt.db.bind, what `text`, `frame` and psql receive) is compared with the text the old code built
by interpolation, for the values production passes: the ten utility codes, FY2024, the run-id prefixes (`stage2_pvaware_fy2024_`, `stage2_pvaware`,
`v5r_reconciled_fy2024_`). The old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names
the change:

- a hand-quoted `IN ('a','b')` list is now one array, `= ANY('{a,b}')`: the station keys of station_scores.load_estimate, and the prefectures and voltage
  classes of coverage_reconcile;
- t2_capture's winter pattern `'%\\_winter'` is now bound, and psycopg writes a value with a backslash as an E-string: ` E'%\\\\_winter'`, the same pattern.

Every other statement is the same text, byte for byte. The scorer (station_scores) is also driven end to end on a fixed fixture
(tests/unit/validate_scorer_fixture.py): its frames are compared exactly with main's loaders on that fixture, and its scores and labels are pinned
to what the code on main gave. No database."""

import ast
import importlib
import pathlib
import sys

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

import validate_scorer_fixture as F  # noqa: E402

from dt import db  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  (the estimates schema, named once: the naming registry retires its spelling)
from dt.validate import apply_h0_registry as A  # noqa: E402
from dt.validate import publish_capture as pc  # noqa: E402
from dt.validate import station_scores as S  # noqa: E402
from dt.validate import t2_capture as t2  # noqa: E402
from dt.validate import truth_completeness as tc  # noqa: E402
from dt.validate import uncertainty_band as ub  # noqa: E402

UTILITIES = ["HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA"]
FY = 2024
RUN_PREFIX = "stage2_pvaware_fy2024_"


def _any(values):
    """The array a list binds to, unquoted elements: what `= ANY(%s)` reads for the values of these tests."""
    return "= ANY('{" + ",".join(values) + "}')"


class Frames:
    """Stands in for dt.db.frame: records the statement as sent and serves the rows of the first marker found in it (as text, as dt.db does)."""

    def __init__(self, rules=()):
        self.rules, self.sent = list(rules), []

    def __call__(self, sql, names, num=(), options=None, *, params=None):
        text = bind(sql, params)
        self.sent.append(text)
        rows = next((r for marker, r in self.rules if marker in text), [])
        df = pd.DataFrame(rows, columns=list(names), dtype=str)
        for c in num:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df


# ── dt/validate/station_scores.py: the statements, and the scorer on a fixed fixture ──────────────────────────────────────────────────────────
def old_truth(U):
    return f"""SELECT equipment_name, to_char(ts,'YYYY-MM-DD HH24:00'), sum(flow_mw)
                      FROM validation.flow_lt_truth WHERE utility='{U}' AND fiscal_year=2024
                      GROUP BY 1,2"""


OLD_TEPCO_TRUTH = """SELECT station_norm, to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                     FROM validation.tepco_bank_fy2024_full"""


def old_estimate(U, keys, run_clause):
    ks = "','".join(pd.Index(keys).str.replace("'", "''"))
    return f"""SELECT station_id, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw
                  FROM {E}.estimated_demand
                  WHERE fiscal_year = 2024 AND utility='{U}' AND {run_clause} AND station_id IN ('{ks}')"""


OLD_COMPLETENESS = """SELECT utility, key, n_bank::text, coalesce(units::text, ''),
                         CASE complete WHEN true THEN 't' WHEN false THEN 'f' ELSE '' END
                  FROM validation.truth_completeness
                  ORDER BY utility COLLATE "C", key COLLATE "C", n_bank, units, complete"""


@pytest.mark.parametrize("U", UTILITIES)
def test_station_scores_truth_binds_the_utility_with_the_same_text(monkeypatch, U):
    fake = Frames()
    monkeypatch.setattr(db, "frame", fake)
    assert S.load_truth(U) is None  # no rows served
    assert fake.sent == [OLD_TEPCO_TRUTH if U == "TEPCO" else old_truth(U)]


@pytest.mark.parametrize("U", UTILITIES)
@pytest.mark.parametrize(
    "how, clause",
    [
        (dict(run_id=RUN_PREFIX + "kansai"), f"run_id = '{RUN_PREFIX}kansai'"),  # h0_rescore: one published run
        (dict(run_prefix="stage2_pvaware"), "run_id LIKE 'stage2_pvaware%'"),  # gen_val_daily_fy2024: the recorded prefix
    ],
)
def test_station_scores_estimate_binds_the_run_and_lists_the_keys_as_one_array_on_purpose(monkeypatch, U, how, clause):
    keys = ["Alpha", "Delta1", "OHara"]
    fake = Frames()
    monkeypatch.setattr(db, "frame", fake)
    S.load_estimate(U, pd.Index(keys), **how)
    old = old_estimate(U, keys, clause)
    # the one change: the hand-quoted IN list is now = ANY('{...}'), the same keys in the same order
    assert fake.sent == [old.replace("IN ('Alpha','Delta1','OHara')", _any(keys))]


def test_station_scores_a_key_with_an_apostrophe_is_one_array_element():
    assert bind("station_id = ANY(%s)", [["O'Hara", "a b"]]) == """station_id = ANY('{O''Hara,"a b"}')"""


def test_station_scores_estimate_takes_exactly_one_of_a_run_and_a_prefix():
    with pytest.raises(ValueError):
        S.load_estimate("TEPCO", ["a"])
    with pytest.raises(ValueError):
        S.load_estimate("TEPCO", ["a"], run_id="r", run_prefix="p")


def test_station_scores_completeness_is_the_same_text(monkeypatch):
    fake = Frames([("truth_completeness", F.completeness_rows())])
    monkeypatch.setattr(db, "frame", fake)
    S.load_completeness()
    assert fake.sent == [OLD_COMPLETENESS]


def old_load_truth(frame, U):
    """station_scores.load_truth as it was on main, its qdf the fake frame: the old statement, the same reshaping."""
    tru = frame(OLD_TEPCO_TRUTH if U == "TEPCO" else old_truth(U), ["nm", "ts", "mw"], ["mw"])
    if tru.empty:
        return None
    tru["key"] = tru.nm.map(S.norm2)
    tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
    tw.index = pd.to_datetime(tw.index)
    return tw.reindex(S.IDX)


def old_load_estimate(frame, U, keys, run_clause):
    """station_scores.load_estimate as it was on main, its qdf the fake frame."""
    est = frame(old_estimate(U, keys, run_clause), ["key", "ts", "mw"], ["mw"])
    ew = est.pivot_table(index="ts", columns="key", values="mw", aggfunc="first")
    ew.index = pd.to_datetime(ew.index)
    return ew.reindex(S.IDX)


# What the code on main gave on the fixture, recorded before the change: the sha256 of the completeness map (text only), and every score (rounded,
# as the scorer rounds them). The truth and estimate frames are not pinned by hash: the fixture's series come from np.sin and np.cos, whose last bit
# can differ between CPUs (NumPy's SIMD paths), so a hash of their full-precision text holds on one runner and not another. They are compared exactly,
# in the same process, with main's loaders (old_load_truth, old_load_estimate) on the same fixture.
MAIN_COMPMAP = "fff96a6f331a718942bc2c0eb2721eb42ebc0fe74e730fa0b9b6722e656da318"
ALPHA = {"r": 0.997, "ape": 10.0, "mq": "station", "em": 11.0, "pk": 11.9, "pkm": 1, "spk": 11.9, "wpk": 11.9, "lfe": 0.655, "lft": 0.667,
         "cv_rmse": 10.5, "n_hours": 8759, "masked_hours": 1}
DELTA1 = {"r": 0.999, "ape": 0.0, "em": 13.0, "pk": 1.5, "pkm": 0, "spk": 1.7, "wpk": 0.3, "lfe": 0.644, "lft": 0.634,
          "cv_rmse": 2.2, "n_hours": 8760, "masked_hours": 0}
MAIN = {
    "KANSAI": dict(
        run=dict(run_id=RUN_PREFIX + "kansai"),
        clause=f"run_id = '{RUN_PREFIX}kansai'",
        scores={
            "Alpha": ALPHA,
            "Bravo": {"r": 1.0, "ape": 1.7, "mq": "partial", "em": 5.9, "pk": 4.1, "pkm": 1, "spk": 4.1, "wpk": 2.8, "lfe": 0.724, "lft": 0.706,
                      "cv_rmse": 2.7, "n_hours": 8760, "masked_hours": 0},
            "Delta1": dict(DELTA1, mq="partial"),
            "OHara": {"r": 1.0, "ape": 0.0, "mq": "partial", "em": 7.6, "pk": 0.0, "pkm": 1, "spk": 0.0, "wpk": 0.0, "lfe": 0.632, "lft": 0.632,
                      "cv_rmse": 0.0, "n_hours": 6260, "masked_hours": 0},
        },
    ),
    "TEPCO": dict(
        run=dict(run_prefix="stage2_pvaware"),
        clause="run_id LIKE 'stage2_pvaware%'",
        scores={"Alpha": ALPHA, "Delta1": dict(DELTA1, mq="station")},
    ),
}


@pytest.mark.parametrize("U", list(MAIN))
def test_the_scorer_on_the_fixture_gives_what_main_gave(monkeypatch, U):
    fake = F.FakeFrame()
    monkeypatch.setattr(db, "frame", fake)
    compmap = S.load_completeness()
    assert F.digest(pd.Series({str(k): v for k, v in compmap.items()}, dtype=object)) == MAIN_COMPMAP
    tw = S.load_truth(U)
    ew = S.load_estimate(U, tw.columns, **MAIN[U]["run"])
    # main's loaders on the same fixture, in this process: the frames are the same, value for value and label for label
    clause = MAIN[U]["clause"]
    old_tw = old_load_truth(F.FakeFrame(), U)
    pd.testing.assert_frame_equal(tw, old_tw, check_exact=True)
    pd.testing.assert_frame_equal(ew, old_load_estimate(F.FakeFrame(), U, old_tw.columns, clause), check_exact=True)
    scores, masked = F.score(U, tw, ew, compmap)
    assert scores == MAIN[U]["scores"]
    assert list(scores) == list(MAIN[U]["scores"])  # the same stations, in the same order
    assert masked == {"rows": 1, "stations": 1}
    # the statements sent: the old text, but for the key list, now one array (named above)
    keys = list(tw.columns)
    est = old_estimate(U, keys, clause).replace("IN ('" + "','".join(keys) + "')", _any(keys))
    assert fake.sent == [OLD_COMPLETENESS, OLD_TEPCO_TRUTH if U == "TEPCO" else old_truth(U), est]


# ── dt/validate/h0_rescore.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_published_runs():
    return f"""SELECT utility, run_id, git_commit FROM {E}.estimation_run
                   WHERE is_published AND run_id LIKE '{RUN_PREFIX}%' ORDER BY utility"""


def old_z_layers(run_id):
    return f"""SELECT station_id, src FROM {E}.estimated_demand
                WHERE fiscal_year = 2024 AND run_id='{run_id}' AND ts='2024-04-01 00:00:00' ORDER BY 1"""


def old_monthly_blind(U, run_id):
    return [
        f"""SELECT to_char(ts,'YYYY-MM-DD HH24:00'), sum(demand_net_mw), count(*)
                  FROM {E}.estimated_demand WHERE fiscal_year = 2024 AND run_id='{run_id}'
                  GROUP BY 1 ORDER BY 1""",
        f"""SELECT count(DISTINCT station_id) FROM {E}.estimated_demand
                       WHERE fiscal_year = 2024 AND run_id='{run_id}'""",
        f"""SELECT year_month::text, sum(demand_gwh) FROM public_data.area_demand_by_voltage
                  WHERE utility='{U}' AND voltage_class IN ('high','low')
                    AND year_month>='2024-04-01' AND year_month<'2025-04-01'
                  GROUP BY 1 ORDER BY 1""",
    ]


@pytest.fixture
def h0(monkeypatch):
    """h0_rescore, imported with dt.db.frame faked (it binds through `from dt.db import frame`)."""
    fake = Frames(
        [
            (f"{E}.estimation_run", [(u, RUN_PREFIX + u.lower(), "c") for u in UTILITIES]),
            ("sum(demand_net_mw), count(*)", [("2024-04-01 00:00", "1", "1")]),
            ("count(DISTINCT station_id)", [("1",)]),
        ]
    )
    monkeypatch.setattr(db, "frame", fake)
    sys.modules.pop("dt.validate.h0_rescore", None)
    mod = importlib.import_module("dt.validate.h0_rescore")
    monkeypatch.setattr(mod, "frame", fake)
    yield mod, fake
    sys.modules.pop("dt.validate.h0_rescore", None)


@pytest.mark.parametrize("U", UTILITIES)
def test_h0_rescore_binds_the_prefix_the_run_and_the_utility_with_the_same_text(h0, U):
    mod, fake = h0
    rid = RUN_PREFIX + U.lower()
    mod.published_runs()
    mod.z_layers(rid)
    mod.monthly_blind(U, rid)
    assert fake.sent == [old_published_runs(), old_z_layers(rid), *old_monthly_blind(U, rid)]


# ── dt/validate/apply_h0_registry.py ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _old_published(alias=""):
    a = f"{alias}." if alias else ""
    return f"{a}is_published AND left({a}run_id, {len(A.RUN_PREFIX)}) = '{A.RUN_PREFIX}'"


def _old_lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def old_read_registry():
    cols = ", ".join(f"coalesce(metrics->>'{k}', '')" for k in A.KEYS)
    return f"SELECT run_id, utility, {cols} FROM {E}.estimation_run " f"WHERE {_old_published()} ORDER BY run_id"


def old_apply_sql(entries):
    import json

    by_run = {}
    for e in entries:
        old, new = by_run.setdefault(e["run_id"], ({}, {}))
        old[e["key"]], new[e["key"]] = e["old"], e["new"]

    def js(d):
        return _old_lit(json.dumps(d, sort_keys=True)) + "::jsonb"

    pairs = ",\n        ".join(f"({_old_lit(rid)}, {js(o)}, {js(n)})" for rid, (o, n) in sorted(by_run.items()))
    news = ",\n        ".join(f"({_old_lit(rid)}, {js(n)})" for rid, (_, n) in sorted(by_run.items()))
    n_rows = A.EXPECTED_ROWS
    return f"""DO $apply$
DECLARE n_rows int; n_set int;
BEGIN
  SELECT count(*) INTO n_rows FROM {E}.estimation_run WHERE {_old_published()};
  IF n_rows <> {n_rows} THEN
    RAISE EXCEPTION 'expected {n_rows} published rows, found %; nothing written', n_rows;
  END IF;
  UPDATE {E}.estimation_run AS r
     SET metrics = r.metrics || v.new
    FROM (VALUES
        {pairs}) AS v(run_id, old, new)
   WHERE r.run_id = v.run_id AND {_old_published("r")}
     AND (r.metrics @> v.old OR r.metrics = '{{}}'::jsonb);
  GET DIAGNOSTICS n_set = ROW_COUNT;
  IF n_set <> {n_rows} THEN
    RAISE EXCEPTION 'would change %% rows, not {n_rows}: a stored value no longer matches the backup; nothing written', n_set;
  END IF;
END
$apply$;
SELECT count(*) FROM {E}.estimation_run AS r
  JOIN (VALUES
        {news}) AS v(run_id, new) ON r.run_id = v.run_id
 WHERE r.metrics @> v.new""".replace("%%", "%")


def _entries():
    old = {"monthly_blind_cv": 0.135, "monthly_blind_ratio_med": 0.949, "monthly_blind_min": 0.797, "monthly_blind_max": 1.239}
    new = {"monthly_blind_cv": 0.099, "monthly_blind_ratio_med": 1.071, "monthly_blind_min": 0.905, "monthly_blind_max": 1.28}
    return [
        dict(run_id=A.RUN_PREFIX + u.lower(), utility=u, key=k, n_stations="100", old=old[k], new=new[k]) for u in UTILITIES for k in A.KEYS
    ]


def test_apply_h0_registry_reads_the_registry_with_the_same_text(monkeypatch):
    fake = Frames()
    monkeypatch.setattr(A, "db", type("FakeDB", (), {"frame": staticmethod(fake)}))
    assert A.read_registry() == []
    assert fake.sent == [old_read_registry()]


def test_apply_h0_registry_binds_the_run_ids_and_json_with_the_same_text():
    statement, params = A.apply_sql(_entries())
    assert bind(statement, params) == old_apply_sql(_entries())
    # the run ids and the JSON are values, never in the statement; the RAISE placeholders are bound as single percent signs
    assert A.RUN_PREFIX not in statement and "monthly_blind_cv" not in statement
    assert bind(statement, params).count("found %;") == 1 and "change % rows" in bind(statement, params)


# ── dt/validate/coverage_reconcile.py: it runs its queries when imported, so it is imported with dt.db.text faked ────────────────────────────────
def old_coverage(u, prefs, occ, H=8760.0, Y0="2024-04-01", Y1="2025-04-01"):
    inl = ",".join("'" + p + "'" for p in prefs)
    meti = f"""SELECT coalesce(round(sum(demand_mwh)/{H}),0) FROM public_data.meti_demand_stats
        WHERE table_source='6-1' AND year_month>='{Y0}' AND year_month<'{Y1}'
          AND split_part(municipality_name,' ',1) IN ({inl})"""
    pvrev = f"""SELECT coalesce(round(sum(pv_reverse_mwh)/{H}),0) FROM public_data.meti_demand_stats
        WHERE table_source='6-2' AND year_month>='{Y0}' AND year_month<'{Y1}'
          AND split_part(municipality_name,' ',1) IN ({inl})"""

    def egc(cls):
        return f"""SELECT coalesce(round(sum(demand_gwh)*1000/{H}),0) FROM public_data.area_demand_by_voltage
            WHERE utility='{u}' AND voltage_class IN ({cls}) AND year_month>='{Y0}' AND year_month<'{Y1}'"""

    return [
        meti,
        pvrev,
        egc("'high','low'"),
        egc("'extra_high'"),
        f"SELECT coalesce(round(avg(demand_mw)),0) FROM public_data.occto_supply_demand WHERE area_code={occ} AND ts>='{Y0}' AND ts<'{Y1}'",
        f"SELECT coalesce(round(avg(pv_actual_mw)),0) FROM public_data.occto_supply_demand WHERE area_code={occ} AND ts>='{Y0}' AND ts<'{Y1}'",
        f"""SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(demand_net_mw) m
        FROM {E}.estimated_demand WHERE fiscal_year = 2024 AND utility='{u}' AND run_id LIKE 'stage2_pvaware%'
        GROUP BY station_id) t""",
        f"""SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(demand_gross_mw) m
        FROM {E}.estimated_demand WHERE fiscal_year = 2024 AND utility='{u}' AND run_id LIKE 'stage2_pvaware%'
        GROUP BY station_id) t""",
        f"""SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(pv_mw) m
        FROM {E}.estimated_demand WHERE fiscal_year = 2024 AND utility='{u}' AND run_id LIKE 'stage2_pvaware%'
        GROUP BY station_id) t""",
        f"SELECT count(DISTINCT station_id) FROM {E}.estimated_demand WHERE fiscal_year = 2024 AND utility='{u}'",
        f"""SELECT coalesce(round(avg(greatest(p.pv_potential_mw - coalesce(c.pv_curtail_mw,0),0))),0)
        FROM {E}.pv_regional_gen p
        LEFT JOIN public_data.pv_curtailment c ON c.utility=p.utility AND c.ts=p.ts
        WHERE p.utility='{u}' AND p.ts>='{Y0}' AND p.ts<'{Y1}'""",
    ]


def test_coverage_reconcile_binds_its_values_and_lists_as_arrays_on_purpose(monkeypatch):
    sent = []

    def text(sql, options=None, *, params=None):
        sent.append(bind(sql, params))
        return "100"

    monkeypatch.setattr(db, "text", text)
    sys.modules.pop("dt.validate.coverage_reconcile", None)
    try:
        cov = importlib.import_module("dt.validate.coverage_reconcile")
    finally:
        sys.modules.pop("dt.validate.coverage_reconcile", None)
    assert list(cov.PREF) == UTILITIES and sorted(cov.out["areas"]) == sorted(UTILITIES)
    per = len(sent) // len(UTILITIES)
    assert per == 11 and len(sent) == per * len(UTILITIES)
    for i, u in enumerate(UTILITIES):
        prefs = cov.PREF[u]
        old = old_coverage(u, prefs, cov.OCC[u])
        inl = "IN (" + ",".join("'" + p + "'" for p in prefs) + ")"
        # the changes: the prefecture list and the voltage classes are one array each, = ANY('{...}')
        want = [s.replace(inl, _any(prefs)) for s in old[:2]]
        want += [old[2].replace("IN ('high','low')", _any(["high", "low"])), old[3].replace("IN ('extra_high')", _any(["extra_high"]))]
        want += old[4:]
        assert sent[i * per : (i + 1) * per] == want
    # one name per figure (#2033): the aliases are gone, the names they repeated stay
    aliases = {"gold_capture_pct", "gold_capture_corr_pct", "corrected", "dist_demand_mw", "our_net_corr_mw", "meti_demand_mw", "meti_pv_rev_mw", "occto_demand_mw", "coverage_gap_mw"}
    kept = {"capture_pct", "egc_hl_mw", "our_net_mw", "meti_total_mw", "pv_rev_mw", "occto_mw", "egc_xh_mw"}
    for area in cov.out["areas"].values():
        assert not aliases & area.keys() and kept <= area.keys()


# ── dt/validate/publish_capture.py ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_update(u, capture, champion):
    return f"""UPDATE {E}.estimation_run SET t2_capture_pct={int(capture)}
              WHERE utility='{u}' AND (run_id = '{champion}' OR run_id LIKE 'v5r_reconciled_fy2024_%')"""


def old_log(n):
    return f"""INSERT INTO canonical.correction_log(actor,target,action,reason)
          VALUES ('publish_capture.py','estimation_run.t2_capture_pct','refresh from coverage_reconcile ({n} areas)',
                  'the published capture, from the one measuring instrument shared with the map table; moved out of sync_canonical.py (issue 1751)')"""


def test_publish_capture_binds_the_capture_utility_and_runs_with_the_same_text():
    areas = {u: {"capture_pct": 90 + i} for i, u in enumerate(UTILITIES)}
    champions = {u: RUN_PREFIX + u.lower() for u in UTILITIES}
    got = pc.update_statements(areas, champions)
    assert [bind(s, p) for _, s, p in got] == [old_update(u, areas[u]["capture_pct"], champions[u]) for u in UTILITIES]
    assert "v5r_reconciled_fy2024_" not in pc.UPDATE_SQL  # the reconciled-run pattern is a value
    assert bind(pc.LOG_SQL, [f"refresh from coverage_reconcile ({len(got)} areas)"]) == old_log(len(got))


# ── dt/validate/t2_capture.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def old_est_mean(utility):
    return (
        f"SELECT avg(s) FROM (SELECT ts, sum(demand_mw) s FROM {E}.estimated_demand "
        f"WHERE utility='{utility}' AND run_id NOT LIKE '%\\_winter' GROUP BY ts) t"
    )


def old_occto(area_code, week):
    W0 = pd.Timestamp(week)
    return (
        f"SELECT avg(area_demand_mwh) FROM raw_data.occto_area_demand WHERE area_code={area_code} "
        f"AND ts>='{W0.date()}' AND ts<'{(W0 + pd.Timedelta(days=7)).date()}'"
    )


def old_meti(prefs, month):
    like = " OR ".join(f"municipality_name LIKE '{p}%'" for p in prefs)
    return (
        f"SELECT sum(demand_mwh) FROM public_data.meti_demand_stats "
        f"WHERE table_source='6-1' AND year_month=DATE '{month}' AND ({like})"
    )


@pytest.fixture
def t2_sent(monkeypatch):
    sent = []

    def psql(s):
        sent.append(s)
        return "1000"

    monkeypatch.setattr(t2, "psql", psql)
    return sent


@pytest.mark.parametrize("U", UTILITIES)
def test_t2_capture_binds_the_utility_month_and_patterns(t2_sent, U):
    cfg = t2.AREA_SOURCES[U]
    t2.est_mean(U)
    t2.area_mean_meti(cfg["prefs"], cfg["month"])
    t2.area_mean_occto(3, "2024-08-01")  # no area is configured for OCCTO today; the reader stays, bound
    est, meti, occto = t2_sent
    # the one change: the winter pattern is bound whole, and psycopg writes a value with a backslash as an E-string; the pattern is the same
    assert est == old_est_mean(U).replace("NOT LIKE '%\\_winter'", "NOT LIKE  E'%\\\\_winter'")
    assert meti == old_meti(cfg["prefs"], cfg["month"])  # DATE %s and each prefecture pattern, the same text
    assert occto == old_occto(3, "2024-08-01")


# ── dt/validate/stage2_monthly_blend.py: every statement that takes the utility, read from the module's source ──────────────────────────────────
STAGE2 = ROOT / "dt" / "validate" / "stage2_monthly_blend.py"


def old_stage2(U):
    return [
        f"""SELECT to_char(p.ts,'YYYY-MM-DD HH24:00'),
                       greatest(p.pv_potential_mw - coalesce(c.pv_curtail_mw,0), 0)
                FROM {E}.pv_regional_gen p
                LEFT JOIN public_data.pv_curtailment c ON c.utility=p.utility AND c.ts=p.ts
                WHERE p.utility='{U}' AND p.ts>='2024-04-01' AND p.ts<'2025-04-01'""",
        f"""SELECT coalesce(m.station_name, m.station_id),
           sum(a.weight*coalesce(c.households,0)
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) hh,
           sum(a.weight*coalesce(e.emp_manu,0)
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) manu,
           sum(a.weight*(coalesce(e.emp_total,0)-coalesce(e.emp_manu,0))
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) tert
      FROM canonical.mesh_substation_allocation a
      JOIN {E}.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
      LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km=a.mesh_code
      LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
      WHERE a.utility='{U}' GROUP BY 1
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C" """,
        f"""SELECT coalesce(m.station_name, m.station_id), m.station_id, coalesce(p.pv_total_kw,0)/1000.0
      FROM canonical.substation_pv p JOIN {E}.substation_master m
        ON m.utility=p.utility AND m.station_id=p.station_id WHERE p.utility='{U}'
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C", m.station_id COLLATE "C" """,
        f"""SELECT name, national_id, coalesce(equip_mw,0) emw, coalesce(opcap_mw,0) omw,
                       coalesce(sec_kv,'') sec FROM canonical.haihen_roster
                WHERE utility='{U}' AND (coalesce(equip_mw,0)>0 OR coalesce(opcap_mw,0)>0)
                ORDER BY national_id, name COLLATE "C" """,
        f"""SELECT equipment_id, equipment_name, flow_positive_dir,
                        to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                 FROM public_data.flow_estimation_input
                 WHERE utility='{U}' AND fiscal_year=2024 AND equipment_type='line'""",
        f"""SELECT year_month::text, sum(demand_gwh) FROM public_data.area_demand_by_voltage
                      WHERE utility='{U}' AND voltage_class IN ('high','low')
                        AND year_month>='2024-04-01' AND year_month<'2025-04-01' GROUP BY 1 ORDER BY 1""",
        f"""WITH b AS (SELECT equipment_name, count(DISTINCT equipment_id) nb
                                FROM validation.flow_lt_truth WHERE utility='{U}' AND fiscal_year=2024 GROUP BY 1)
                              SELECT f.equipment_name, to_char(f.ts,'YYYY-MM-DD HH24:00'), sum(f.flow_mw)
                              FROM validation.flow_lt_truth f JOIN b ON b.equipment_name=f.equipment_name
                              WHERE f.utility='{U}' AND f.fiscal_year=2024
                              GROUP BY 1,2 ORDER BY f.equipment_name COLLATE "C", 2""",
        f"""SELECT name, coalesce(units,0) FROM canonical.haihen_roster WHERE utility='{U}'
                             ORDER BY national_id, name COLLATE "C" """,
        f"""SELECT equipment_name, count(DISTINCT equipment_id) FROM validation.flow_lt_truth
                             WHERE utility='{U}' AND fiscal_year=2024 GROUP BY 1 ORDER BY equipment_name COLLATE "C" """,
    ]


def _stage2_bound_statements():
    """The module's statements with a placeholder, in source order, with the number of values each takes; each takes only the utility."""
    tree = ast.parse(STAGE2.read_text(encoding="utf-8"))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "%s" in n.value]


@pytest.mark.parametrize("U", UTILITIES)
def test_stage2_monthly_blend_binds_the_utility_with_the_same_text(U):
    stmts = _stage2_bound_statements()
    assert len(stmts) == 9
    assert sorted(bind(s, [U] * s.count("%s")) for s in stmts) == sorted(old_stage2(U))


def test_stage2_monthly_blend_passes_params_through_to_dt_db(monkeypatch):
    from dt.validate import stage2_monthly_blend as B

    fake = Frames()
    monkeypatch.setattr(B.db, "frame", fake)
    B.pv_profile("KANSAI", pd.date_range("2024-04-01", periods=2, freq="h"))
    assert fake.sent == [old_stage2("KANSAI")[0]]


# ── dt/validate/truth_completeness.py and dt/validate/uncertainty_band.py: module constants only, now one literal each, the same text ───────────
def old_tc_inputs(fiscal_year=2024):
    return [
        f"""
        SELECT coalesce(json_agg(json_build_array(utility, equipment_name, equipment_id)
                                 ORDER BY utility, equipment_name, equipment_id), '[]')
        FROM (SELECT DISTINCT utility, equipment_name, equipment_id
              FROM validation.flow_lt_truth WHERE fiscal_year = {fiscal_year}) d""",
        """
        SELECT coalesce(json_agg(json_build_array(utility, src_name, key)
                                 ORDER BY utility, src_name), '[]')
        FROM validation.station_key_map WHERE kind = 'truth'""",
        """
        SELECT coalesce(json_agg(json_build_array(utility, name, units)
                                 ORDER BY utility, official_code), '[]')
        FROM canonical.haihen_roster""",
    ]


def old_tc_live(table="validation.truth_completeness"):
    return f"""
        SELECT coalesce(json_agg(json_build_array(utility, key, n_bank, units, complete)
                                 ORDER BY utility, key, n_bank, units, complete), '[]')
        FROM {table}"""


def test_truth_completeness_binds_the_year_and_names_the_table_with_the_same_text(monkeypatch):
    sent = []

    def text(sql, options=None, *, params=None):
        sent.append(bind(sql, params))
        return "[]"

    monkeypatch.setattr(db, "text", text)
    tc.load_inputs()
    tc.load_live()
    assert sent[:4] == [*old_tc_inputs(FY), old_tc_live(tc.TABLE)]
    assert tc.FISCAL_YEAR == FY


def test_uncertainty_band_statements_are_one_literal_each_with_the_same_text():
    order = 'utility COLLATE "C", tier COLLATE "C", daypart COLLATE "C"'
    utc = "to_char(calibrated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US')"
    table = ub.TABLE
    assert ub.ROWS_SQL == f"""SELECT coalesce(json_agg(json_build_array(utility, tier, daypart,
    q10::text, q50::text, q90::text, {utc}) ORDER BY {order}), '[]') FROM {table}"""
    assert ub.MD5_SQL == f"""SELECT md5(string_agg(concat_ws('|', utility, tier, daypart, q10::text,
    q50::text, q90::text, method, {utc}), E'\\n' ORDER BY {order})) FROM {table}"""
