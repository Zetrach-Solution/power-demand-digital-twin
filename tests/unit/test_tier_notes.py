"""tier_notes: the series rule, the language pairs and the shape of a record. No database."""
import json
import pathlib
import re

import pytest

from dt.registry.run_record import published_run_pattern
from dt.validate import tier_notes as T

RUN_LIKE = published_run_pattern(2024)  # the published FY2024 runs, as load(2024) selects them from the estimate's rows

JA = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")


def test_self_test():
    T.self_test()


def _pair_ok(v):
    return set(v) == {"en", "ja"} and v["en"] and v["ja"] and not JA.search(v["en"]) and JA.search(v["ja"])


def test_every_card_text_is_a_language_pair():
    for v in list(T.TIER_WORDS.values()) + [T.TOKYO_NOTE, T.NOT_AVAILABLE, T.NO_COVARIATES, T.shared_note(3)]:
        assert _pair_ok(v), v


def _build():
    pairs = [("TEPCO", "e1", "r1", "Tokyo one", 10.0),
             ("KANSAI", "e2", "r2", "N", 20.0), ("KANSAI", "e2", "r3", "N", 10.0),
             ("CHUBU", "e3", "r4", "Solo", 5.0)]
    tiers = {"TEPCO:r1": "T1_measured", "KANSAI:r2": "T3_proxy", "CHUBU:r4": "T2_aggregate"}
    roster = {"e2": [("N", "1", 9.0), ("N", "2", 8.0)]}
    return T.build_records(pairs, tiers, {}, roster)


def test_shape_and_series_states():
    st, pa = _build()
    assert set(st) == {"TEPCO/r1", "KANSAI/r2", "KANSAI/r3", "CHUBU/r4"}
    for rec in st.values():
        assert set(rec) >= {"tier", "tier_code", "series", "shared_with", "engine_ids", "flag"} and _pair_ok(rec["tier"])
        assert rec["series"] in {"own", "shared", "not_available"}
        assert (rec["flag"] is None) == (rec["series"] == "own")
    assert st["KANSAI/r2"]["series"] == "shared" and st["KANSAI/r2"]["shared_with"] == ["N"]
    assert st["KANSAI/r3"]["series"] == "not_available" and _pair_ok(st["KANSAI/r3"]["flag"])
    assert pa["KANSAI"]["series_shared"] == 1 and pa["KANSAI"]["series_not_available"] == 1
    json.dumps(T.document(st, pa), ensure_ascii=False)               # serialisable


def test_tokyo_wording_is_inside_the_tier_string_only_for_tepco():
    st, _ = _build()
    assert "Calibration area: calibrated against measurements, not a blind estimate" in st["TEPCO/r1"]["tier"]["en"] and "標定区域" in st["TEPCO/r1"]["tier"]["ja"]  # cjk-ok: ja-ui
    assert "Calibration area" not in st["CHUBU/r4"]["tier"]["en"]


def test_tier_through_engine_id_only_when_the_engine_id_is_the_stations_alone():
    pairs = [("KANSAI", "e", "a", "A", 2.0), ("KANSAI", "e", "b", "B", 1.0), ("CHUGOKU", "f", "c", "C", 1.0)]
    st, _ = T.build_records(pairs, {"KANSAI:n1": "T1_measured", "CHUGOKU:n2": "T2_aggregate"},
                            {("KANSAI", "e"): {"KANSAI:n1"}, ("CHUGOKU", "f"): {"CHUGOKU:n2"}}, {})
    assert st["CHUGOKU/c"]["tier_code"] == "T2_aggregate"
    assert st["KANSAI/a"]["tier_code"] is None and st["KANSAI/b"]["tier_code"] is None, "a shared engine id says nothing about either station's tier"


def test_the_rule_bites():
    cap = {"a": (10.0, "A"), "b": (20.0, "B")}
    r = T.decide({"e": {"a", "b"}}, cap, {})
    assert r["b"]["series"] == "shared" and r["a"]["series"] == "not available"
    with pytest.raises(AssertionError):
        assert r["a"]["series"] == "shared"


def test_tier_counts_by_area_lists_all_four_keys_and_sums_to_the_stations():
    st, _ = _build()
    c = T.tier_counts_by_area(st)
    assert all(set(v) == {"T1", "T2", "T3", "none"} for v in c.values())
    assert sum(sum(v.values()) for v in c.values()) == len(st)
    assert c["TEPCO"]["T1"] == 1 and c["CHUBU"]["T2"] == 1 and c["KANSAI"]["T3"] == 1 and c["KANSAI"]["none"] == 1


def test_card_labels_are_the_glossary_wording():
    assert T.shared_note(2)["en"].startswith("Series shared with another substation")
    assert T.shared_note(2)["ja"].startswith("他の配変と系列を共有")  # cjk-ok: ja-ui
    assert T.TOKYO_NOTE["ja"].startswith("標定区域:実測で標定済み。盲検の推計ではありません。")  # cjk-ok: ja-ui


def test_no_area_carries_an_as_of_note_once_every_area_is_scored_on_its_current_data():
    st, pa = _build()
    doc = T.document(st, pa)
    assert doc["areas"] == {}, "Kansai, Chubu and Hokuriku were scored again on 2026-11-07: the D48 note is no longer true"
    assert "D48" not in json.dumps(doc, ensure_ascii=False)


def test_a_station_the_engine_gave_no_covariates_keeps_its_series_and_carries_the_flag_words():
    pairs = [("TEPCO", "e1", "r1", "A", 59.0), ("TEPCO", "e2", "r2", "B", 59.0), ("KANSAI", "e3", "r3", "N", 20.0), ("KANSAI", "e3", "r4", "N", 10.0)]
    st, pa = T.build_records(pairs, {}, {}, {"e3": [("N", "1", 9.0), ("N", "2", 8.0)]}, no_covariates={"TEPCO/r1", "KANSAI/r4"})
    assert st["TEPCO/r1"]["series"] == "own" and st["TEPCO/r1"]["flag"] == T.NO_COVARIATES, "own series, still drawn, with the words"
    assert st["TEPCO/r2"]["series"] == "own" and st["TEPCO/r2"]["flag"] is None
    assert st["KANSAI/r4"]["series"] == "not_available" and st["KANSAI/r4"]["flag"] == T.NOT_AVAILABLE, "a shared or missing series keeps its own words"
    assert pa["TEPCO"]["series_own_no_covariates"] == 1 and "series_own_no_covariates" not in pa["KANSAI"]
    words = json.dumps(T.NO_COVARIATES, ensure_ascii=False).lower()
    assert not any(w in words for w in ("layer", "model", "capacity", "fallback", "median", "z2", "level")), "no layer, basis or method word on a member card"


def test_the_no_covariates_query_is_read_only_and_names_the_engine_join_and_the_published_runs():
    sql = T.no_covariates_sql(2024)
    assert "canonical.mesh_substation_allocation" in sql and "a.station_id = sm.station_id" in sql and "e.src = 'z2'" in sql and "coalesce(e.pvmax, 0) = 0" in sql
    assert "AND NOT EXISTS (SELECT 1 FROM canonical.mesh_substation_allocation a WHERE" in sql, "a station WITHOUT an allocation: reversing the test would flag the other 5,900"
    assert "is_published" in sql and "LIKE 'stage2_pvaware_fy2024_%'" in sql and "e.fiscal_year = 2024 GROUP BY" in sql and "kind='master'" in sql   # FY2024 binds 2024
    assert "LIKE 'stage2_pvaware_fy2025_%'" in T.no_covariates_sql(2025) and "e.fiscal_year = 2025 GROUP BY" in T.no_covariates_sql(2025)
    assert not any(word in sql.upper() for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "GRANT "))


def test_the_flag_words_begin_with_the_own_series_term_in_both_languages():
    assert T.NO_COVARIATES["en"].startswith("No series of its own")
    assert T.NO_COVARIATES["ja"].startswith("\u72ec\u81ea\u306e\u7cfb\u5217\u306a\u3057"), "independent of the constant: the card's Japanese note is checked against this literal"


def test_load_hands_the_flagged_set_to_the_records(monkeypatch):
    seen = {}

    def fake_rows(db, sql, n):
        if sql == T.no_covariates_sql(2024):
            return [("TEPCO", "r1")]
        if "estimated_demand WHERE fiscal_year = 2024 AND run_id LIKE 'stage2_pvaware_fy2024_%'" in sql:
            return [("TEPCO", "e1", "r1", "A", "59"), ("TEPCO", "e2", "r2", "B", "59")]
        if "canonical.demand" in sql:
            return [("TEPCO:r1", "T3_proxy"), ("TEPCO:r2", "T3_proxy")]
        return []

    real = T.build_records

    def spy(pairs, tiers, key_node, roster, no_covariates=frozenset()):
        seen["flagged"] = set(no_covariates)
        return real(pairs, tiers, key_node, roster, no_covariates)

    monkeypatch.setattr(T, "rows", fake_rows)
    monkeypatch.setattr(T, "build_records", spy)
    stations, _ = T.load(2024)
    assert seen["flagged"] == {"TEPCO/r1"} and stations["TEPCO/r1"]["flag"] == T.NO_COVARIATES and stations["TEPCO/r2"]["flag"] is None



def test_the_document_does_not_depend_on_the_order_stations_or_counters_were_built(monkeypatch):
    monkeypatch.setenv("DT_BUILD_STAMP", "2026-11-22 00:00")
    st, pa = _build()
    shuffled_st = dict(reversed(list(st.items())))
    shuffled_pa = {u: dict(reversed(list(c.items()))) for u, c in reversed(list(pa.items()))}
    one = json.dumps(T.document(st, pa), ensure_ascii=False, indent=1)
    two = json.dumps(T.document(shuffled_st, shuffled_pa), ensure_ascii=False, indent=1)
    assert one == two and '"generated": "2026-11-22 00:00"' in one


# ── tier_counts: what the generator's `--check` publishes as tiers.register, from the persist record's bridge instead of load()'s two scans of the estimate's rows ──
def _estimate_fixture():
    """The estimate's rows as (run_id, utility, engine id, src), the register bridge, the decision layer and the roster: every path build_records has
    (a direct tier, a tier through the engine id, no tier, a shared engine id with a Kansai roster, a no-covariate station) and a run outside the published
    pattern whose stations count for the headline but have no tier row."""
    from dt.core.naming import norm2
    kita = norm2("Kita")
    rows_ = [("stage2_pvaware_fy2024_tepco", "TEPCO", "e1", "z1"), ("stage2_pvaware_fy2024_tepco", "TEPCO", "e2", "z2"),
             ("stage2_pvaware_fy2024_kansai", "KANSAI", kita, "z2"), ("stage2_pvaware_fy2024_kansai", "KANSAI", "e4", "z1s"),
             ("stage2_pvaware_fy2024_chubu", "CHUBU", "e5", "z2"), ("stage2_pvaware_fy2024_chubu", "CHUBU", "e6", "z2"),
             ("trial_other_fy2024_chubu", "CHUBU", "e7", "z2"), ("trial_other_fy2024_chubu", "CHUBU", "e6", "z2")]
    keymap = {("TEPCO", "e1"): ["r1"], ("TEPCO", "e2"): ["r2"], ("KANSAI", kita): ["r3", "r4"], ("KANSAI", "e4"): ["r5"],
              ("CHUBU", "e5"): ["r6"], ("CHUBU", "e6"): ["r7"], ("CHUBU", "e7"): ["r8"]}
    register = {("TEPCO", "r1"): ("A", "59"), ("TEPCO", "r2"): ("B", "30.5"), ("KANSAI", "r3"): ("Kita", "20"), ("KANSAI", "r4"): ("Kita", "10"),
                ("KANSAI", "r5"): ("C", "5"), ("CHUBU", "r6"): ("D", "7"), ("CHUBU", "r7"): ("E", "8"), ("CHUBU", "r8"): ("F", "0")}
    tiers = [("TEPCO:r1", "T1_measured"), ("TEPCO:r2", "T3_proxy"), ("KANSAI:r3", "T2_aggregate"), ("CHUBU:n6", "T2_aggregate")]
    key_node = [("CHUBU", "CHUBU:n6", "e5")]                                         # r6 reaches its tier through its engine id; r7 has none
    roster = [("Kita", "1", "9", "0"), ("Kita", "2", "0", "12")]
    return rows_, keymap, register, tiers, key_node, roster


def _like(pattern, text):
    """SQL LIKE without an escape character: _ is one character, % any run."""
    return re.fullmatch("".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern), text, re.S) is not None


def _bridged(est, keymap, register):
    return [(u, e, rid, *register[(u, rid)]) for u, e in est for rid in keymap.get((u, e), ())]


def _records(rows_):
    """persist's record of each run, built from the same rows: the state the full tier's run_record.compare holds the database to."""
    from dt.registry import run_record as rr
    return {rid: rr.build([r[2] for r in rows_ if r[0] == rid], [r[3] for r in rows_ if r[0] == rid], 8760, next(r[1] for r in rows_ if r[0] == rid))
            for rid in sorted({r[0] for r in rows_})}


def _bridge_rows(records, keymap, register):
    """What gen_key_numbers' bridge query answers: DISTINCT (run LIKE the published pattern, utility, engine id) over the records, joined to the register."""
    est = sorted({(_like(RUN_LIKE, rid), u, e) for rid, rec in records.items() for ids in rec["by_src"].values() for u, e in ids})
    return [["t" if pub else "f", *row] for pub, u, e in est for row in _bridged([(u, e)], keymap, register)]


def _fake_rows(seen, rows_, keymap, register, tiers, key_node, roster):
    """tier_notes.rows for load(): each query answered from the fixture; any other query fails the test."""
    def fake(db, sql, n):
        seen.append(sql)
        if sql == T.no_covariates_sql(2024):
            got = [("TEPCO", "r2"), ("KANSAI", "r5")]
        elif "WITH est AS (SELECT DISTINCT utility, station_id FROM " in sql and f"LIKE '{RUN_LIKE}'" in sql:
            got = _bridged(sorted({(u, e) for rid, u, e, _ in rows_ if _like(RUN_LIKE, rid)}), keymap, register)
        elif sql == T.TIERS_SQL:
            got = tiers
        elif sql == T.KEY_NODE_SQL:
            got = key_node
        elif "canonical.haihen_roster" in sql:
            got = roster
        else:
            raise AssertionError(f"a query the fixture does not know: {sql[:80]}")
        return sorted(tuple(r) for r in got)
    return fake


def _register_block(by_area):
    """tiers.register of docs/key_numbers.json, as gen_key_numbers.py builds it and json.dumps writes it."""
    total = {t: sum(a[t] for a in by_area.values()) for t in ("T1", "T2", "T3", "none")}
    return json.dumps({"total": total, "by_area": by_area}, ensure_ascii=False, indent=2)


def test_the_record_bridge_gives_the_headline_and_tier_counts_of_the_row_scans_byte_for_byte(monkeypatch):
    from dt.registry import run_record as rr
    rows_, keymap, register, tiers, key_node, roster = fx = _estimate_fixture()
    seen_full, seen_lean = [], []
    monkeypatch.setattr(T, "rows", _fake_rows(seen_full, *fx))
    full_stations, _ = T.load(2024)                                                           # before: tier_notes.load() and its two scans
    full = T.tier_counts_by_area(full_stations)
    old_headline = len({f"{u}:{rid}" for u, _e, rid, *_ in _bridged(sorted({(r[1], r[2]) for r in rows_}), keymap, register)})

    n_covered, pairs = rr.register_bridge(_bridge_rows(_records(rows_), keymap, register))   # after: one read of the record
    monkeypatch.setattr(T, "rows", _fake_rows(seen_lean, *fx))
    lean = T.tier_counts(pairs, db=object())

    assert full == {"CHUBU": {"T1": 0, "T2": 1, "T3": 0, "none": 1}, "KANSAI": {"T1": 0, "T2": 1, "T3": 0, "none": 2},
                    "TEPCO": {"T1": 1, "T2": 0, "T3": 1, "none": 0}}, "the fixture walks every path: direct, through the engine id, none, a shared id"
    assert {s["series"] for s in full_stations.values()} == {"own", "shared", "not_available"}
    assert any(s["flag"] == T.NO_COVARIATES for s in full_stations.values())
    assert _register_block(lean) == _register_block(full)                                     # the published block, byte for byte
    assert n_covered == old_headline == 8                                                     # the trial run's r8 counts for the headline, as before
    assert not any("estimated_demand" in q for q in seen_lean), "tier_counts scans no row of the estimate"
    assert seen_lean == [T.TIERS_SQL, T.KEY_NODE_SQL]                                        # no roster, no no-covariate set: they change no tier
    assert T.no_covariates_sql(2024) in seen_full                                             # load(), the card file's reader, is unchanged


def test_tier_counts_rests_on_the_record_so_a_record_that_differs_from_the_rows_moves_it(monkeypatch):
    """The equality holds where the record equals the rows; where it does not, the full tier of the generator's check (run_record.compare) is red."""
    from dt.registry import run_record as rr
    rows_, keymap, register, tiers, key_node, roster = fx = _estimate_fixture()
    monkeypatch.setattr(T, "rows", _fake_rows([], *fx))
    full = T.tier_counts_by_area(T.load(2024)[0])
    recs = _records(rows_)
    recs["stage2_pvaware_fy2024_tepco"] = rr.build(["e2"], ["z2"], 8760, "TEPCO")             # the record lost station e1
    assert T.tier_counts(rr.register_bridge(_bridge_rows(recs, keymap, register))[1], db=object())["TEPCO"] != full["TEPCO"]


def test_register_bridge_keys_the_headline_as_the_sql_did_and_stops_on_a_published_row_of_another_shape():
    from dt.registry import run_record as rr
    rows_ = [["t", "U", "e1", "r1", " N ", "1"], ["f", "U", "e2", "r1", "N", "1"], ["f", "V", "e3", "r1", "a", "b", "2"]]
    n, pairs = rr.register_bridge(rows_)                                                       # a name split by the separator, outside the published runs
    assert n == 2 and pairs == [("U", "e1", "r1", "N", "1")]                                  # U:r1 once, V:r1 once; fields stripped as rows() strips
    with pytest.raises(SystemExit):
        rr.register_bridge([["t", "U", "e1", "r1", "a", "b", "1"]])


def test_c15_takes_the_lean_path_and_its_bridge_selects_what_load_selects():
    src = (pathlib.Path(__file__).resolve().parents[2] / "dt" / "publish" / "gen_key_numbers.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in src.splitlines() if not line.strip().startswith("#"))
    assert "_tn.tier_counts(published_pairs, _db)" in code and "_tn.load(" not in code
    tn = (pathlib.Path(__file__).resolve().parents[2] / "dt" / "validate" / "tier_notes.py").read_text(encoding="utf-8")
    load_sql = tn[tn.index("def load(fiscal_year):"):tn.index("def tier_counts_by_area")]
    bridge = code[code.index("_rr.register_bridge("):code.index("stations = {")]
    for part in ("e.utility, e.station_id, sm.station_id, coalesce(sm.station_name, sm.station_id), coalesce(sm.opcap_mva, 0)::text",
                 "JOIN validation.station_key_map k ON k.kind='master' AND k.utility=e.utility AND k.key=e.station_id",
                 "sm ON sm.utility=e.utility AND sm.station_id=k.src_name AND sm.node_type='haihen'",
                 "LIKE %s"):
        assert part in load_sql and part in bridge, part
    assert "published_run_pattern(fiscal_year)" in load_sql and "pattern = _rr.published_run_pattern(year)" in code and "[pattern, int(year)]" in bridge
    assert "SELECT DISTINCT e.published, e.utility" in bridge and "estimated_demand" not in bridge
