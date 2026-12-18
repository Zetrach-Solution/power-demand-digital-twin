"""GET /v1/headroom/export (checklist item 6): the CSV of the stations that show a value, through the same disclosure rules as the rest of the API.

A byte route skips the JSON member disclosure, so what the file holds is proved here: the member file has the columns the product copy asks for and no run id, tier, layer or
reason; the internal file adds the run id and nothing else; text that a spreadsheet would run as a formula is neutralised; the kind is the same allow-list as the other
headroom paths; and the file is the map's stations, no more.
"""
import csv
import io
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402
from test_api_store import make_store  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import (
    disclose,  # noqa: E402
    export,  # noqa: E402
)


def get(audience, query, path="/v1/headroom/export"):
    _, store = make_store()
    return call(api.create_app(store, resolve=resolve), path, audience=audience, query=query)


def table(reply):
    text = reply["body"].decode("utf-8")
    assert text.startswith(chr(0xFEFF))
    return list(csv.reader(io.StringIO(text[1:])))


def test_a_member_file_has_the_columns_the_copy_asks_for_and_no_run_id():
    reply = get("partner", "kind=reverse")
    assert reply["status"] == 200 and reply["headers"][b"content-type"] == b"text/csv; charset=utf-8"
    assert reply["headers"][b"content-disposition"] == b'attachment; filename="headroom-reverse.csv"'
    rows = table(reply)
    assert tuple(rows[0]) == export.MEMBER_COLUMNS and "run_id" not in rows[0]
    first = dict(zip(rows[0], rows[1], strict=False))
    assert first["reached90_mw"] == "12.5" and first["capacity_mw"] == "40" and first["capacity_field"] == "opcap_mva" and first["claim_id"] == "c1"
    assert first["built"] == "2026-10-22" and first["as_of"] == "2026-10-22" and first["basis"] == "model estimate" and first["long_feeder_likely"] == "true"
    assert first["caveat"] == "Indicative headroom, built 2026-10-22, as of 2026-10-22."
    assert len(rows) == 3 and all(len(r) == len(rows[0]) for r in rows)
    assert first["operating_capacity_mw"] == first["capacity_mw"] == "40"


def test_both_files_carry_operating_capacity_right_after_the_deprecated_capacity_with_its_values():
    """The conformed name (dbt_prod.dim_substation.operating_capacity_mw) beside the deprecated one, for one data-platform release."""
    for audience in ("partner", "internal"):
        rows = table(get(audience, "kind=reverse"))
        at = rows[0].index("capacity_mw")
        assert rows[0][at + 1] == "operating_capacity_mw", audience
        assert len(rows) > 1 and all(r[at] == r[at + 1] for r in rows[1:]), audience


def test_nothing_a_member_may_not_see_is_in_the_member_file_by_name_or_by_value():
    reply = get("authenticated", "kind=reverse")
    header = table(reply)[0]
    hidden = {h.lower() for h in disclose.MEMBER_HIDDEN} | {"run_id", "runid", "tier", "valid_tier", "reason", "series_basis", "layer", "z1", "z1s", "z2", "no-published-flow"}
    assert not [h for h in header if h.lower() in hidden], header
    assert "r1" not in [cell for row in table(reply)[1:] for cell in row]


def test_the_internal_file_adds_the_run_id_and_its_caveat_names_the_run():
    rows = table(get("internal", "kind=reverse"))
    assert tuple(rows[0]) == export.INTERNAL_COLUMNS and rows[0][-1] == "run_id"
    first = dict(zip(rows[0], rows[1], strict=False))
    assert first["run_id"] == "r1" and first["caveat"] == "Indicative headroom, estimate r1, as of 2026-10-22."
    assert "layer" not in rows[0] and "reason" not in rows[0]


def test_both_audiences_get_the_same_stations_in_the_map_order_and_both_kinds_are_served():
    member, internal = table(get("partner", "kind=load")), table(get("internal", "kind=load"))
    assert [r[0] for r in member[1:]] == [r[0] for r in internal[1:]] == ["A/1", "B/7"]
    assert {r[3] for r in member[1:]} == {"load"}


def test_text_a_spreadsheet_would_run_as_a_formula_is_prefixed():
    rows = table(get("partner", "kind=reverse"))
    name = dict(zip(rows[0], rows[2], strict=False))["station_name"]
    assert name.startswith("'=")
    assert export.cell("+1") == "'+1" and export.cell("-x") == "'-x" and export.cell("@a") == "'@a" and export.cell("plain") == "plain"
    assert export.cell(None) == "" and export.cell(True) == "true" and export.cell(2.5) == "2.5"


def test_the_kind_is_the_one_allow_list_the_other_headroom_paths_use():
    for query in ("", "kind=Load", "kind=load&kind=reverse", "kind=other"):
        reply = get("partner", query)
        assert reply["status"] == 404 and reply["body"] == disclose.FIXED_404, query


def test_a_member_may_not_name_a_run_and_an_unknown_language_or_parameter_is_the_fixed_400():
    assert get("partner", "kind=reverse&run_id=r1")["status"] == 400
    assert get("partner", "kind=reverse&lang=fr")["status"] == 400
    assert get("partner", "kind=reverse&areas=A")["status"] == 400


def test_the_japanese_caveat_is_served_when_asked_and_a_missing_copy_row_stops_the_file():
    rows = table(get("partner", "kind=reverse&lang=ja"))
    ja = dict(zip(rows[0], rows[1], strict=False))
    assert ja["caveat"].startswith("Indicative ja")
    _, store = make_store()
    with pytest.raises(RuntimeError, match="cannot carry its caveat"):
        store.headroom_export("reverse", "ja", None, "internal")          # the fake database has no internal-variant row in Japanese


def test_a_japanese_file_says_its_area_kind_and_basis_values_in_japanese_under_the_same_column_names():
    rows = table(get("partner", "kind=reverse&lang=ja"))
    assert tuple(rows[0]) == export.MEMBER_COLUMNS
    ja = [dict(zip(rows[0], r, strict=False)) for r in rows[1:]]
    assert [r["area"] for r in ja] == ["ja area A", "ja area B"]  # the fake database's Japanese rows are ASCII stand-ins (the language rule)
    assert {r["kind"] for r in ja} == {"ja reverse"}
    assert [r["basis"] for r in ja] == ["ja model", "ja published"]
    load = table(get("partner", "kind=load&lang=ja"))
    assert {r[3] for r in load[1:]} == {"ja load"}
    en = table(get("partner", "kind=reverse"))
    basis = en[0].index("basis")
    assert [(r[2], r[3], r[basis]) for r in en[1:]] == [("A", "reverse", "model estimate"), ("B", "reverse", "built on a published flow")]


def test_a_value_with_no_copy_row_in_the_language_asked_stops_the_file():
    db, store = make_store()
    db.copy_gaps = {"workbench-controls.Map, area label, B"}
    with pytest.raises(RuntimeError, match=r"Map, area label, B.*cannot say its values"):
        store.headroom_export("reverse", "ja", None, "member")
    with pytest.raises(ValueError, match="basis value"):
        export.word_keys("reverse", [{"utility": "A", "basis": "something new"}])
    assert export.word_keys("load", [{"utility": "A", "basis": None}]) == {("kind", "load"): "headroom.Headroom, side, load",
                                                                          ("area", "A"): "workbench-controls.Map, area label, A"}


def test_the_file_note_never_carries_a_placeholder_and_the_route_is_a_declared_byte_route():
    with pytest.raises(ValueError):
        export.file_note("built {built} run {run}", "2026-10-22", "2026-10-22", None)
    with pytest.raises(ValueError):
        export.file_note("built {built} {other}", "2026-10-22", "2026-10-22", "r1")
    _, store = make_store()
    api.check_routes(api.create_app(store, resolve=resolve))                 # a byte route must declare reads in schema pub or metadata
    route = next(r for r in api.create_app(store, resolve=resolve).routes if getattr(r, "path", "") == "/v1/headroom/export")
    assert route.openapi_extra[api.GRAIN_KEY] == "station_summary" and route.openapi_extra[api.MEDIA_KEY] == "bytes"
