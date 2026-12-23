"""GET /v1/files: the catalogue of downloadable data files, as codes and measures. The fake database answers the statements the way the database would; a frame the run does not
hold (here the PV frame and the whole prefecture lens) is not listed, the exports generated for each request are not stored and not listed, and a member receives no value of any file."""
import datetime
import hashlib
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core import disclosure_rules  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

COLUMNS = ["u1", "u2", "u3"]
SHA = {n: hashlib.sha256(n.encode()).hexdigest() for n in ("frames_sha256", "frames_demand_sha256", "lens_municipality_net_sha256", "lens_municipality_pv_sha256", "lens_municipality_demand_sha256")}
LENS_UNITS = 2


class FilesDB:
    def __init__(self, built_at=datetime.datetime(2026, 11, 1, 3, 0, tzinfo=datetime.UTC)):
        self.calls, self.built_at = [], built_at

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql, params))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}] if params[0] == "r1" else []
        if "FROM metadata.build_info" in sql:
            return [{"built_at": self.built_at}] if params == ("r1",) else []
        if "length(frame) AS size FROM pub.frames" in sql:
            return [{"column_order": COLUMNS, "size": HOURS * len(COLUMNS) * 2}] if params[1] in ("net", "demand") else []
        if "FROM pub.lens_unit" in sql and "count(*)" in sql:
            return [{"n": LENS_UNITS if params[1] == "municipality" else 0}]
        if "SELECT 1 AS held FROM pub.lens_frame" in sql:
            return [{"held": 1}] if params[1] == "municipality" else []
        if "length(frame) AS size FROM pub.lens_frame" in sql:
            return [{"size": HOURS * LENS_UNITS * 2}] if params[1] == "municipality" else []
        if "FROM metadata.build_definition" in sql:
            return [{"name": n, "value": v} for n, v in SHA.items() if n in sql or n in params or any(isinstance(p, list) and n in p for p in params)]
        raise AssertionError(sql)


def make(**kwargs):
    db = FilesDB(**kwargs)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def body(app, audience="authenticated", query=""):
    out = call(app, "/v1/files", audience=audience, query=query)
    return out["status"], (json.loads(out["body"]) if out["body"] else None)


def stored_file_problems(files):
    """Every row of the catalogue is a stored file: a positive size, a full SHA-256 and a variable. A file generated for each request has none of these."""
    out = []
    for f in files:
        if not isinstance(f.get("bytes"), int) or f["bytes"] <= 0:
            out.append((f.get("id"), "no size"))
        if not isinstance(f.get("sha256"), str) or len(f["sha256"]) != 64 or set(f["sha256"]) - set("0123456789abcdef"):
            out.append((f.get("id"), "no sha256"))
        if f.get("variable") not in ("net", "pv", "demand"):
            out.append((f.get("id"), "no variable"))
    return out


def test_a_generated_entry_planted_in_the_catalogue_is_caught_by_the_stored_file_check():
    _, app = make()
    files = body(app)[1]["files"]
    assert stored_file_problems(files) == []
    planted = files + [{"id": "station_list", "grain": "station_summary", "covers": "register", "variable": None, "periodStart": "2024-04-01", "periodEnd": "2025-03-31",
                        "bytes": None, "sha256": None, "href": "/v1/export/stations"}]
    assert {reason for _, reason in stored_file_problems(planted)} == {"no size", "no sha256", "no variable"}
    assert stored_file_problems([dict(files[0], sha256="ab" * 31)]) == [(files[0]["id"], "no sha256")]          # a hash of the wrong length is caught too


def test_the_catalogue_lists_the_frames_and_lens_frames_the_run_holds_and_no_generated_export():
    _, app = make()
    status, got = body(app)
    assert status == 200 and "runId" not in got and got["builtAt"] == "2026-11-01T03:00:00+00:00"
    ids = [f["id"] for f in got["files"]]
    assert ids == ["frames_net", "frames_demand", "lens_municipality_net", "lens_municipality_pv", "lens_municipality_demand"]
    by = {f["id"]: f for f in got["files"]}
    net = by["frames_net"]
    assert net == {"id": "frames_net", "grain": "station_hourly", "covers": "register", "variable": "net", "periodStart": "2024-04-01", "periodEnd": "2025-03-31",
                   "bytes": HOURS * 3 * 2, "sha256": SHA["frames_sha256"], "href": "/v1/frames/file?variable=net"}
    assert by["frames_demand"]["sha256"] == SHA["frames_demand_sha256"]                       # each variable carries its own hash
    lens = by["lens_municipality_pv"]
    assert (lens["grain"], lens["covers"], lens["variable"], lens["bytes"], lens["sha256"], lens["href"]) == (
        "area_hourly", "municipality", "pv", HOURS * LENS_UNITS * 2, SHA["lens_municipality_pv_sha256"], "/v1/lens/municipality/frame?variable=pv")   # the full hash, not the etag's prefix
    assert not stored_file_problems(got["files"])                                                # a stored file has a size, a hash and a variable


def test_every_grain_is_a_code_of_the_disclosure_rules_and_every_file_has_the_same_keys():
    _, app = make()
    files = body(app)[1]["files"]
    assert {f["grain"] for f in files} <= set(disclosure_rules.GRAINS)
    assert len({tuple(sorted(f)) for f in files}) == 1 and {f["covers"] for f in files} <= {"register", "municipality", "prefecture"}


def test_an_unknown_run_is_404_and_the_public_audience_is_refused_before_the_store():
    db, app = make()
    assert body(app, "internal", query="run_id=nope")[0] == 404
    assert body(app, "internal", query="run_id=r1")[1]["runId"] == "r1"                           # an internal reader names a run and sees it; a member sees no run id
    assert body(app, query="run_id=r1")[0] == 400                                                  # a member names no run
    db.calls.clear()
    status, _ = body(app, audience="public")
    assert status == 401 and not db.calls                                                       # no audience, no catalogue: it sits behind login like the frames


def test_no_statement_reads_outside_the_publication_database_and_the_build_record():
    db, app = make()
    body(app, "internal")
    assert db.calls and not [c for c in db.calls if "validation" in c[1] or "pub_internal" in c[1]]
    assert all("metadata.build_" in c[1] or "pub." in c[1] or c[1] in (pubstore.LATEST_RUN, pubstore.KNOWN_RUN) for c in db.calls)


def test_a_lens_frame_whose_hash_the_build_did_not_record_is_left_out_with_one_warning_and_the_catalogue_still_answers(monkeypatch, caplog):
    monkeypatch.delitem(SHA, "lens_municipality_pv_sha256")
    _, app = make()
    with caplog.at_level("WARNING", logger="dt.api.store"):
        status, got = body(app)
    assert status == 200
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warned == ["build r1 holds a municipality pv frame but records no hash of it; GET /v1/files leaves it out"]
    assert [f["id"] for f in got["files"]] == ["frames_net", "frames_demand", "lens_municipality_net", "lens_municipality_demand"]
    assert not stored_file_problems(got["files"])


def test_a_lens_frame_the_run_never_held_is_left_out_without_a_warning(caplog):
    _, app = make()
    with caplog.at_level("WARNING", logger="dt.api.store"):
        status, got = body(app)
    assert status == 200 and not [r for r in caplog.records if r.levelname == "WARNING"]        # the prefecture frames are not held and not hashed: quiet
