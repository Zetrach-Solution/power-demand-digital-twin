"""GET /v1/stations?q=: a station found by the start of its name or register key. The count is capped, the parameters are closed, the order is fixed, and both
views read the same member-safe table and get the same fields."""
import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402

FIXED = {"code": "bad-request", "message": "invalid request"}
# (station_key, name, utility, primary_kv, label_lon, label_lat); the order here is NOT the order of an answer
REGISTER = [("TEPCO:b9", "\u6771\u4eac\u4e2d\u592e", "TEPCO", 66, 139.7, 35.6), ("TEPCO:a1", "\u6771\u4eac\u5317", "TEPCO", 154, 139.8, 35.8), ("KANSAI:k1", "\u5927\u962a\u6771", "KANSAI", None, 135.5, 34.7),
            ("TEPCO:a10", "\u6771\u4eac\u5357", "TEPCO", 66, None, None), ("KYUSHU:%x", "\u767e\u5206\u7387_\u5c40", "KYUSHU", 66, 130.4, 33.6)] + \
           [(f"CHUBU:n{i:03d}", f"\u540d\u53e4\u5c4b{i:03d}", "CHUBU", 66, 136.9, 35.1) for i in range(40)]


def like_regex(pattern):
    """PostgreSQL's LIKE with its default escape (backslash): % is any run, _ is one character, backslash makes the next character itself."""
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if c == chr(92) and i + 1 < len(pattern):
            i += 1
            out.append(re.escape(pattern[i]))
        elif c == "%":
            out.append(".*")
        elif c == "_":
            out.append(".")
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out) + "$", re.S)


def c_order(rows):
    return sorted(rows, key=lambda r: (r[1].encode(), r[0].encode()))


class SearchDB:
    """Answers the search statement the way the database would: a LIKE prefix (backslash escapes) on name or key, the ordering of the statement, its LIMIT."""

    def __init__(self):
        self.calls = []

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql, params))
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}]
        if "FROM pub.station s" in sql:
            run, name_pattern, key_pattern, exact, limit = params
            assert name_pattern == key_pattern and name_pattern.endswith("%") and run == "r1"
            like = like_regex(name_pattern)
            hit = [r for r in REGISTER if like.match(r[1]) or like.match(r[0])]
            hit = sorted(c_order(hit), key=lambda r: r[0] != exact)                              # (key = exact) DESC, then name, then key, byte order
            return [{"station_key": r[0], "name": r[1], "utility": r[2], "primary_kv": r[3], "label_lon": r[4], "label_lat": r[5]} for r in hit[:limit]]
        raise AssertionError(sql)


def make():
    db = SearchDB()
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def search(app, audience, query):
    got = call(app, "/v1/stations", audience=audience, query=query)
    return got["status"], json.loads(got["body"])


def test_a_japanese_name_prefix_finds_stations_in_a_fixed_order_with_the_five_fields_and_no_value():
    _, app = make()
    for audience in ("authenticated", "partner", "internal"):
        status, body = search(app, audience, "q=%E6%9D%B1%E4%BA%AC")                              #
        assert status == 200 and body["query"] == "\u6771\u4eac" and body["limit"] == 10 and body["truncated"] is False
        assert [r["name"] for r in body["results"]] == ["\u6771\u4eac\u4e2d\u592e", "\u6771\u4eac\u5317", "\u6771\u4eac\u5357"]                    # byte order of the name
        assert set(body["results"][0]) == {"key", "name", "area", "primaryKv", "point"}
    assert body["results"][0] == {"key": "TEPCO:b9", "name": "\u6771\u4eac\u4e2d\u592e", "area": "TEPCO", "primaryKv": 66, "point": [139.7, 35.6]}
    assert [r["point"] for r in body["results"]] == [[139.7, 35.6], [139.8, 35.8], None]         # a station with no coordinates has a null point
    assert search(app, "partner", "q=%E5%A4%A7%E9%98%AA")[1]["results"][0]["primaryKv"] is None   # no primary kV in the roster, null


def test_a_register_key_prefix_finds_a_station_and_an_exact_key_comes_first():
    _, app = make()
    names = [r["name"] for r in search(app, "partner", "q=TEPCO%3Aa1")[1]["results"]]
    assert names == ["\u6771\u4eac\u5317", "\u6771\u4eac\u5357"]                                                          # key TEPCO:a1 is exact, TEPCO:a10 only starts with it
    assert search(app, "partner", "q=TEPCO%3Aa10")[1]["results"][0]["key"] == "TEPCO:a10"


def test_the_count_is_capped_the_default_is_ten_and_truncated_says_there_was_more():
    _, app = make()
    status, body = search(app, "partner", "q=%E5%90%8D%E5%8F%A4%E5%B1%8B")                      # 40 stations
    assert status == 200 and len(body["results"]) == 10 and body["truncated"] is True and body["limit"] == 10
    assert [r["name"] for r in body["results"]] == [f"\u540d\u53e4\u5c4b{i:03d}" for i in range(10)]          # the cut is the same every time
    assert len(search(app, "partner", "q=%E5%90%8D%E5%8F%A4%E5%B1%8B&limit=20")[1]["results"]) == 20
    status, body = search(app, "partner", "q=%E5%90%8D%E5%8F%A4%E5%B1%8B&limit=1")
    assert len(body["results"]) == 1 and body["truncated"] is True
    status, body = search(app, "partner", "q=%E6%9D%B1%E4%BA%AC%E5%8C%97")                      # one match, nothing more
    assert len(body["results"]) == 1 and body["truncated"] is False


def test_no_answer_holds_more_than_twenty_results_whatever_limit_is_asked():
    db, app = make()
    for query in ("q=T&limit=21", "q=T&limit=0", "q=T&limit=-1", "q=T&limit=x", "q=T&limit=", "q=T&limit=9999999999"):
        assert search(app, "internal", query) == (400, FIXED), query
    assert not [1 for _, sql, p in db.calls if "FROM pub.station s" in sql and p[-1] > 21]      # no statement ever asks for more than the cap plus one (a cap on an answer, not a ban on paging through prefixes)


def test_every_malformed_request_is_the_one_fixed_400_before_any_query_runs_for_both_views():
    long = "a" * 41
    bad = ["", "q=", "q=%20%20", f"q={long}", "q=a&q=b", "q=a&x=1", "q=a&prefecture=Tokyo", "q=a&areas=TEPCO", "q=a%00b", "q=a%0Ab", "limit=3", "q=a&eligibleOnly=true"]
    for audience in ("partner", "internal"):
        db, app = make()
        for query in bad:
            assert search(app, audience, query) == (400, FIXED), (audience, query)
        assert not db.calls
    _, app = make()
    assert search(app, "partner", "q=" + "a" * 40)[0] == 200                                    # exactly 40 characters is allowed


def test_the_text_is_normalised_and_a_like_wildcard_is_matched_as_itself():
    db, app = make()
    full = search(app, "partner", "q=%EF%BC%B4%EF%BC%A5%EF%BC%B0%EF%BC%A3%EF%BC%AF%EF%BC%9Aa1")   # full-width TEPCO:a1 -> NFKC -> TEPCO:a1
    assert full[0] == 200 and full[1]["query"] == "TEPCO:a1" and len(full[1]["results"]) == 2
    assert [r["name"] for r in search(app, "partner", "q=%25")[1]["results"]] == []              # % is not a wildcard
    assert [r["key"] for r in search(app, "partner", "q=KYUSHU%3A%25")[1]["results"]] == ["KYUSHU:%x"]
    assert [r["name"] for r in search(app, "partner", "q=%E7%99%BE%E5%88%86%E7%8E%87_")[1]["results"]] == ["\u767e\u5206\u7387_\u5c40"]     # the underscore is a character, not a wildcard
    assert search(app, "partner", "q=%E7%99%BE%E5%88%86%E7%8E%87%E3%80%80")[1]["query"] == "\u767e\u5206\u7387"                               # an ideographic space is trimmed


def test_the_statement_is_parameterised_ordered_in_byte_order_capped_and_reads_only_the_member_safe_tables():
    db, app = make()
    search(app, "partner", "q=%27%3B%20DROP%20TABLE%20pub.station%3B--")
    search(app, "internal", "q=TEPCO&limit=3")
    statements = [(view, sql, params) for view, sql, params in db.calls if "FROM pub.station s" in sql]
    assert len(statements) == 2
    for view, sql, _params in statements:
        assert view in ("member", "internal") and "pub_internal" not in sql and "DROP" not in sql
        assert 'ORDER BY (s.station_key = %s) DESC, s.name COLLATE "C", s.station_key COLLATE "C" LIMIT %s' in sql
    assert statements[0][2][-1] == 11 and statements[1][2][-1] == 4                             # limit + 1, to learn whether there was more
    assert "DROP TABLE" in statements[0][2][1]                                                  # the text went in as a parameter, escaped, never into the statement


def test_both_views_read_the_same_member_safe_table_and_get_the_same_answer():
    _, app = make()
    member, internal = search(app, "authenticated", "q=TEPCO"), search(app, "internal", "q=TEPCO")
    assert member == internal and member[0] == 200


def test_the_route_needs_an_audience_and_an_unknown_run_is_404():
    _, app = make()
    assert call(app, "/v1/stations", query="q=TEPCO")["status"] == 401
    db = SearchDB()
    stub = pubstore.PubStore(lambda view, sql, params=(): [] if sql == pubstore.KNOWN_RUN else db(view, sql, params), "0.4.1")
    status, body = search(api.create_app(stub, resolve=resolve), "internal", "q=TEPCO&run_id=nope")                 # only internal may name a run
    assert status == 404 and body == {"code": "not-found", "message": "not found"}
    status, body = search(api.create_app(stub, resolve=resolve), "partner", "q=TEPCO&run_id=nope")
    assert status == 400 and body == {"code": "parameter-not-allowed", "message": "parameter not allowed"}


ALLOWED_TOP = {"query", "limit", "truncated", "results"}
ALLOWED_RESULT = {"key", "name", "area", "primaryKv", "point"}


def test_a_search_body_carries_exactly_the_allowed_fields_for_both_audiences_and_any_other_field_fails():
    """The grain is area_hourly because search returns no value; this is what stops a value field slipping in later under the coarsest grain (Lead, Zetrach-Solution/power-grid-dt-history#823)."""
    _, app = make()
    for audience in ("authenticated", "partner", "internal"):
        status, body = search(app, audience, "q=TEPCO")
        assert status == 200 and set(body) == ALLOWED_TOP
        assert body["results"] and all(set(r) == ALLOWED_RESULT for r in body["results"])
        assert set(search(app, audience, "q=%E6%9D%B1%E4%BA%AC")[1]["results"][0]) == ALLOWED_RESULT        # a name search too
    import copy

    import test_api_contract_agreement as agreement
    good = search(app, "partner", "q=TEPCO")[1]
    assert agreement.body_problems(agreement.SPEC, "/v1/stations", 200, good) == []
    for path in (("capacity_mw",), ("results", 0, "capacityMw"), ("results", 0, "mean"), ("results", 0, "rankEligible"), ("flagReason",)):
        mutant = copy.deepcopy(good)
        holder = mutant
        for step in path[:-1]:
            holder = holder[step]
        holder[path[-1]] = 1.0                                                              # a value, a capacity or a flag appears in the body
        assert agreement.body_problems(agreement.SPEC, "/v1/stations", 200, mutant), path   # and the contract check refuses it


def test_a_store_that_returned_one_more_column_would_not_widen_the_answer():
    """The route builds each result field by field; an extra column in the row (a capacity, a flag) is dropped, not passed on."""
    class Wide(SearchDB):
        def __call__(self, view, sql, params=()):
            rows = super().__call__(view, sql, params)
            if "FROM pub.station s" in sql:
                return [{**r, "operating_capacity_mw": 40.0, "rank_eligible_member": True, "mean_net_mw": -3.0} for r in rows]
            return rows
    app = api.create_app(pubstore.PubStore(Wide(), "0.4.1"), resolve=resolve)
    assert all(set(r) == ALLOWED_RESULT for r in search(app, "partner", "q=TEPCO")[1]["results"])


# ---- the build's check of the primary voltage ------------------------------------------------------------------------------------------------
def test_the_primary_voltage_check_passes_a_sound_load_and_names_each_kind_of_problem():
    from dt.publish import station_search as ss
    keys = ["A:1", "A:2", "A:3"]
    roster = {"A:1": 66, "A:2": 22, "A:3": None}
    assert ss.primary_kv_problems(dict(roster), roster, keys) == []
    assert "no primary_kv entry" in ss.primary_kv_problems({"A:1": 66, "A:2": 22}, roster, keys)[0]
    assert "not published" in ss.primary_kv_problems({**roster, "Z:9": 66}, roster, keys)[0]
    secondary = ss.primary_kv_problems({**roster, "A:2": 6}, roster, keys)                    # the register column's 6 or 7 where the roster's primary is 22 or more
    assert len(secondary) == 1 and "not the roster's pri_kv" in secondary[0] and "'A:2'" in secondary[0]
    assert "positive integer" in ss.primary_kv_problems({**roster, "A:1": 0}, {**roster, "A:1": 0}, keys)[0]
    assert "positive integer" in ss.primary_kv_problems({**roster, "A:1": 66.5}, {**roster, "A:1": 66.5}, keys)[0]


def test_dropping_the_like_escaping_would_be_seen_a_percent_or_underscore_is_only_itself():
    """The fake applies LIKE as the database does, so a store that stopped escaping % and _ answers differently here (Reviewer's mutant)."""
    _, app = make()
    assert search(app, "partner", "q=%25")[1]["results"] == []                                    # q=% : no name or key starts with a percent sign
    assert [r["key"] for r in search(app, "partner", "q=KYUSHU%3A%25")[1]["results"]] == ["KYUSHU:%x"]
    assert search(app, "partner", "q=_")[1]["results"] == []                                      # q=_ : not "any one character"
    assert search(app, "partner", "q=%5C")[1]["results"] == []                                    # a lone backslash
