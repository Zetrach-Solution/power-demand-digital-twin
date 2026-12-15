"""dt/ingest/national_holidays.py's load through dlt (#1173, the ingestion pilot of decision 0059), on dlt's duckdb destination in tmp_path: no
server, no network. The CSV is made here in the Cabinet Office's layout (cp932, CRLF, its header); the Japanese text is written as escapes.

What is held: a load replaces the table whole and records dlt's load id on every row and in _dlt_loads; a second load replaces the first; the
replace goes through a staging copy in the scratch schema `staging` (insert-from-staging); a refused file loads nothing and the old rows stay; the
frozen schema contract refuses a new column and the old rows stay; and the postgres destination is built from dt/db's DSN with the same options.
"""

import datetime as dt

import dlt
import duckdb
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed

from dt.ingest import national_holidays as nh

D = dt.date
H = nh.SUBSTITUTE_OR_CITIZENS
NEW_YEAR = "\u5143\u65e5"  # 'New Year's Day', as the file writes it
FIRST = [(D(2024, 1, 1), NEW_YEAR), (D(2024, 2, 11), "National Foundation Day"), (D(2024, 2, 12), H), (D(2024, 2, 23), "Emperor's Birthday")]
SECOND = [(D(2025, 1, 1), NEW_YEAR), (D(2025, 1, 13), "Coming of Age Day")]


def _csv(days, header=nh.HEADER):
    return ("\r\n".join([header] + [f"{d.year}/{d.month}/{d.day},{n}" for d, n in days]) + "\r\n").encode(nh.ENCODING)


@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    """run() turns dlt's telemetry off in the process environment; monkeypatch puts the variable back after each test."""
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _db(tmp_path):
    return tmp_path / "warehouse.duckdb"


def _load(tmp_path, raw, batch, extra=None):
    """The file through parse, classify, items and run, as main() does, into a duckdb file; dlt's working state in a fresh directory each
    time, as main() gives it, so the state comes back from the destination."""
    data = nh.items(nh.classify(nh.parse(raw)), nh.sha256(raw), batch)
    for row in data:
        row.update(extra or {})
    destination = dlt.destinations.duckdb(credentials=str(_db(tmp_path)), **nh.destination_options())
    return nh.run(data, destination, tmp_path / f"work_{batch}")


def _query(tmp_path, sql):
    with duckdb.connect(str(_db(tmp_path)), read_only=True) as c:
        return c.execute(sql).fetchall()


def _table(tmp_path):
    return _query(tmp_path, "SELECT holiday_date, name_ja, kind, load_batch_id, _dlt_load_id FROM public_data.national_holiday ORDER BY 1")


def test_a_load_replaces_the_table_whole_and_records_dlts_load_id(tmp_path):
    load_id = _load(tmp_path, _csv(FIRST), 7)
    assert _table(tmp_path) == [(D(2024, 1, 1), NEW_YEAR, "national_holiday", 7, load_id),
                                (D(2024, 2, 11), "National Foundation Day", "national_holiday", 7, load_id),
                                (D(2024, 2, 12), H, "substitute_holiday", 7, load_id),
                                (D(2024, 2, 23), "Emperor's Birthday", "national_holiday", 7, load_id)]
    assert _query(tmp_path, "SELECT DISTINCT source_id, source_sha256 FROM public_data.national_holiday") == [(nh.SOURCE_ID, nh.sha256(_csv(FIRST)))]
    assert _query(tmp_path, "SELECT count(DISTINCT _dlt_id) FROM public_data.national_holiday") == [(len(FIRST),)]
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [(load_id, nh.PIPELINE, 0)]
    import os
    assert os.environ["RUNTIME__DLTHUB_TELEMETRY"] == "false"


def test_the_replace_goes_through_a_staging_copy_in_the_scratch_schema(tmp_path):
    load_id = _load(tmp_path, _csv(FIRST), 7)
    # insert-from-staging: the rows were written to staging.national_holiday first, and copied from there; truncate-and-insert has no copy
    assert _query(tmp_path, "SELECT count(*), min(_dlt_load_id) FROM staging.national_holiday") == [(len(FIRST), load_id)]
    tables = {(s, t) for s, t in _query(tmp_path, "SELECT table_schema, table_name FROM information_schema.tables")}
    assert {(s, t) for s, t in tables if s == "public_data"} == {("public_data", "national_holiday"), ("public_data", "_dlt_loads"),
                                                                ("public_data", "_dlt_version"), ("public_data", "_dlt_pipeline_state")}
    assert {s for s, _ in tables} <= {"public_data", "staging", "main"}     # no other schema: the staging dataset is `staging` itself
    assert {f"{s}.{t}" for s, t in tables if s in ("public_data", "staging")} <= set(nh.RELATIONS)   # every relation migrate_202612152330 makes


def test_a_second_load_replaces_the_first(tmp_path):
    first = _load(tmp_path, _csv(FIRST), 7)
    second = _load(tmp_path, _csv(SECOND), 8)
    assert first != second
    assert _table(tmp_path) == [(D(2025, 1, 1), NEW_YEAR, "national_holiday", 8, second),
                                (D(2025, 1, 13), "Coming of Age Day", "national_holiday", 8, second)]
    assert sorted(r[0] for r in _query(tmp_path, "SELECT load_id FROM public_data._dlt_loads WHERE status = 0")) == sorted([first, second])


def test_a_refused_file_loads_nothing_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _csv(FIRST), 7)
    before = _table(tmp_path)
    with pytest.raises(nh.Refused, match="header"):
        _load(tmp_path, _csv(SECOND, header="date,name"), 8)
    with pytest.raises(nh.Refused, match="neither"):                      # a label no rule of the Act explains
        _load(tmp_path, _csv([(D(2025, 6, 2), H)]), 9)
    assert _table(tmp_path) == before


def test_the_frozen_schema_refuses_a_new_column_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _csv(FIRST), 7)
    before = _table(tmp_path)
    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, _csv(SECOND), 8, extra={"extra_column": "x"})
    assert _table(tmp_path) == before
    columns = {c for (c,) in _query(tmp_path, "SELECT column_name FROM information_schema.columns WHERE table_name = 'national_holiday'")}
    assert "extra_column" not in columns


def test_the_postgres_destination_is_built_from_dt_dbs_dsn(monkeypatch):
    from dt.db import client

    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    monkeypatch.setenv("DT_DSN", "postgresql://pgdt_platform@db.example:5433/pgdt_db?sslmode=require")
    seen = {}
    real = dlt.destinations.postgres
    monkeypatch.setattr(dlt.destinations, "postgres", lambda **kw: seen.update(kw) or real(**kw))
    destination = nh.postgres_destination()
    assert seen == {"credentials": nh.postgres_credentials(client.dsn_fields()), "create_indexes": False,
                    "replace_strategy": "insert-from-staging", "staging_dataset_name_layout": "staging"}
    assert seen["credentials"] == {"database": "pgdt_db", "username": "pgdt_platform", "host": "db.example", "port": 5433,
                                   "query": {"sslmode": "require"}}
    assert destination.destination_type.endswith("postgres")              # the real factory takes them; nothing connects
    monkeypatch.setenv("DT_DSN", "")
    with pytest.raises(SystemExit, match="needs the session's DSN"):
        nh.postgres_destination()
