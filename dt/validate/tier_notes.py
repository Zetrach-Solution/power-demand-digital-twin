"""The words and counts the grid substation card may show, per register station (5,968 basis): tier notes.

Counts and words only. The one per-station fact read from the validation side is the tier label (T1 / T2 / T3) of `canonical.demand`, never a value.
Card text is UI copy: every string is an {"en": ..., "ja": ...} pair (the Japanese is composed with the GLOSSARY terms, not translated).
The output is a derived file, not source: it stays out of git and out of the served folder, and the consumer's manifest records its sha256.

    python -m dt.validate.tier_notes --self-test
    DT_DB_CONTAINER=pgdt-db python -m dt.validate.tier_notes OUT.json        (read-only SELECTs; needs an operator slot)

Tables read: lab_data.estimated_demand, the year load() is given (2024 from the command line) (engine ids of the published runs; layer and PV per station), lab_data.estimation_run, validation.station_key_map (kind='master'),
lab_data.substation_master (haihen), canonical.haihen_roster (Kansai), canonical.demand (tier label only), canonical.station_features (id bridge for stations the decision layer
names by another id), canonical.mesh_substation_allocation (existence of a row only).
"""

import collections
import datetime
import json
import os
import pathlib
import sys

from dt.db import bind
from dt.registry.run_record import published_run_pattern

OPT = "-c default_transaction_read_only=on -c statement_timeout=240000"
ACCOUNT = "docs/product/claims/validation-account.md at 212067f (#274)"
# Card text is UI copy: every string is an {"en": ..., "ja": ...} pair, never one string in two languages.
TIER_WORDS = {
    "T1_measured": {
        "en": "Compared with measurements: the substation's own hourly measurement over the fiscal year, after a fault mask, against the estimate.",
        "ja": "実測との照合:その配変自身の年間の時間別実測値(異常値マスク後)と推計を照合しています。",  # cjk-ok: ja-ui
    },
    "T2_aggregate": {
        "en": "Checked only against the area's total demand; no substation has a measurement to compare with.",
        "ja": "エリア全体の需要とのみ照合:この配変には、照合できる実測値がありません。",  # cjk-ok: ja-ui
    },
    "T3_proxy": {
        "en": "Not yet validated: no measurement to compare with. The value is the method's result alone.",
        "ja": "未検証:照合できる実測値がありません。値は推計手法の結果のみです。",  # cjk-ok: ja-ui
    },
}
TIER_WORDS[None] = TIER_WORDS["T3_proxy"]
# The label is the glossary's ruled card wording, verbatim (docs/GLOSSARY.md, row "calibration area"); the explanation follows it.
TOKYO_NOTE = {
    "en": "Calibration area: calibrated against measurements, not a blind estimate. A comparison with measurements here is not independent of the calibration.",
    "ja": "標定区域:実測で標定済み。盲検の推計ではありません。ここでの実測との照合は標定から独立していません。",  # cjk-ok: ja-ui
}
# No area carries an as-of note: every area's counts and scores describe its current data (the scorer run of 2026-11-07 scored Kansai, Chubu and Hokuriku
# again after their reloads). The card shows an area's note only when the file names one (dt/publish/station_card.py).
NOT_AVAILABLE = {
    "en": "Series not available: this substation's name matches another substation's, and the one series stored under that name belongs to the larger one.",
    "ja": "系列なし:この配変は他の配変と名称が一致し、その名称で保存されている系列は容量の大きい側のものです。",  # cjk-ok: ja-ui
}
# A model-layer station the engine could give no covariates (no household or employment mesh allocated to it, so the area's median covariates and no PV): its series is the
# area's fallback profile at its own capacity, not an estimate specific to it (Validator's ruling, headroom_ruling_2026-10-22.md, addendum 2026-10-23). The wording says what
# is true and names no layer, no basis and no method step, because a layer word on a member card is the basis marker by another name. The series stays drawn, as an estimate.
NO_COVARIATES = {
    "en": "No series of its own: the estimate holds no data about this substation's surroundings, so its series is not specific to it.",
    "ja": "\u72ec\u81ea\u306e\u7cfb\u5217\u306a\u3057:\u63a8\u8a08\u306b\u3053\u306e\u914d\u5909\u306e\u5468\u8fba\u306e\u30c7\u30fc\u30bf\u304c\u306a\u304f\u3001\u7cfb\u5217\u306f\u3053\u306e\u914d\u5909\u306b\u56fa\u6709\u306e\u3082\u306e\u3067\u306f\u3042\u308a\u307e\u305b\u3093\u3002",
}  # the Japanese is written as code points (the english-only hook refuses CJK characters in code)
SERIES_STATE = {"available": "own", "shared": "shared", "not available": "not_available"}


def shared_note(n):
    # The label is the glossary's ruled wording (docs/GLOSSARY.md, row "key collision"); the count and the explanation follow it.
    return {
        "en": f"Series shared with another substation: {n} other substation(s) use the same series, which is stored at the larger one's level.",
        "ja": f"他の配変と系列を共有:他{n}配変と同じ系列を使っており、水準は容量の大きい側のものです。",  # cjk-ok: ja-ui
    }


def decide(engine_to_regs, reg_cap, roster):
    """engine_to_regs {engine_id: set(register station ids)}; reg_cap {reg id: (capacity, station_name)}; roster {key: [(name, national_id, cap)]} for keys with >1 roster row.
    Returns {reg id: dict(series, shared_with, engine_id, basis)}. series: 'available' | 'shared' | 'not available'.
    One series is stored per norm2 key, at the larger capacity; only the station that owns it may show it."""
    out = {}
    for e, regs in engine_to_regs.items():
        members = roster.get(e, [])
        peers = max(len(regs), len(members)) - 1  # other substations that share this one series
        if len(regs) == 1 and not members:
            (s,) = tuple(regs)
            out[s] = {"series": "available", "shared_with": 0, "engine_id": e}
            continue
        if members:
            # engine rule: the largest capacity represents the key, ties keep (national_id, name) order
            ordered = sorted(members, key=lambda m: (m[1] if m[1] != "" else "~", m[0]))
            rep_name = max(ordered, key=lambda m: m[2])[0]
            named = sorted(
                s for s in regs if reg_cap[s][1] == rep_name
            )  # register stations can share one name: one representative only
            reps = {max(named, key=lambda s: reg_cap[s][0])} if named else set()
            basis = "roster"
        else:
            reps = {max(sorted(regs), key=lambda s: reg_cap[s][0])}
            basis = "register capacity"
        for s in regs:
            out[s] = {
                "series": "shared" if s in reps else "not available",
                "shared_with": peers,
                "engine_id": e,
                "basis": basis,
            }
    return out


def build_records(pairs, tiers, key_node, roster, no_covariates=frozenset()):
    """pairs: (utility, engine id, register id, register name, capacity); tiers {node_id: tier}; key_node {(utility, engine id): {node ids}}; roster for Kansai;
    no_covariates: the 'AREA/<register id>' keys of the stations the engine gave no covariates (see no_covariate_keys).
    Returns (stations {'AREA/<register id>': record}, per_area counters). Pure: no database."""
    stations = {}
    per_area = collections.defaultdict(collections.Counter)
    by_engine = collections.defaultdict(lambda: collections.defaultdict(set))
    by_reg = collections.defaultdict(set)
    reg_cap = {}
    for u, e, rid, name, cap in pairs:
        by_engine[u][e].add(rid)
        by_reg[(u, rid)].add(e)
        reg_cap[(u, rid)] = (float(cap), name)
    for u, em in by_engine.items():
        regcap_u = {rid: reg_cap[(u, rid)] for regs in em.values() for rid in regs}
        dec = decide(em, regcap_u, roster if u == "KANSAI" else {})
        for rid, d in dec.items():
            t = tiers.get(f"{u}:{rid}")
            how = "direct"
            if (
                t is None
            ):  # the decision layer names some stations by another id; reach them through the engine id,
                ts = {
                    tiers.get(n_)
                    for e_ in by_reg[(u, rid)]
                    if len(em[e_]) == 1
                    for n_ in key_node.get((u, e_), ())
                } - {None}  # only when it is this station's alone
                t, how = (next(iter(ts)), "through engine id") if len(ts) == 1 else (None, "none")
            per_area[u]["tier_" + how.replace(" ", "_")] += 1
            tier_words = TIER_WORDS.get(t, TIER_WORDS[None])
            if (
                u == "TEPCO"
            ):  # the calibration-area wording travels inside the tier string, as the card expects
                tier_words = {k: tier_words[k] + " " + TOKYO_NOTE[k] for k in ("en", "ja")}
            flag = (
                NOT_AVAILABLE
                if d["series"] == "not available"
                else (shared_note(d["shared_with"]) if d["series"] == "shared" else None)
            )
            if (
                flag is None and f"{u}/{rid}" in no_covariates
            ):  # a shared or missing series keeps its own words; the state stays 'own' so the series is still drawn
                flag = NO_COVARIATES
                per_area[u]["series_own_no_covariates"] += 1
            stations[f"{u}/{rid}"] = {
                "tier": tier_words,
                "tier_code": t,
                "in_decision_layer": t is not None,
                "series": SERIES_STATE[d["series"]],
                "shared_with": sorted(regcap_u[r][1] for r in em[d["engine_id"]] if r != rid),
                "shared_with_count": d["shared_with"],
                "engine_ids": sorted(by_reg[(u, rid)]),
                "register_stations_for_engine_id": len(em[d["engine_id"]]),
                "flag": flag,
                "station_name": regcap_u[rid][1],
            }
            per_area[u]["stations"] += 1
            per_area[u]["series_" + d["series"].replace(" ", "_")] += 1
            per_area[u]["engine_ids_several"] += len(by_reg[(u, rid)]) > 1
    return stations, per_area


def document(stations, per_area):
    return {
        "meta": {
            "generated": os.environ.get("DT_BUILD_STAMP")
            or datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "owner": "validator (dt/validate/tier_notes.py)",
            "wording_source": ACCOUNT,
            "key": "AREA/<register station id> (not the engine id): a register station is the unit that has a tier, a series state and a name",
            "basis": "register stations with an estimate, 5,968 basis: engine id -> validation.station_key_map (kind='master') -> lab_data.substation_master (haihen)",
            "stations": len(stations),
            "tier_source": "canonical.demand valid_tier (label only; no values)",
            "collisions": {
                "roster_basis": {
                    "keys": 22,
                    "stations": 45,
                    "note": "canonical.haihen_roster names through norm2 (Kansai); the basis of CLAUDE.md's 22 / 45",
                },
                "register_basis": {
                    "keys": 16,
                    "stations": 32,
                    "note": "lab_data.substation_master haihen names through norm2 (Kansai)",
                },
            },
            "rule": (
                "One series is stored per norm2 key, at the larger capacity. For a key shared by several substations: the larger one (roster capacity for Kansai's roster keys, "
                "register capacity elsewhere) is 'shared'; the others are 'not available'. A station with several engine ids lists them; none is combined (count is 0 today). "
                "A station whose series is 'own' but which the engine gave no covariates (layer z2, no row in canonical.mesh_substation_allocation, PV zero in every hour) "
                "carries the NO_COVARIATES flag words; its series is still drawn."
            ),
            "per_area": {u: dict(sorted(c.items())) for u, c in sorted(per_area.items())},
            "tier_counts_in_file": dict(
                sorted(
                    collections.Counter(s["tier_code"] for s in stations.values()).items(),
                    key=lambda kv: str(kv[0]),
                )
            ),
        },
        "version": 1,
        "areas": {},
        "tier_words": {k or "none": v for k, v in TIER_WORDS.items()},
        "stations": dict(sorted(stations.items())),
    }


def rows(db, sql, n):
    res = []
    for ln in db.text(sql, options=OPT).splitlines():
        p = [x.strip() for x in ln.split("|")]
        if len(p) != n:
            raise SystemExit(f"unexpected row shape {p!r} for: {sql[:70]}")
        res.append(tuple(p))
    return sorted(
        res
    )  # a query without ORDER BY returns whatever the plan produces; the file must not depend on it


def no_covariates_sql(fiscal_year):
    """The year's no-covariate stations: its published runs (dt/registry/run_record.py published_run_pattern) and its rows, both bound."""
    return bind(
        """WITH runs AS (SELECT run_id FROM lab_data.estimation_run WHERE run_id LIKE %s AND is_published),
    est AS (SELECT e.utility, e.station_id, max(e.src) AS src, max(e.pv_mw) AS pvmax FROM lab_data.estimated_demand e JOIN runs r ON r.run_id = e.run_id WHERE e.fiscal_year = %s GROUP BY e.utility, e.station_id)
    SELECT DISTINCT sm.utility, sm.station_id
      FROM est e JOIN validation.station_key_map k ON k.kind='master' AND k.utility=e.utility AND k.key=e.station_id
      JOIN lab_data.substation_master sm ON sm.utility=e.utility AND sm.station_id=k.src_name AND sm.node_type='haihen'
     WHERE e.src = 'z2' AND coalesce(e.pvmax, 0) = 0
       AND NOT EXISTS (SELECT 1 FROM canonical.mesh_substation_allocation a WHERE a.utility = sm.utility AND a.station_id = sm.station_id)
     ORDER BY 1, 2""",
        [published_run_pattern(fiscal_year), int(fiscal_year)],
    )


def no_covariate_keys(db, fiscal_year):
    """{'AREA/<register id>'}: register stations of layer z2 that have no row in canonical.mesh_substation_allocation (the engine's own join for covariates) and a PV estimate of
    zero in every hour. The engine gives such a station the area's median covariates and no PV (engine.py, the `_fb` branch), so its series is the area's fallback profile at its capacity."""
    return {f"{u}/{rid}" for u, rid in rows(db, no_covariates_sql(fiscal_year), 2)}


TIERS_SQL = "SELECT node_id, min(valid_tier) FROM canonical.demand GROUP BY 1"
KEY_NODE_SQL = "SELECT DISTINCT utility, node_id, station_key FROM canonical.station_features"


def _tiers_and_key_node(db):
    """The decision layer's tier label per node, and the nodes each (utility, engine id) names: what a station's tier is read from."""
    tiers = dict(rows(db, TIERS_SQL, 2))
    key_node = collections.defaultdict(set)
    for u_, n_, k_ in rows(db, KEY_NODE_SQL, 3):
        key_node[(u_, k_)].add(n_)
    return tiers, key_node


def tier_counts(pairs, db=None):
    """tier_counts_by_area(load()[0]) for the register pairs `pairs` (utility, engine id, register id, name, capacity), as load() bridges them:
    what dt/publish/gen_key_numbers.py publishes as tiers.register, without the two scans of the estimate's ~54 million rows that load() makes
    (most of the generator's `--check`'s time).

    The caller hands the pairs, bridged from the persist record (dt/registry/run_record.py: published_pairs), which holds the same stations as
    the rows wherever run_record.compare holds; the full tier of the generator's check fails where it does not, and the 5,968 headline rests on the same record.
    The Kansai roster and the no-covariate set are not read: in build_records they decide only the series state and the flag words, never which
    stations there are or a station's tier_code, which come from the pairs, canonical.demand and canonical.station_features alone.
    tests/unit/test_tier_notes.py holds the two equal on a fixture. No year is read here: the pairs carry the year's stations, and the decision layer holds
    no year column, so the generator first checks which year canonical.demand's runs are of and calls this only for that year."""
    if db is None:
        from dt import db
    tiers, key_node = _tiers_and_key_node(db)
    return tier_counts_by_area(build_records(pairs, tiers, key_node, {}, frozenset())[0])


def load(fiscal_year):
    """Read the database (read-only) and return (stations, per_area) of the year's published runs on the register basis (5,968 for FY2024)."""
    from dt import db
    from dt.core.naming import norm2

    pairs = rows(
        db,
        bind(
            """WITH est AS (SELECT DISTINCT utility, station_id FROM lab_data.estimated_demand WHERE fiscal_year = %s AND run_id LIKE %s)
        SELECT e.utility, e.station_id, sm.station_id, coalesce(sm.station_name, sm.station_id), coalesce(sm.opcap_mva, 0)::text
        FROM est e JOIN validation.station_key_map k ON k.kind='master' AND k.utility=e.utility AND k.key=e.station_id
        JOIN lab_data.substation_master sm ON sm.utility=e.utility AND sm.station_id=k.src_name AND sm.node_type='haihen'
        ORDER BY 1, 2, 3""",
            [int(fiscal_year), published_run_pattern(fiscal_year)],
        ),
        5,
    )
    tiers, key_node = _tiers_and_key_node(db)
    ros = collections.defaultdict(list)
    for nm, nid, emw, omw in rows(
        db,
        "SELECT name, coalesce(national_id::text,''), coalesce(equip_mw,0)::text, coalesce(opcap_mw,0)::text FROM canonical.haihen_roster WHERE utility='KANSAI'",
        4,
    ):
        k = norm2(nm)
        if k:
            ros[k].append((nm, nid, float(emw) if float(emw) > 0 else float(omw)))
    roster = {k: v for k, v in ros.items() if len(v) > 1}
    return build_records(pairs, tiers, key_node, roster, no_covariate_keys(db, fiscal_year))


def tier_counts_by_area(stations):
    """{'AREA': {'T1': n, 'T2': n, 'T3': n, 'none': n}} from the records of build_records; every area lists all four keys."""
    short = {"T1_measured": "T1", "T2_aggregate": "T2", "T3_proxy": "T3", None: "none"}
    out = collections.defaultdict(lambda: dict.fromkeys(("T1", "T2", "T3", "none"), 0))
    for k, rec in stations.items():
        out[k.split("/", 1)[0]][short[rec["tier_code"]]] += 1
    return {u: out[u] for u in sorted(out)}


def main(out, fiscal_year):
    stations, per_area = load(fiscal_year)
    rep = document(stations, per_area)
    pathlib.Path(out).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep["meta"], ensure_ascii=False, indent=1))


def self_test():
    cap = {"a": (10.0, "A"), "b": (20.0, "B"), "c": (5.0, "C"), "d": (7.0, "D")}
    r = decide(
        {"e1": {"a"}, "e2": {"b", "c"}, "e3": {"d"}},
        cap,
        {"e3": [("D", "9", 7.0), ("D2", "1", 9.0)]},
    )
    assert r["a"]["series"] == "available" and r["a"]["shared_with"] == 0
    assert (
        r["b"]["series"] == "shared"
        and r["b"]["shared_with"] == 1
        and r["c"]["series"] == "not available"
    ), r
    assert r["d"]["series"] == "not available", (
        "D is the smaller roster row: its key's series is D2's"
    )
    r = decide({"e3": {"d"}}, cap, {"e3": [("D", "1", 9.0), ("D2", "2", 7.0)]})
    assert r["d"]["series"] == "shared" and r["d"]["shared_with"] == 1
    r = decide({"e3": {"d"}}, cap, {"e3": [("X", "1", 9.0), ("Y", "2", 7.0)]})
    assert r["d"]["series"] == "not available", (
        "no exact-name match to the roster: the card must not claim the series"
    )
    cap2 = {
        "a": (10.0, "N"),
        "b": (20.0, "N"),
    }  # two register stations with the same name under one roster key
    r = decide({"e": {"a", "b"}}, cap2, {"e": [("N", "1", 9.0), ("N", "2", 8.0)]})
    assert r["b"]["series"] == "shared" and r["a"]["series"] == "not available", r


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        self_test()
        print("tier_notes self-test ok")
    elif len(sys.argv) == 2:
        main(sys.argv[1], 2024)  # the card file of the published FY2024 build, as before
    else:
        sys.exit(__doc__)
