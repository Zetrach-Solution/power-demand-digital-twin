"""dt/ingest/national_holidays.py on a small CSV built here in the Cabinet Office's own layout (cp932, CRLF,
its header). The dates are public calendar facts, chosen to exercise each rule of the Act on National
Holidays. Ordinary holidays carry English stand-in names: the rules read only whether a day is labelled
SUBSTITUTE_OR_CITIZENS or is a day made a holiday by its own act, and those two are the file's own Japanese
text, written as escapes. No network, no database."""
import datetime as dt
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dt.ingest import national_holidays as nh  # noqa: E402

D = dt.date
H = nh.SUBSTITUTE_OR_CITIZENS
ACT_2019 = "\u4f11\u65e5\uff08\u795d\u65e5\u6271\u3044\uff09"     # 'holiday (treated as a national holiday)', 2019

# 2008: 5/4 (Sunday) is followed by 5/5, a holiday, so the substitute is 5/6 (a run of holidays, Art. 3(2)).
# 2019: the enthronement year. 5/1 is a holiday by its own act; 4/30 and 5/2 fall between two holidays (Art. 3(3));
#       5/5 is a Sunday, so 5/6 is its substitute.
# 2026: 9/22 falls between Respect for the Aged Day and the autumnal equinox (Art. 3(3)).
DAYS = [
    (D(2008, 5, 3), "Constitution Day"), (D(2008, 5, 4), "Greenery Day"), (D(2008, 5, 5), "Children's Day"),
    (D(2008, 5, 6), H),
    (D(2019, 4, 29), "Showa Day"), (D(2019, 4, 30), H), (D(2019, 5, 1), ACT_2019), (D(2019, 5, 2), H),
    (D(2019, 5, 3), "Constitution Day"), (D(2019, 5, 4), "Greenery Day"), (D(2019, 5, 5), "Children's Day"),
    (D(2019, 5, 6), H),
    (D(2019, 10, 22), ACT_2019),
    (D(2026, 9, 21), "Respect for the Aged Day"), (D(2026, 9, 22), H), (D(2026, 9, 23), "Autumnal Equinox Day"),
]
EXPECTED = {
    D(2008, 5, 6): "substitute_holiday", D(2019, 4, 30): "citizens_holiday", D(2019, 5, 1): "special_by_act",
    D(2019, 5, 2): "citizens_holiday", D(2019, 5, 6): "substitute_holiday", D(2019, 10, 22): "special_by_act",
    D(2026, 9, 22): "citizens_holiday",
}


def _csv(days, header=nh.HEADER):
    body = "\r\n".join([header] + [f"{d.year}/{d.month}/{d.day},{n}" for d, n in days]) + "\r\n"
    return body.encode(nh.ENCODING)


def test_the_constants_are_the_files_own_text():
    assert nh.HEADER.count(",") == 1 and len(nh.HEADER) == 21
    assert H == "\u4f11\u65e5" and ACT_2019 in nh.SPECIAL_BY_ACT and len(nh.SPECIAL_BY_ACT) == 4
    assert H not in nh.SPECIAL_BY_ACT


def test_the_file_parses_as_published():
    rows = nh.parse(_csv(DAYS))
    assert rows[0] == (D(2008, 5, 3), "Constitution Day") and len(rows) == len(DAYS)
    assert rows[3] == (D(2008, 5, 6), H)


def test_a_file_not_in_the_published_layout_is_refused():
    with pytest.raises(nh.Refused, match="header"):
        nh.parse(_csv(DAYS, header="date,name"))
    with pytest.raises(nh.Refused, match="not cp932"):
        nh.parse(_csv(DAYS) + b"2027/1/1,\x81\x7f\r\n")
    with pytest.raises(nh.Refused, match="not a date and a name"):
        nh.parse(_csv(DAYS) + b"2027/1/1,New Year's Day,extra\r\n")
    with pytest.raises(nh.Refused, match="not a date and a name"):
        nh.parse(_csv(DAYS) + b"2027-01-01,New Year's Day\r\n")
    with pytest.raises(nh.Refused, match="does not follow"):
        nh.parse(_csv(DAYS + [(D(2026, 9, 1), "Made-up Day")]))         # out of order
    with pytest.raises(nh.Refused, match="does not follow"):
        nh.parse(_csv(DAYS + [DAYS[-1]]))                                  # repeated


def test_each_day_takes_the_kind_the_act_gives_it():
    kinds = {d: k for d, _, k in nh.classify(nh.parse(_csv(DAYS)))}
    for d, k in EXPECTED.items():
        assert kinds[d] == k, d
    assert {d for d, k in kinds.items() if k == "national_holiday"} == set(dict(DAYS)) - set(EXPECTED)


def test_a_holiday_label_that_no_rule_explains_is_refused():
    with pytest.raises(nh.Refused, match="neither"):
        nh.classify([(D(2019, 6, 3), H)])                                  # a Monday after no Sunday holiday
    with pytest.raises(nh.Refused, match="neither"):
        nh.classify([(D(2019, 5, 3), "Constitution Day"), (D(2019, 5, 4), H)])   # after one holiday only; 5/5 absent
    with pytest.raises(nh.Refused, match="neither"):                      # two labelled days and no named one
        nh.classify([(D(2008, 5, 5), H), (D(2008, 5, 6), H)])
    with pytest.raises(nh.Refused, match="neither"):                      # after a Saturday holiday: no substitute
        nh.classify([(D(2019, 5, 4), "Greenery Day"), (D(2019, 5, 5), H)])
    with pytest.raises(nh.Refused, match="neither"):                      # a labelled neighbour is not a named one
        nh.classify([(D(2019, 5, 2), "Day A"), (D(2019, 5, 3), H), (D(2019, 5, 4), H), (D(2019, 5, 5), "Day B")])


def test_the_items_dlt_loads_are_the_classified_rows_with_the_source_and_the_batch():
    rows = nh.classify(nh.parse(_csv(DAYS)))
    got = nh.items(rows, "a" * 64, "41")
    assert len(got) == len(rows) and got[3] == {"holiday_date": D(2008, 5, 6), "name_ja": H, "kind": "substitute_holiday",
                                               "source_id": nh.SOURCE_ID, "source_sha256": "a" * 64, "load_batch_id": 41}
    assert all(set(i) | {"_dlt_load_id", "_dlt_id"} == set(nh.COLUMNS) for i in got)          # dlt adds its two row columns
    assert nh.items([(D(2008, 5, 5), "Children's Day", "national_holiday")], "a" * 64, 1)[0]["name_ja"] == "Children's Day"


def test_the_items_refuse_bad_input():
    rows = nh.classify(nh.parse(_csv(DAYS)))
    with pytest.raises(nh.Refused):
        nh.items(rows, "not-a-sha", 1)
    with pytest.raises(nh.Refused, match="kinds"):
        nh.items(rows + [(D(2027, 1, 1), "New Year's Day", "made_up")], "a" * 64, 1)
    with pytest.raises(nh.Refused):
        nh.items([], "a" * 64, 1)


def test_the_column_hints_are_the_tables_types_and_name_the_kinds():
    sql = (ROOT / "db" / "migrate_042_national_holiday.sql").read_text(encoding="utf-8")
    types = {"date": "date", "text": "text", "bigint": "bigint"}
    for name, hint in nh.COLUMNS.items():
        if not name.startswith("_dlt_"):
            assert re.search(rf"\n  {name}\s+{types[hint['data_type']]}\s+(NOT NULL|PRIMARY KEY)", sql), name
        assert hint["nullable"] is False
    assert all(k in nh.COLUMNS["kind"]["description"] for k in nh.KINDS)
    assert "loaded_at" not in nh.COLUMNS                                   # the table's default fills it


def test_the_load_replaces_through_a_staging_copy_in_the_scratch_schema():
    assert nh.destination_options() == {"replace_strategy": "insert-from-staging", "staging_dataset_name_layout": "staging"}
    assert nh.TABLE == "public_data.national_holiday" and (nh.DATASET, nh.TABLE_NAME) == ("public_data", "national_holiday")
    assert set(nh.RELATIONS) == {nh.TABLE, "public_data._dlt_loads", "public_data._dlt_version", "public_data._dlt_pipeline_state",
                                 "staging.national_holiday", "staging._dlt_version"}


def test_the_role_must_hold_truncate_on_the_table_and_its_staging_copy_and_select_and_insert_on_every_relation():
    held = {}
    for r, p in nh.PRIVILEGES:
        held.setdefault(r, set()).add(p)
    assert set(held) == set(nh.RELATIONS)
    for r in nh.RELATIONS:
        extra = {"TRUNCATE"} if r in (nh.TABLE, "staging.national_holiday") else set()
        assert held[r] == {"SELECT", "INSERT"} | extra, r


def _query(missing="", lacking=""):
    calls = []

    def query(sql, params=None):
        calls.append((sql, params))
        return {nh.MISSING_SQL: missing, nh.UNPRIVILEGED_SQL: lacking}[sql]

    return query, calls


def test_the_preflight_refuses_a_role_without_truncate_before_any_write():
    query, calls = _query(lacking="public_data.national_holiday TRUNCATE")
    with pytest.raises(SystemExit, match="does not hold: public_data.national_holiday TRUNCATE"):
        nh.preflight(query)
    assert [sql for sql, _ in calls] == [nh.MISSING_SQL, nh.UNPRIVILEGED_SQL]   # reads only
    relations, privileges = calls[1][1]
    assert list(zip(relations, privileges, strict=True)) == list(nh.PRIVILEGES)
    assert "has_table_privilege(t, p)" in nh.UNPRIVILEGED_SQL                   # the session's own role, the one dlt connects as


def test_the_preflight_refuses_a_missing_relation_and_passes_when_all_is_held():
    query, _ = _query(missing="staging._dlt_version")
    with pytest.raises(SystemExit, match="missing: staging._dlt_version"):
        nh.preflight(query)
    query, calls = _query()
    assert nh.preflight(query) is None and len(calls) == 2


def test_main_runs_the_preflight_before_its_first_write():
    text = (ROOT / "dt" / "ingest" / "national_holidays.py").read_text(encoding="utf-8")
    body = text[text.index("def main(") :]
    assert body.index("preflight(db.text)") < body.index("catalogue_sql(") < body.index("RAW_INGESTION_SQL")


def test_the_postgres_credentials_are_dt_dbs_dsn_as_fields(monkeypatch):
    from dt.db import client
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    for dsn in ("postgresql://pgdt_platform@db.example:5433/pgdt_db?sslmode=require",
                "host=db.example port=5433 dbname=pgdt_db user=pgdt_platform sslmode=require"):
        monkeypatch.setenv("DT_DSN", dsn)
        assert nh.postgres_credentials(client.dsn_fields()) == {
            "database": "pgdt_db", "username": "pgdt_platform", "host": "db.example", "port": 5433, "query": {"sslmode": "require"}}
    monkeypatch.setenv("DT_DSN", "")
    assert client.dsn_fields() is None
    with pytest.raises(SystemExit, match="needs the session's DSN"):
        nh.postgres_credentials(client.dsn_fields())
    with pytest.raises(SystemExit, match="names no host"):
        nh.postgres_credentials({"dbname": "pgdt_db", "user": "pgdt_platform"})


def test_the_load_script_and_its_hand_sql_are_gone():
    text = (ROOT / "dt" / "ingest" / "national_holidays.py").read_text(encoding="utf-8")
    assert not hasattr(nh, "load_script")
    assert "DELETE FROM" not in text and "INSERT INTO public_data" not in text and "$count$" not in text


def test_the_catalogue_row_states_the_licence_the_source_and_the_processing():
    assert "Public Data License 1.0" in nh.LICENSE and "CC BY 4.0" in nh.LICENSE
    assert nh.OFFICIAL_URL in nh.LICENSE and "derived" in nh.LICENSE
    assert nh.RAW[0] == "calendar"                                       # its own directory, beside no barred family


def test_a_load_without_the_write_opt_in_stops_before_reading_anything(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(nh, "parse", lambda raw: pytest.fail("the file was read"))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        nh.main(["--load"])
