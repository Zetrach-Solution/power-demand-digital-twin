"""The dataset catalogue (GET /v1/datasets) and the dataset files (GET /v1/export/dataset): rows generated from dbt's manifest, files exported from the
sealed run. A fixture manifest and a fake store stand in for dbt and the publication database; the real dbt definitions are read at the end."""
import datetime
import hashlib
import io
import json
import pathlib
import re
import sys
import threading
import zipfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt import disclosure  # noqa: E402
from dt.api import app as api  # noqa: E402
from dt.api import dataset_export, datasets, series_export  # noqa: E402
from dt.api import export as hroom_export  # noqa: E402
from dt.api import store as pubstore
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

RUN = "fill9.run-id-SECRET-0042"  # a run id no file, name, header or answer may carry
BUILT = "2026-11-16"
STATIONS = [("HOKKAIDO/0001", "HOKKAIDO"), ("HOKKAIDO/0002", "HOKKAIDO"), ("TEPCO/kana", "TEPCO")]  # in the register's order; TEPCO/kana has no series
NOTES = {
    "workbench.Series export, title": {"en": "Estimated hourly values built {built}.", "ja": "(ja) values built {built}."},
    "workbench.Series export, terms": {"en": "For the member's own use.", "ja": "(ja) own use only."},
    "headroom.Download, file note, member": {"en": "Headroom built {built}, as of {date}.", "ja": "(ja) built {built}, as of {date}."},
}


def series(key, offset):
    return (np.arange(HOURS, dtype=np.float32) % 24) + offset


class FakeStore:
    """The PubStore methods the dataset files and the catalogue call, answering for one sealed run."""

    def __init__(self, run=RUN):
        self._run = run
        self.tables = {
            "station": [
                {"station_key": k, "name": f"name {k}", "utility": a, "operating_capacity_mw": 10.0 + i, "operating_capacity_source": "opcap_mva", "primary_kv": 66}
                for i, (k, a) in enumerate(STATIONS)
            ],
            "area": [{"utility": "HOKKAIDO", "name_en": "Hokkaido"}, {"utility": "TEPCO", "name_en": "Tokyo"}],
        }

    def run(self, run_id=None, view="member"):
        return self._run

    def built_on(self, run, view="member"):
        return BUILT if run == self._run else None

    def fiscal_year(self, run, view="member"):
        return 2024  # the build record's year (#1924)

    def dataset_stations(self, run, view="member"):
        return [{"station_key": k, "utility": a} for k, a in STATIONS]

    def series_export_arrays(self, run, keys, view="member", stored=("net", "gross", "pv")):
        have = {"HOKKAIDO/0001": 1.0, "HOKKAIDO/0002": 2.0}
        return {k: {name: series(k, have[k] + j) for j, name in enumerate(stored)} for k in keys if k in have}

    def dataset_table(self, run, table, sources, order_by, view="member"):
        rows = sorted(self.tables[table], key=lambda r: tuple(str(r[c]) for c in order_by))
        return [{c: r[c] for c in sources} for r in rows]

    def copy_rows(self, run, keys, view="member"):
        return {k: NOTES[k] for k in keys if k in NOTES}

    def headroom_export(self, kind, lang, run, view="member"):
        rows = [{"station_key": "HOKKAIDO/0001", "utility": "HOKKAIDO", "name": "name 1", "operating_capacity_mw": 10.0, "operating_capacity_source": "opcap_mva", "reached90": 3.5,
                 "long_feeder_likely": False, "as_of": datetime.date(2026, 11, 15), "claim_id": "headroom-indicative", "basis": "model estimate"}]
        return {"kind": kind, "built": BUILT, "asOf": "2026-11-15", "note": NOTES["headroom.Download, file note, member"][lang],
                "rows": rows if kind == "reverse" else [dict(rows[0], reached90=1.25)]}


def column(name, data_type, description="A column.", **meta):
    return {"name": name, "description": description, "data_type": data_type, "meta": meta, "config": {"meta": meta}}


def source(dataset_id, identifier, columns, published=True, **dataset):
    d = {"id": dataset_id, "published": published, "order": 10, "group": "estimate", "copy": f"workbench.Dataset, {dataset_id}", "unit": "MW",
         "grain": "station_hour", "period": "hours", "areas": "register", "shape": "hourly_series", "variable": "net", "disclosure_grain": "station_hourly",
         "csv": "zip_by_area", "file_notes": ["workbench.Series export, title", "workbench.Series export, terms"]}
    d.update(dataset)
    meta = {"dataset": d}
    return {"unique_id": f"source.pgdt.pgdt_pub.{dataset_id}", "name": dataset_id, "schema": "pub", "identifier": identifier, "description": f"The {dataset_id}.",
            "source_meta": {"served_from": "pgdt_pub"}, "meta": meta, "config": {"meta": meta}, "columns": {c["name"]: c for c in columns}}


NET = source("estimated_net_flow", "station_series",
             [column("station_key", "text"), column("hour_jst", "timestamp with time zone"), column("estimated_net_mw", "real", unit="MW")])
PV = source("estimated_pv", "station_series", [column("station_key", "text"), column("hour_jst", "timestamp with time zone"), column("estimated_pv_mw", "real")],
            variable="pv", order=20)
REGISTER = source("station_register", "station",
                  [column("station_key", "text"), column("station_name", "text", **{"from": "name"}), column("area", "text", **{"from": "utility"}),
                   column("operating_capacity_mw", "real", **{"from": "operating_capacity_mw"})],
                  group="register_grid", unit=None, grain="station", period="built", shape="table", variable=None, order_by=["utility", "station_key"],
                  disclosure_grain="station_summary", csv="file", file_notes=["workbench.Series export, terms"])
HEADROOM = source("indicative_headroom", "station_headroom", [column(c, t) for c, t in zip(dataset_export.HEADROOM_COLUMNS, (
    "text", "text", "text", "text", "real", "real", "real", "text", "boolean", "date", "date", "text", "text", "text"), strict=True)],
    grain="station_year", period="fiscal_year", shape="headroom", variable=None, disclosure_grain="station_summary", csv="file", order=40,
    file_notes=["headroom.Download, file note, member", "workbench.Series export, terms"])


def write_manifest(path, *sources):
    path.write_text(json.dumps({"sources": {s["unique_id"]: s for s in sources}, "nodes": {}}), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Downloads switched on: a manifest, a kept export folder and a kept audit location, all outside the working tree."""
    manifest = tmp_path / "manifest.json"
    monkeypatch.setenv(datasets.MANIFEST_ENV, str(manifest))
    monkeypatch.setenv(dataset_export.EXPORT_ENV, str(tmp_path / "exports"))
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(tmp_path / "audit.jsonl"))
    return {"manifest": manifest, "exports": tmp_path / "exports", "audit": tmp_path / "audit.jsonl"}


def app(store=None):
    return api.create_app(store or FakeStore(), resolve=resolve)


def catalogue(application, audience="partner"):
    """The catalogue after any build it started has finished: the first call lists the ready datasets and starts the rest."""
    got = call(application, "/v1/datasets", audience=audience)
    warming = application.state.dataset_files._warming
    if warming is not None:
        warming.join(timeout=120)
    got = call(application, "/v1/datasets", audience=audience)
    assert got["status"] == 200, got
    return json.loads(got["body"])


def ids(body):
    return [d["id"] for d in body["datasets"]]


def download(application, dataset_id, fmt, audience="partner"):
    return call(application, "/v1/export/dataset", audience=audience, query=f"dataset={dataset_id}&format={fmt}")


def delivered(env):
    """The audit's records of dataset files delivered."""
    if not env["audit"].exists():
        return []
    return [line for line in env["audit"].read_text(encoding="utf-8").splitlines() if "dataset file" in line]


def csv_rows(text):
    """The data rows of one CSV: the `#` header block and the column line left out."""
    lines = [line for line in text.lstrip("\ufeff").split("\n") if line]
    body = [line for line in lines if not line.startswith("#")]
    return body[0].split(","), body[1:]


def epoch_seconds(iso):
    return int(datetime.datetime.fromisoformat(iso).timestamp())


def plain(table):
    """The table with each zone-aware timestamp as an integer count since the epoch, in the column's own unit. pyarrow turns a zone-aware value into Python by trying `import pytz`
    once per value, and pytz is not in the lock: on a year of hours that costs tens of seconds, and over two minutes inside the full suite."""
    for i, field in enumerate(table.schema):
        if pa.types.is_timestamp(field.type) and field.type.tz is not None:
            table = table.set_column(i, field.name, table.column(i).cast(pa.int64()))
    return table


# ---- the catalogue is generated from the manifest -----------------------------------------------------------------------------------------------
def test_a_dataset_added_to_the_manifest_appears_with_no_other_change_and_a_removed_one_disappears(env):
    application = app()
    write_manifest(env["manifest"], REGISTER)
    assert ids(catalogue(application)) == ["station_register"]
    write_manifest(env["manifest"], REGISTER, NET)  # one more source entry, nothing else
    assert ids(catalogue(application)) == ["estimated_net_flow", "station_register"]  # the page's order: group, then the declared order
    write_manifest(env["manifest"], NET)  # removed from the manifest: gone, though its files are still on disk
    assert ids(catalogue(application)) == ["estimated_net_flow"]


def test_a_dataset_the_manifest_does_not_mark_published_is_not_listed(env):
    write_manifest(env["manifest"], NET, source("estimated_pv", "station_series", PV["columns"].values(), published=False, variable="pv"))
    assert ids(catalogue(app())) == ["estimated_net_flow"]


def test_a_definition_missing_a_required_field_stops_the_catalogue(env):
    broken = json.loads(json.dumps(NET))
    del broken["meta"]["dataset"]["grain"]
    broken["config"]["meta"] = broken["meta"]
    with pytest.raises(datasets.DefinitionError, match="grain"):
        datasets.published({"sources": {"x": broken}})
    write_manifest(env["manifest"], broken)
    got = call(app(), "/v1/datasets", audience="partner")
    assert got["status"] == 503 and json.loads(got["body"])["code"] == "not-available"


@pytest.mark.parametrize("field, value", [("group", "forecasts"), ("shape", "cube"), ("disclosure_grain", "station_minute"), ("variable", "wind"),
                                          ("copy", "no stem"), ("file_notes", ["no stem"]), ("file_notes", ["_copy.order"])])
def test_a_definition_with_a_value_the_api_does_not_know_is_refused(field, value):
    broken = json.loads(json.dumps(NET))
    broken["meta"]["dataset"][field] = value
    broken["config"]["meta"] = broken["meta"]
    with pytest.raises(datasets.DefinitionError, match=field):
        datasets.definition(broken)


def test_a_published_definition_outside_schema_pub_of_the_publication_database_is_refused():
    for change in ({"schema": "canonical"}, {"source_meta": {}}):
        with pytest.raises(datasets.DefinitionError, match="schema pub"):
            datasets.definition({**NET, **change})


def test_two_published_definitions_with_one_id_are_refused():
    twin = dict(NET, unique_id="source.pgdt.pgdt_pub.twin")
    with pytest.raises(datasets.DefinitionError, match="share an id"):
        datasets.published({"sources": {"a": NET, "b": twin}})


def test_the_catalogue_states_what_a_recount_of_each_file_finds(env):
    write_manifest(env["manifest"], NET, REGISTER, HEADROOM)
    application = app()
    body = catalogue(application)
    assert body["builtOn"] == BUILT
    for entry in body["datasets"]:
        parquet = next(f for f in entry["files"] if f["format"] == "parquet")
        table = pq.read_table(io.BytesIO(download(application, entry["id"], "parquet")["body"]))
        assert parquet["rows"] == table.num_rows
        assert entry["stations"] == len(set(table.column("station_key").to_pylist()))
        assert entry["areas"] == len({k.split("/")[0] for k in table.column("station_key").to_pylist()})
        assert [c["name"] for c in entry["columns"]] == table.column_names
        for f in entry["files"]:
            got = download(application, entry["id"], f["format"])
            assert got["status"] == 200 and len(got["body"]) == f["bytes"] and hashlib.sha256(got["body"]).hexdigest() == f["sha256"]
    net = next(e for e in body["datasets"] if e["id"] == "estimated_net_flow")
    assert net["period"] == {"start": "2024-04-01", "end": "2025-03-31", "fiscalYear": 2024}  # counted from the first and last hour written
    assert next(e for e in body["datasets"] if e["id"] == "station_register")["period"] == {"asOf": BUILT}
    assert "version" not in json.dumps(body)  # the dataset version cannot be computed yet: none is shown


# ---- the files ----------------------------------------------------------------------------------------------------------------------------------
def test_an_hourly_file_holds_every_register_substation_for_every_hour_in_both_formats(env):
    write_manifest(env["manifest"], NET)
    application = app()
    catalogue(application)
    table = pq.read_table(io.BytesIO(download(application, "estimated_net_flow", "parquet")["body"]))
    assert table.num_rows == len(STATIONS) * HOURS
    assert table.column_names == ["station_key", "hour_jst", "estimated_net_mw"]
    keys, values = table.column("station_key").to_pylist(), table.column("estimated_net_mw").to_pylist()
    assert [k for k, _ in STATIONS] == list(dict.fromkeys(keys))  # the register's order
    assert values[:3] == [1.0, 2.0, 3.0] and all(v is None for k, v in zip(keys, values, strict=False) if k == "TEPCO/kana")  # no series: empty, never zero
    assert table.schema.field("hour_jst").type.tz == "+09:00"  # the hour in Japan time, as `isoformat` would print it
    hours = table.column("hour_jst").cast(pa.timestamp("s", tz="+09:00")).cast(pa.int64()).to_numpy()  # seconds since the epoch, never Python datetimes: see `plain`
    assert hours[0] == epoch_seconds("2024-04-01T00:00:00+09:00") and hours[HOURS - 1] == epoch_seconds("2025-03-31T23:00:00+09:00")
    meta = table.schema.metadata
    assert meta[b"pgdt.dataset"] == b"estimated_net_flow" and meta[b"pgdt.built"] == BUILT.encode() and b"built 2026-11-16" in meta[b"pgdt.notes.en"]
    archive = zipfile.ZipFile(io.BytesIO(download(application, "estimated_net_flow", "csv")["body"]))
    assert sorted(archive.namelist()) == ["estimated_net_flow_HOKKAIDO.csv", "estimated_net_flow_TEPCO.csv"]  # one CSV per area
    total = 0
    for name in archive.namelist():
        header, rows = csv_rows(archive.read(name).decode("utf-8"))
        assert header == ["station_key", "hour_jst", "estimated_net_mw"]
        total += len(rows)
    assert total == len(STATIONS) * HOURS
    _, tepco = csv_rows(archive.read("estimated_net_flow_TEPCO.csv").decode("utf-8"))
    assert tepco[0] == '"TEPCO/kana","2024-04-01T00:00:00+09:00",'  # an empty cell, never zero
    _, hokkaido = csv_rows(archive.read("estimated_net_flow_HOKKAIDO.csv").decode("utf-8"))
    assert hokkaido[1] == '"HOKKAIDO/0001","2024-04-01T01:00:00+09:00",2'


def test_a_table_file_holds_the_declared_columns_read_from_the_named_table_columns(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    catalogue(application)
    got = download(application, "station_register", "csv")
    text = got["body"].decode("utf-8")
    assert text.startswith("\ufeff# dataset: station_register\n# built: 2026-11-16\n# For the member's own use.\n# (ja) own use only.\n")
    header, rows = csv_rows(text)
    assert header == ["station_key", "station_name", "area", "operating_capacity_mw"]
    assert rows == ['"HOKKAIDO/0001","name HOKKAIDO/0001","HOKKAIDO",10', '"HOKKAIDO/0002","name HOKKAIDO/0002","HOKKAIDO",11', '"TEPCO/kana","name TEPCO/kana","TEPCO",12']
    assert got["headers"][b"content-disposition"] == b'attachment; filename="pgdt_station_register_2026-11-16.csv"'
    assert got["headers"][b"content-type"].startswith(b"text/csv")


def test_the_headroom_file_holds_both_sides_and_fills_its_note_with_the_dates(env):
    write_manifest(env["manifest"], HEADROOM)
    application = app()
    catalogue(application)
    table = pq.read_table(io.BytesIO(download(application, "indicative_headroom", "parquet")["body"]))
    assert table.column("kind").to_pylist() == ["reverse", "load"] and table.column("reached90_mw").to_pylist() == [3.5, 1.25]
    assert b"as of 2026-11-15" in table.schema.metadata[b"pgdt.notes.en"]
    # Every row carries the build date and the caveat, as the member headroom export does (docs/product/copy/headroom.md), in its columns and order.
    assert tuple(table.column_names) == hroom_export.MEMBER_COLUMNS
    assert table.column("operating_capacity_mw").to_pylist() == table.column("capacity_mw").to_pylist() == [10.0, 10.0]
    assert [d.isoformat() for d in table.column("built").to_pylist()] == [BUILT, BUILT]
    assert table.column("caveat").to_pylist() == ["Headroom built 2026-11-16, as of 2026-11-15."] * 2
    header, rows = csv_rows(download(application, "indicative_headroom", "csv")["body"].decode("utf-8"))
    assert header == list(hroom_export.MEMBER_COLUMNS) and all(r.endswith('"Headroom built 2026-11-16, as of 2026-11-15."') for r in rows)


def test_a_text_cell_a_spreadsheet_would_read_as_a_formula_is_guarded_in_the_csv_only(env):
    store = FakeStore()
    store.tables["station"][0]["name"] = "=HYPERLINK(1)"
    store.tables["station"][1]["name"] = "-minus"
    write_manifest(env["manifest"], REGISTER)
    application = app(store)
    catalogue(application)
    _, rows = csv_rows(download(application, "station_register", "csv")["body"].decode("utf-8"))
    assert rows[0].startswith('"HOKKAIDO/0001","\'=HYPERLINK(1)",') and rows[1].startswith('"HOKKAIDO/0002","\'-minus",')
    table = pq.read_table(io.BytesIO(download(application, "station_register", "parquet")["body"]))
    assert table.column("station_name").to_pylist()[:2] == ["=HYPERLINK(1)", "-minus"]  # the Parquet file keeps the value as it is


def test_a_build_that_fails_part_way_leaves_no_temporary_file(env, monkeypatch):
    class Failing(FakeStore):
        calls = 0

        def series_export_arrays(self, *a, **k):
            Failing.calls += 1
            if Failing.calls == 2:
                raise RuntimeError("the database went away")
            return super().series_export_arrays(*a, **k)

    monkeypatch.setattr(dataset_export, "CHUNK", 1)
    write_manifest(env["manifest"], NET)
    application = app(Failing())
    assert download(application, "estimated_net_flow", "parquet")["status"] == 503
    assert [p.name for p in (env["exports"] / RUN).iterdir()] == []  # nothing half-written, no record, no .tmp file


def test_a_change_of_the_writing_rebuilds_the_files_it_made(env, monkeypatch):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    catalogue(application)
    record = json.loads((env["exports"] / RUN / "station_register.csv.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(dataset_export, "FORMAT_VERSION", dataset_export.FORMAT_VERSION + 1)
    files = application.state.dataset_files
    assert files.ready(RUN, datasets.by_id(datasets.load(), "station_register")) is None  # made the old way: not served as it is
    assert download(application, "station_register", "csv")["status"] == 200
    assert json.loads((env["exports"] / RUN / "station_register.csv.json").read_text(encoding="utf-8"))["signature"] != record["signature"]


# ---- how many at once, and HEAD -----------------------------------------------------------------------------------------------------------------
def test_without_a_delivery_bound_in_the_policy_nothing_is_switched_on(env, monkeypatch):
    write_manifest(env["manifest"], REGISTER)
    real = disclosure.policy()
    for bound in ({}, {"max_concurrent": 0}, {"max_concurrent": "2"}):
        monkeypatch.setattr(disclosure, "policy", lambda bound=bound: dict(real, dataset_export=bound))
        application = app()
        for got in (call(application, "/v1/datasets", audience="partner"), download(application, "station_register", "csv")):
            assert got["status"] == 503 and json.loads(got["body"])["code"] == "not-available"


def test_above_the_delivery_bound_the_download_is_503_and_nothing_is_read_or_recorded(env, monkeypatch):
    write_manifest(env["manifest"], REGISTER)
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, dataset_export={"max_concurrent": 1}))
    application = app()
    catalogue(application)
    files = application.state.dataset_files
    assert files.begin_delivery(1)  # one delivery in progress
    got = download(application, "station_register", "csv")
    assert got["status"] == 503 and json.loads(got["body"])["code"] == "busy"
    assert delivered(env) == []
    files.end_delivery()
    assert download(application, "station_register", "csv")["status"] == 200
    assert files._sending == 0  # the slot is given back after each delivery


def test_head_of_a_download_states_the_file_s_size_and_builds_reads_hashes_and_records_nothing(env, monkeypatch):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    query = "dataset=station_register&format=csv"
    got = call(application, "/v1/export/dataset", audience="partner", method="HEAD", query=query)
    assert got["status"] == 503 and not (env["exports"] / RUN).exists()  # not built yet: HEAD does not build it
    catalogue(application)
    record = json.loads((env["exports"] / RUN / "station_register.csv.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda self: pytest.fail("HEAD read the file"))
    monkeypatch.setattr(dataset_export.DatasetFiles, "ensure", lambda *a: pytest.fail("HEAD built or opened a delivery"))  # the route hashes only what it read
    got = call(application, "/v1/export/dataset", audience="partner", method="HEAD", query=query)
    assert got["status"] == 200 and got["body"] == b""
    assert got["headers"][b"content-length"] == str(record["bytes"]).encode()
    assert got["headers"][b"content-disposition"] == b'attachment; filename="pgdt_station_register_2026-11-16.csv"'
    assert delivered(env) == []  # no delivery recorded


def test_a_file_built_under_another_definition_is_rebuilt_not_served(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    catalogue(application)
    renamed = json.loads(json.dumps(REGISTER))
    renamed["columns"]["capacity_mw"] = dict(renamed["columns"].pop("operating_capacity_mw"), name="capacity_mw")
    write_manifest(env["manifest"], renamed)
    header, _ = csv_rows(download(application, "station_register", "csv")["body"].decode("utf-8"))
    assert header[-1] == "capacity_mw"


def test_a_file_that_differs_from_its_record_is_not_served(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    catalogue(application)
    path = env["exports"] / RUN / "station_register.csv"
    path.write_bytes(path.read_bytes().replace(b"name", b"nome"))  # same size, other bytes
    assert download(application, "station_register", "csv")["status"] == 503


def test_each_delivery_is_recorded_with_its_run_id_and_sha256_in_the_audit_only(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    entry = catalogue(application)["datasets"][0]
    got = download(application, "station_register", "parquet")
    assert got["status"] == 200
    line = json.loads(env["audit"].read_text(encoding="utf-8").splitlines()[-1])
    sha = next(f["sha256"] for f in entry["files"] if f["format"] == "parquet")
    assert line["grain"] == "station_summary" and RUN in line["what"] and sha in line["what"] and line["allowed"]


# ---- what a member never receives ---------------------------------------------------------------------------------------------------------------
def test_no_run_id_in_any_answer_body_file_or_header(env):
    write_manifest(env["manifest"], NET, REGISTER, HEADROOM)
    application = app()
    answers = [call(application, "/v1/datasets", audience="partner")]
    body = catalogue(application)
    answers.append(call(application, "/v1/datasets", audience="partner"))
    for entry in body["datasets"]:
        for fmt in dataset_export.FORMATS:
            answers.append(download(application, entry["id"], fmt))
    answers += [download(application, "nothing", "csv"), download(application, "station_register", "xlsx"), download(application, "station_register", "csv", audience=None)]
    needle = RUN.encode()
    for got in answers:
        assert needle not in got["body"] and not any(needle in k or needle in v for k, v in got["headers"].items())
        if got["body"].startswith(b"PK"):
            archive = zipfile.ZipFile(io.BytesIO(got["body"]))
            assert all(needle not in archive.read(n) and needle.decode() not in n for n in archive.namelist())
        if got["body"].startswith(b"PAR1"):
            table = pq.read_table(io.BytesIO(got["body"]))
            assert needle.decode() not in json.dumps({k.decode(): v.decode() for k, v in table.schema.metadata.items()}, ensure_ascii=False)
            assert needle.decode() not in json.dumps(plain(table).to_pylist(), default=str)
    assert re.search(rb"version", answers[1]["body"]) is None


def test_signed_out_is_401_and_the_public_audience_cannot_reach_the_files(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    assert call(application, "/v1/datasets")["status"] == 401
    assert download(application, "station_register", "csv", audience=None)["status"] == 401
    assert download(application, "station_register", "csv", audience="public")["status"] == 401  # not an audience the token can carry


@pytest.mark.parametrize("query", ["dataset=station_register", "format=csv", "dataset=station_register&format=xlsx",
                                   "dataset=station_register&format=csv&format=csv", "dataset=station_register&format=csv&lang=ja"])
def test_a_malformed_download_request_is_400(env, query):
    write_manifest(env["manifest"], REGISTER)
    got = call(app(), "/v1/export/dataset", audience="partner", query=query)
    assert got["status"] == 400 and json.loads(got["body"])["code"] == "bad-request"


def test_an_unknown_dataset_is_404_and_a_member_naming_a_run_is_refused(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    assert download(application, "measured_flow", "csv")["status"] == 404
    assert call(application, "/v1/export/dataset", audience="partner", query=f"dataset=station_register&format=csv&run_id={RUN}")["status"] == 400
    assert call(application, "/v1/datasets", audience="partner", query=f"run_id={RUN}")["status"] == 400


@pytest.mark.parametrize("unset", [datasets.MANIFEST_ENV, dataset_export.EXPORT_ENV, disclosure.AUDIT_ENV])
def test_without_a_manifest_an_export_folder_or_a_kept_audit_location_nothing_is_switched_on(env, monkeypatch, unset):
    write_manifest(env["manifest"], REGISTER)
    monkeypatch.delenv(unset)
    if unset == datasets.MANIFEST_ENV:
        monkeypatch.setattr(datasets, "DEFAULT_MANIFEST", env["manifest"].with_name("absent.json"))
    application = app()
    for got in (call(application, "/v1/datasets", audience="partner"), download(application, "station_register", "csv")):
        assert got["status"] == 503 and json.loads(got["body"])["code"] == "not-available"


def test_an_export_folder_inside_the_working_tree_or_relative_is_refused(monkeypatch):
    for value in (str(REPO / "artifacts" / "exports"), "exports"):
        assert dataset_export.export_problem({dataset_export.EXPORT_ENV: value})


def test_concurrent_checks_of_one_export_folder_all_find_it_writable(tmp_path):
    # Every catalogue and download request checks the folder; requests run in threads, so one check must not remove another's write probe.
    env = {dataset_export.EXPORT_ENV: str(tmp_path / "exports")}
    workers, rounds = 8, 50
    start = threading.Barrier(workers)
    found: list[str | None] = []
    guard = threading.Lock()

    def check() -> None:
        start.wait()
        got = [dataset_export.export_problem(env) for _ in range(rounds)]
        with guard:
            found.extend(got)

    threads = [threading.Thread(target=check) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(found) == workers * rounds
    assert [p for p in found if p is not None] == []
    assert not list((tmp_path / "exports").glob(".write-probe-*"))


# ---- the store's reads --------------------------------------------------------------------------------------------------------------------------
def test_the_store_reads_a_table_by_plain_names_only_and_the_series_by_known_columns_only():
    seen = []

    def query(view, sql, params=()):
        seen.append((view, sql, params))
        return [{"fiscal_year": 2024}] if sql == pubstore.RUN_YEAR else []

    store = pubstore.PubStore(query, "t")
    store.dataset_table(RUN, "station", ["station_key", "name"], ["utility", "station_key"])
    assert seen[-1][1] == 'SELECT t.station_key, t.name FROM pub.station t WHERE t.run_id = %s ORDER BY t.utility::text COLLATE "C", t.station_key::text COLLATE "C"'
    assert seen[-1][2] == (RUN,)
    for bad in (("station; drop", ["a"], ["a"]), ("station", ["a b"], ["a"]), ("station", ["a"], ["a)"])):
        with pytest.raises(ValueError):
            store.dataset_table(RUN, *bad)
    store.series_export_arrays(RUN, ["A/1"], stored=("pv",))
    assert seen[-1][1].startswith("SELECT station_key, pv FROM pub.station_series")
    with pytest.raises(ValueError):
        store.series_export_arrays(RUN, ["A/1"], stored=("pv; drop",))


# ---- the real definitions -----------------------------------------------------------------------------------------------------------------------
PUBLISHED = REPO / "dbt" / "models" / "published"


def real_sources():
    """The dbt files of the published datasets, each table entry shaped as dbt's manifest shapes a source (columns keyed by name)."""
    out = {}
    for path in sorted(PUBLISHED.glob("*.yml")):
        for src in yaml.safe_load(path.read_text(encoding="utf-8"))["sources"]:
            for t in src["tables"]:
                out[f"source.pgdt.{src['name']}.{t['name']}"] = {
                    "unique_id": f"source.pgdt.{src['name']}.{t['name']}", "name": t["name"], "schema": src["schema"], "identifier": t.get("identifier"),
                    "description": t.get("description"), "source_meta": src.get("meta") or {}, "meta": t.get("meta") or {},
                    "columns": {c["name"]: c for c in t.get("columns") or []}}
    return out


def copy_rows(stem):
    """{row: (en, ja)} of a copy file, by the product text loader's own rule."""
    from dt.publish import product_text
    found = product_text.load(REPO / "docs" / "product" / "copy" / f"{stem}.md")
    return {k: (found.en.get(k), found.ja.get(k)) for k in set(found.en) | set(found.ja)}


#   The files of models/published that declare the tables the API reads and that are no dataset of their own (their exposures, dbt/models/exposures.yml).
TABLE_FILES = {"read_models", "metadata"}


def test_every_real_definition_is_complete_and_one_file_declares_one_dataset():
    found = datasets.published({"sources": real_sources()})
    assert {d.id for d in found} == {"estimated_net_flow", "estimated_pv", "estimated_total_demand", "station_register", "indicative_headroom"}
    assert sorted(p.stem for p in PUBLISHED.glob("*.yml") if p.stem not in TABLE_FILES) == sorted(d.id for d in found)


def test_a_file_of_the_tables_the_api_reads_declares_no_dataset():
    """A table there carries no `meta.dataset` at all, so it can never be listed as a dataset, published or not."""
    assert {p.stem for p in PUBLISHED.glob("*.yml")} >= TABLE_FILES
    for stem in sorted(TABLE_FILES):
        for src in yaml.safe_load((PUBLISHED / f"{stem}.yml").read_text(encoding="utf-8"))["sources"]:
            assert all("dataset" not in (t.get("meta") or {}) for t in src["tables"]), stem


def test_the_real_hourly_datasets_use_the_series_export_s_column_names_and_the_headroom_its_columns():
    for d in datasets.published({"sources": real_sources()}):
        if d.shape == "hourly_series":
            assert d.column_names == ("station_key", "hour_jst", series_export.VARIABLES[d.variable][1])
        if d.shape == "headroom":
            assert d.column_names == dataset_export.HEADROOM_COLUMNS


def test_every_real_dataset_has_its_title_and_summary_in_both_languages_and_its_notes_exist():
    for d in datasets.published({"sources": real_sources()}):
        stem, prefix = d.copy.split(".", 1)
        rows = copy_rows(stem)
        for row in (f"{prefix}, title", f"{prefix}, summary"):
            en, ja = rows.get(row, (None, None))
            assert en and ja, (d.id, row)
        for key in d.file_notes:
            note_stem, note_row = key.split(".", 1)
            en, ja = copy_rows(note_stem).get(note_row, (None, None))
            assert en and ja, (d.id, key)


def test_a_real_table_dataset_reads_columns_its_table_has():
    """The register dataset reads pub.station by name; the table's columns are the ones migrate_pub_002 and later migrations create."""
    sql = "\n".join(p.read_text(encoding="utf-8") for p in sorted((REPO / "db" / "pub").glob("migrate_pub_*.sql")))
    for d in datasets.published({"sources": real_sources()}):
        if d.shape == "table":
            for c in d.columns:
                assert re.search(rf"\b{c.source}\b", sql), (d.id, c.source)


def test_the_catalogue_and_the_download_are_in_the_contract_and_the_download_is_a_byte_route():
    spec = yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8"))
    assert "/v1/datasets" in spec["paths"] and "/v1/export/dataset" in spec["paths"]
    route = next(r for r in api.create_app(object()).routes if getattr(r, "path", "") == "/v1/export/dataset")
    assert route.openapi_extra[api.MEDIA_KEY] == "bytes" and all(r.startswith(api.MEMBER_SAFE_SCHEMAS) for r in route.openapi_extra[api.READS_KEY])


def test_head_of_a_download_answers_with_no_body(env):
    write_manifest(env["manifest"], REGISTER)
    application = app()
    catalogue(application)
    got = call(application, "/v1/export/dataset", audience="partner", method="HEAD", query="dataset=station_register&format=csv")
    assert got["status"] == 200 and got["body"] == b""

