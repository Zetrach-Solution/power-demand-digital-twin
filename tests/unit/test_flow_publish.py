"""dt/ingest/flow_publish.py: a released year with no Validator declaration stages, audits and publishes, and stays out of the estimation
input (#1511). (The publish's digest check and its hold are tested beside the reload, in test_flow_reload.py.)

The Lead's ruling of 2026-12-22: availability (a year is in public_data.flow_measured after its audit passed) is separate from usage (the years
validation.flow_truth_year declares). The fixture is a CHUBU-shaped FY2025, two devices with a full year of hours, beside a declared FY2024
whose answer key has one member, and no flow_truth_year row for FY2025:

  stage    flow_reload.run_reload(stage=True) writes the audit table alone;
  audit    the two dbt tests of dbt/tests/audit/, run as written in DuckDB on the staged rows, return nothing;
  publish  flow_publish.publish takes the staged batch to flow_measured through run_reload, and its script reads no validation table;
  C33      dbt/tests/label_contracts/c33_*.sql, run as written on the published state, returns nothing: the year is loaded and undeclared;
  C01      dbt/tests/label_contracts/c01_*.sql returns nothing, and the estimation input, migrate_041's predicate taken from the migration's own
           text, holds no row of FY2025.
No network and no PostgreSQL: the SQL is the repository's, with dbt's source() and ref() put back to the relation names and the project's
fiscal_year_hours macro rendered.
"""

import pathlib
import re
import sys

import duckdb
import jinja2
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "governance"))
import flow_year as fy  # noqa: E402

from dt.ingest import flow_declaration as fd  # noqa: E402
from dt.ingest import flow_publish as fp  # noqa: E402
from dt.ingest import flow_reload as fr  # noqa: E402

DBT_TESTS = REPO / "dbt" / "tests"
MIG041 = (REPO / "db" / "migrate_041_flow_truth_year.sql").read_text(encoding="utf-8")
CALENDAR = (REPO / "dbt" / "macros" / "fiscal_calendar.sql").read_text(encoding="utf-8")
SHA = "c" * 64
UTIL, YEAR, LAST = "CHUBU", 2025, 2024
DEVICES = ("line#1", "line#2")
MEMBER = "line#2"                                    # FY2024's one answer-key device


def _sql(path):
    """A dbt test's SQL with source() and ref() put back to the relation names the fixture creates."""
    text = path.read_text(encoding="utf-8")
    names = {("source", "public_data_audit", "flow_measured_audit"): "public_data.flow_measured_audit",
             ("source", "public_data", "flow_estimation_input"): "public_data.flow_estimation_input",
             ("ref", "input_coverage"): "public_data.input_coverage"}

    def put(m):
        key = (m.group(1), *re.findall(r"'([^']+)'", m.group(2)))
        return names[key]

    def year_hours(m):                               # the project's macro, rendered as dbt renders it
        return jinja2.Environment().from_string(CALENDAR + m.group(0)).render().strip()
    text = re.sub(r"\{\{\s*fiscal_year_hours\([^)]*\)\s*\}\}", year_hours, text)
    return re.sub(r"\{\{\s*(source|ref)\(([^)]*)\)\s*\}\}", put, text)


def _one(folder, prefix):
    (path,) = sorted((DBT_TESTS / folder).glob(f"{prefix}*.sql"))
    return _sql(path)


def _input_predicate():
    """migrate_041's WHERE clause of public_data.flow_estimation_input, verbatim: no member, no held device, a declared year that is not held."""
    view = MIG041[MIG041.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input"):]
    view = view[:view.index(";")]
    where = view[view.index("  WHERE NOT EXISTS (SELECT 1 FROM validation.flow_truth_membership"):]
    assert "EXISTS (SELECT 1 FROM validation.flow_truth_year y" in where and "y.kind <> 'held'" in where
    return where


COLUMNS = "utility text, fiscal_year integer, equipment_type text, equipment_id text, ts timestamp, flow_mw double, scope text, " \
          "source_file text, source_sha256 text, load_batch_id bigint, is_lt_truth boolean"
TABLES = {                                           # the fixture's tables, in an in-memory DuckDB that no other process sees
    "public_data.flow_measured": COLUMNS,
    "public_data.flow_measured_audit": f"{COLUMNS}, declared_fiscal_year integer",
    "public_data.flow_input_hold": "utility text, fiscal_year integer, equipment_id text",
    "public_data.input_coverage": "utility text, fiscal_year integer",
    "validation.flow_truth_rule": "utility text, rule text, rule_version integer, kind text",
    "validation.flow_truth_year": "utility text, fiscal_year integer, rule text, kind text",
    "validation.flow_truth_membership": "utility text, fiscal_year integer, equipment_id text, rule text, rule_version integer",
}


def _hours(year, device, batch, flag, src):
    return (f"SELECT '{UTIL}', {year}, 'line', '{device}', TIMESTAMP '{year}-04-01 00:00:00' + INTERVAL (h) HOUR, 1.0, 's', '{src}', "
            f"'{SHA}', {batch}, {str(flag).lower()} FROM range(8760) t(h)")


@pytest.fixture
def warehouse():
    """FY2024 published and declared (one member), FY2025 staged; no flow_truth_year row for FY2025."""
    con = duckdb.connect()
    for schema in ("public_data", "validation", "canonical"):
        con.execute(f"CREATE SCHEMA {schema}")
    for name, columns in TABLES.items():          # composed from TABLES, as test_db_test_isolation asks of a name in a shared schema
        con.execute(f"CREATE TABLE {name} ({columns})")
    for d in DEVICES:
        con.execute(f"INSERT INTO public_data.flow_measured {_hours(LAST, d, 1, d == MEMBER, 'fy2024.xlsx')}")
        con.execute(f"INSERT INTO public_data.flow_measured_audit SELECT *, {YEAR} FROM ({_hours(YEAR, d, 2, False, 'rule_01.xlsx')})")
    con.execute(f"INSERT INTO public_data.input_coverage VALUES ('{UTIL}', {LAST})")
    con.execute(f"INSERT INTO validation.flow_truth_rule VALUES ('{UTIL}', 'chubu_explicit', 1, 'explicit_list')")
    con.execute(f"INSERT INTO validation.flow_truth_year VALUES ('{UTIL}', {LAST}, 'chubu_explicit', 'explicit_list')")
    con.execute(f"INSERT INTO validation.flow_truth_membership VALUES ('{UTIL}', {LAST}, '{MEMBER}', 'chubu_explicit', 1)")
    con.execute("CREATE VIEW public_data.flow_estimation_input AS SELECT f.* FROM public_data.flow_measured f\n" + _input_predicate())
    con.execute("CREATE VIEW canonical.v_flow_measured_device AS SELECT utility, fiscal_year, equipment_id, scope, bool_or(is_lt_truth) "
                "AS is_lt_truth FROM public_data.flow_measured GROUP BY 1, 2, 3, 4")
    yield con
    con.close()


def _publish_in_the_fixture(con):
    """What the publish's reload does to the tables the contracts read: the staged year into flow_measured, the audit table emptied."""
    con.execute("INSERT INTO public_data.flow_measured SELECT * EXCLUDE (declared_fiscal_year) FROM public_data.flow_measured_audit "
                f"WHERE utility = '{UTIL}' AND declared_fiscal_year = {YEAR}")
    con.execute(f"DELETE FROM public_data.flow_measured_audit WHERE utility = '{UTIL}' AND declared_fiscal_year = {YEAR}")


def test_the_audit_passes_and_c01_and_c33_stay_green_when_the_undeclared_year_is_published(warehouse):
    con = warehouse
    assert con.execute(f"SELECT count(*) FROM validation.flow_truth_year WHERE fiscal_year = {YEAR}").fetchone() == (0,)
    for name in ("staged_devices_are_mostly_the_published_ones", "staged_devices_cover_nine_tenths_of_their_year"):
        assert con.execute(_one("audit", name)).fetchall() == [], name
    _publish_in_the_fixture(con)
    assert con.execute(f"SELECT count(*) FROM public_data.flow_measured WHERE fiscal_year = {YEAR}").fetchone() == (2 * 8760,)
    assert con.execute(_one("label_contracts", "c33_")).fetchall() == []
    assert con.execute(_one("label_contracts", "c01_")).fetchall() == []
    input_years = con.execute("SELECT DISTINCT utility, fiscal_year FROM public_data.flow_estimation_input").fetchall()
    assert input_years == [(UTIL, LAST)]                                       # FY2025 is published and not in the input
    # the runner's judgement agrees: loaded and undeclared is no fault of C33's, and C1 has nothing to say while the year stays out
    loaded = set(con.execute("SELECT DISTINCT utility, fiscal_year FROM public_data.flow_measured").fetchall())
    problems = fy.judge(loaded=loaded, declared={(UTIL, LAST): ("chubu_explicit", "explicit_list")},
                        member_count={(UTIL, LAST): 1}, input_years=set(input_years),
                        rule_kind={(UTIL, "chubu_explicit"): "explicit_list"})
    assert fy.bad(problems, fy.C33_NAMES) == [] and fy.bad(problems, fy.C1_NAMES) == []


def test_c01_still_fails_when_an_undeclared_year_reaches_the_estimation_input(warehouse):
    """The control: the same published year, with the input's year predicate dropped, is what C1 exists to catch."""
    con = warehouse
    _publish_in_the_fixture(con)
    con.execute("CREATE OR REPLACE VIEW public_data.flow_estimation_input AS SELECT f.* FROM public_data.flow_measured f WHERE NOT EXISTS "
                "(SELECT 1 FROM validation.flow_truth_membership m WHERE m.utility = f.utility AND m.fiscal_year = f.fiscal_year "
                "AND m.equipment_id = f.equipment_id)")
    got = con.execute(_one("label_contracts", "c01_")).fetchall()
    assert got == [("a year of the estimation input is not declared (input_undeclared)", UTIL, YEAR, None)]


class _Db:
    """dt.db as the stage and the publish see it: the staged batch, the staged rows read back, and every script sent."""

    def __init__(self, batches=(), staged=()):
        self.batches, self.staged, self.scripts = list(batches), list(staged), []

    def rows(self, sql):
        if "pg_inherits" in sql:                                            # the catalogue's leaf years (flow_reload.catalogue_years)
            return [[str(y)] for y in (YEAR - 1, YEAR, YEAR + 1)]
        return [list(b) for b in self.batches] if "flow_measured_audit" in sql else []

    def psql(self, args, input=None, capture_output=True):
        text = input.decode("utf-8")
        self.scripts.append(text)
        out = "".join(",".join(map(str, r)) + "\n" for r in self.staged) if text.startswith("COPY (SELECT") else ""

        class P:
            returncode, stdout, stderr = 0, out.encode("utf-8"), b""
        return P()


def _row(device, hour):
    return (UTIL, str(YEAR), "line", device, f"{YEAR}-05-01 {hour:02d}:00:00", "1.5", "n", "m", "", "", "", "s", "rule_01.xlsx", "t",
            SHA, "7")


def test_the_real_declaration_holds_chubu_fy2025_by_nothing_and_its_stage_and_publish_read_no_validation_table():
    declared = fd.load()
    assert fd.hold_text(declared, UTIL, YEAR) is None and fd.hold_text(declared, UTIL, YEAR, stage=True) is None
    rows = [_row(d, h) for d in DEVICES for h in (1, 2)]
    stage = _Db()
    assert fr.run_reload(stage, UTIL, rows, YEAR, stage=True) == ([YEAR], 0)
    (staged,) = stage.scripts
    assert "COPY public_data.flow_measured_audit (" in staged and "validation." not in staged
    d = _Db([(UTIL, str(YEAR), "7", f"tso_flow_{UTIL.lower()}_fy{YEAR}", fr.staged_digest(rows))], rows)
    assert fp.publish(d, declared) == 0                                         # published, so the asset event starts pgdt_dbt
    read, reload = d.scripts
    assert read.startswith("COPY (SELECT") and f"declared_fiscal_year = {YEAR}" in read
    assert "COPY public_data.flow_measured (" in reload and "status = 'success'" in reload
    assert "validation." not in reload and "flow_truth_year" not in reload and "$declared$" not in reload
