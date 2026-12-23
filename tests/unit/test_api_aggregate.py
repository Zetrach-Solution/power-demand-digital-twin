"""GET /v1/aggregate: the hourly sum of a variable over the stations in scope, for the year or a window, on the audience's own eligible set when asked."""
import json
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402


def year(base):
    return np.arange(8760, dtype=np.float64) + base


class AggDB:
    """Area A: stations a1 (member and strict eligible), a2 (neither); area B: b1 (member eligible only). Series are ramps: hour h of station s is h + s's base."""
    BASE = {"a1": 1.0, "a2": 100.0, "b1": 1000.0}
    AREA = {"a1": "A", "a2": "A", "b1": "B"}
    MEMBER = {"a1", "b1"}
    STRICT = {"a1"}

    def __init__(self):
        self.calls = []

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql, params))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if "FROM pub.area" in sql:
            return [{"utility": "A"}, {"utility": "B"}]
        if "FROM pub.station s" in sql:
            offset, length, run, area = (1, 2 * 8760, *params) if len(params) == 2 else params      # the whole year (run, area) since the sums are kept per run
            eligible = AggDB.MEMBER if view == "member" else AggDB.STRICT
            only = "rank_eligible" in sql
            out = []
            for s in sorted(self.BASE):
                if self.AREA[s] == area and (not only or s in eligible):
                    out.append({"v": year(self.BASE[s]).astype("<f2")[(offset - 1) // 2:(offset - 1) // 2 + length // 2].tobytes()})
            return out
        raise AssertionError(sql)


def make():
    db = AggDB()
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def get(app, audience, query):
    got = call(app, "/v1/aggregate", audience=audience, query=query)
    return got["status"], (json.loads(got["body"]) if got["body"] else None)


def test_a_window_sums_the_stations_in_scope_hour_by_hour_and_names_its_first_hour():
    db, app = make()
    status, body = get(app, "internal", "variable=net&from=10&to=12")
    want = [(h + 1) + (h + 100) + (h + 1000) for h in (10, 11, 12)]
    assert status == 200 and body["values"] == want and body["from"] == 10 and body["runId"] == "r1"
    assert [p for _, sql, p in db.calls if "pub.station_series" in sql] == [("r1", "A"), ("r1", "B")]           # the whole year, once per area; the window is cut from the kept sum


def test_a_member_is_always_on_the_member_set_and_internal_chooses_and_each_uses_its_own_flag():
    db, app = make()
    member = get(app, "partner", "variable=pv&eligibleOnly=true&from=0&to=1")[1]["values"]
    assert member == [1 + 1000, 2 + 1001] and get(app, "internal", "variable=pv&eligibleOnly=true&from=0&to=1")[1]["values"] == [1, 2]
    assert get(app, "partner", "variable=pv&from=0&to=1")[1]["values"] == member                  # omitted means the member set for a member
    assert get(app, "internal", "variable=pv&from=0&to=0")[1]["values"] == [1 + 100 + 1000]       # internal may still ask for every station
    assert all("pub_internal" not in sql for view, sql, _ in db.calls if view == "member")


def test_a_member_cannot_ask_for_the_all_stations_sum_it_is_the_same_answer_as_any_refused_value():
    db, app = make()
    refused = [get(app, "partner", f"variable=net&eligibleOnly={v}&from=0&to=0") for v in ("false", "maybe", "0", "")]
    assert all(r == refused[0] and r[0] == 400 for r in refused), refused
    assert refused[0][1] == api.MEMBER_REFUSED and db.calls == []


@pytest.mark.parametrize("extra", ["stations=a1,a2", "station=a1", "prefecture=13", "pref=tokyo", "polygon=0,0,1,1", "bbox=0,0,1,1", "municipality=13101", "area=A",
                                   "keys=a1", "anything=1"])
def test_a_member_aggregate_accepts_only_a_whole_area_scope_any_finer_cut_gets_the_one_fixed_answer(extra):
    """The Validator's differencing record rests on whole-area scopes; a parameter that narrows below an area must never be quietly honoured or ignored."""
    db, app = make()
    assert get(app, "partner", f"variable=net&areas=A&from=0&to=0&{extra}") == (400, api.MEMBER_REFUSED)
    assert db.calls == []
    assert get(app, "internal", f"variable=net&areas=A&from=0&to=0&{extra}") == (400, api.MEMBER_REFUSED)   # the contract is the allow-list for both views (#1672)
    assert get(app, "partner", "variable=net&areas=A&from=0&to=0")[0] == 200 and get(app, "partner", "variable=net&from=0&to=0")[0] == 200


def test_a_small_area_is_summed_like_any_other_it_is_withheld_only_when_it_holds_no_station():
    """Area B holds one member station; there is no minimum group size (the project lead, 2026-11-13)."""
    _, app = make()
    status, body = get(app, "partner", "variable=net&areas=B&from=0&to=0")
    assert status == 200 and body["values"] == [1000]


def test_areas_narrow_the_scope_an_unknown_area_is_400_and_a_scope_with_no_station_is_404():
    _, app = make()
    assert get(app, "partner", "variable=net&areas=B&from=0&to=0")[1]["values"] == [1000]
    assert get(app, "internal", "variable=net&areas=B,A&from=0&to=0")[1]["values"] == [1101]
    assert get(app, "partner", "variable=net&areas=Z&from=0&to=0")[0] == 400
    assert get(app, "internal", "variable=net&areas=B&eligibleOnly=true&from=0&to=0") == (404, {"code": "no-data", "message": "no stations in scope"})


def test_without_a_window_the_year_is_served_and_no_from_key_appears():
    _, app = make()
    status, body = get(app, "internal", "variable=demand&areas=A")
    assert status == 200 and len(body["values"]) == 8760 and "from" not in body and body["values"][0] == 101.0
    assert body["values"][8759] == pytest.approx(float(np.float16(8759 + 1) + np.float16(8759 + 100)), abs=16)      # float16 rounding at the top of the range


@pytest.mark.parametrize("query", ["", "variable=gross", "variable=net&eligibleOnly=maybe", "variable=net&from=5", "variable=net&to=5", "variable=net&from=5&to=4",
                                   "variable=net&from=-1&to=4", "variable=net&from=0&to=8760", "variable=net&from=a&to=b"])
def test_a_bad_request_is_400_before_any_query_runs(query):
    db, app = make()
    status, body = get(app, "partner", query)
    assert status == 400 and body["code"] == "bad-request" and db.calls == []


def test_no_audience_is_401_and_an_unknown_run_is_404():
    _, app = make()
    assert call(app, "/v1/aggregate", query="variable=net")["status"] == 401

    class NoRun(AggDB):
        def __call__(self, view, sql, params=()):
            return [] if "run_id FROM" in sql else super().__call__(view, sql, params)

    assert get(api.create_app(pubstore.PubStore(NoRun(), "0.4.1"), resolve=resolve), "partner", "variable=net")[0] == 404


def test_a_member_aggregate_holds_the_run_id_nowhere_as_a_value():
    from test_api_disclosure import strings_of
    _, app = make()
    member = get(app, "partner", "variable=net&from=10&to=12")[1]
    internal = get(app, "internal", "variable=net&from=10&to=12")[1]
    assert "r1" in set(strings_of(internal)) and "r1" not in set(strings_of(member))
