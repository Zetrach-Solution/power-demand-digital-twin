"""dt/ingest/estat_pop_census_2020.py: the 2020 Population Census on the half mesh (e-Stat T001141, T001144 and T001194), read from the published
zips with the helpers of dt/ingest/estat_econ_census_2021.py and loaded through dlt on its duckdb destination in tmp_path: no server, no network.

The fixtures (tests/fixtures/estat_pop_census_2020/) are a few synthetic half meshes of first-level meshes 5339 and 5340 in the layout of the
published text files. Their Japanese labels are written as @TOKEN@ placeholders, filled here from escapes, so that no literal CJK character is
committed (the language rule); each test encodes the file in Shift-JIS and zips it as e-Stat serves it. What is held: the long form with the
census year; a suppressed value is null with the flag set and never imputed; the mark for no value is 0; the English labels and units the
census's own terms compose; the staged indicators and their national totals, and a staged label no indicator carries is reported; the files
go to the census's own folder; every table is replaced whole through a staging copy; the landed check and the catalogue rows are bound.
"""

import io
import json
import pathlib
import zipfile

import dlt
import duckdb
import pytest

from dt.ingest import estat_econ_census_2021 as ec
from dt.ingest import estat_pop_census_2020 as pc

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "estat_pop_census_2020"
TOKENS = {
    "@HH@": "\u4e16\u5e2f",  # households
    "@TOTAL@": "\u7dcf\u6570",  # total
    "@GENHH@": "\u4e00\u822c\u4e16\u5e2f\u6570",  # number of general households
    "@FW1@": "\uff11",  # a full-width 1
    "@PERSON@": "\u4eba",  # persons
    "@OVER@": "\u4ee5\u4e0a",  # or more
    "@ELDERLY1@": "\u9ad8\u9f62\u5358\u8eab\u4e16\u5e2f\u6570",  # elderly one-person households
    "@POP15@": "15\u6b73\u4ee5\u4e0a\u4eba\u53e3",  # population aged 15 or over
    "@MALE@": "\u7537",  # male
    "@FEMALE@": "\u5973",  # female
    "@LABOUR@": "\u52b4\u50cd\u529b\u4eba\u53e3",  # labour force
    "@EMPLOYED@": "\u5c31\u696d\u8005",  # employed persons
    "@COUNT@": "\u6570",  # number of
    "@ATHOME@": "\u81ea\u5b85\u3067\u5f93\u696d",  # working at home: a term label_en does not cover
    "@MAINHH@": "\u4e3b\u4e16\u5e2f",  # main households
    "@OWNED@": "\u6301\u3061\u5bb6",  # owned house
    "@PRIVRENT@": "\u6c11\u55b6\u306e\u501f\u5bb6",  # privately rented house
    "@INDWELL@": "\u4f4f\u5b85\u306b\u4f4f\u3080\u4e00\u822c\u4e16\u5e2f",  # general households in dwellings
    "@DETACHED@": "\u4e00\u6238\u5efa",  # detached house
    "@ROWHOUSE@": "\u9577\u5c4b\u5efa",  # row house
    "@APART@": "\u5171\u540c\u4f4f\u5b85",  # apartment building
    "@DOT@": "\u30fb",  # the middle dot
    "@STOREY@": "\u968e\u5efa",  # storeys
}


def _text(name, edit=None):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    for token, ja in TOKENS.items():
        text = text.replace(token, ja)
    return edit(text) if edit else text


def _zip(text, member="tblT001141H5339.txt", encoding="cp932"):
    """A zip as e-Stat serves one: a single text member in Shift-JIS, with CRLF line ends."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(member, text.replace("\n", "\r\n").encode(encoding))
    return buf.getvalue()


def _files():
    return {
        s: [(c, _zip(_text(f"tbl{s}H{c}.txt"), member=f"tbl{s}H{c}.txt")) for c in codes]
        for s, codes in (
            (pc.HOUSEHOLDS, ("5339", "5340")),
            (pc.LABOUR, ("5339",)),
            (pc.HOUSING, ("5339", "5340")),
        )
    }


def _profiles():
    return {s: ec.profile(s, f, pc.SURVEY_YEAR) for s, f in _files().items()}


def _data(batch=7):
    files = _files()
    return {
        t: [
            r
            for page in ec.items(t, ec.scan(s, files[s], pc.SURVEY_YEAR), batch, pc.POP)
            for r in page
        ]
        for t, s in pc.STATS_OF.items()
    } | {pc.LOOKUP: ec.lookup_rows(_profiles(), pc.label_en)}


@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(
        credentials=str(tmp_path / "warehouse.duckdb"), **ec.destination_options()
    )
    return ec.run(
        data,
        destination,
        tmp_path / f"work_{run}",
        pc.PIPELINE,
        ec.columns_of(pc.DATA_TABLES, pc.LOOKUP),
    )


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
def test_a_file_is_one_row_per_mesh_and_indicator_in_the_census_year():
    indicators, labels, rows = ec.parse(
        pc.HOUSEHOLDS, "5339", _files()[pc.HOUSEHOLDS][0][1], pc.SURVEY_YEAR
    )
    assert indicators == tuple(f"T00114100{n}" for n in range(1, 7)) and len(labels) == 6
    assert len(rows) == 3 * 6 and {r["survey_year"] for r in rows} == {2020}
    _, _, labour = ec.parse(pc.LABOUR, "5339", _files()[pc.LABOUR][0][1], pc.SURVEY_YEAR)
    assert len(labour) == 2 * 6  # a file with no bookkeeping columns reads the same


def test_a_suppressed_value_is_null_and_flagged_and_the_none_mark_is_zero():
    _, _, rows = ec.parse(pc.HOUSEHOLDS, "5339", _files()[pc.HOUSEHOLDS][0][1], pc.SURVEY_YEAR)
    cell = {(r["mesh_code"], r["indicator_code"]): (r["value"], r["suppressed"]) for r in rows}
    assert cell["533900012", "T001141001"] == (None, True)  # '*': kept secret, never imputed
    assert cell["533900013", "T001141004"] == (0, False)  # '-': no such value
    assert cell["533900011", "T001141003"] == (40, False)


def test_the_english_labels_and_units_are_composed_from_the_census_terms():
    lookup = {
        r["indicator_code"]: (r["label_en"], r["unit"])
        for r in ec.lookup_rows(_profiles(), pc.label_en)
    }
    households = [
        ("households, total", "households"),
        ("general households", "households"),
        ("single-person households", "households"),
        ("2-person households", "households"),
        ("households of 7 persons or more", "households"),
        ("elderly one-person households", "households"),
    ]
    labour = [
        ("population aged 15 or over, total", "persons"),
        ("population aged 15 or over, male", "persons"),
        ("population aged 15 or over, female", "persons"),
        ("labour force, total", "persons"),
        ("employed persons, total", "persons"),
        (None, None),
    ]  # a label the terms do not cover: no English rather than a wrong one
    housing = [
        ("main households", "households"),
        ("households in owned houses", "households"),
        ("households in privately rented houses", "households"),
        ("households in detached houses", "households"),
        ("households in row houses", "households"),
        ("households in apartment buildings", "households"),
        ("households in apartment buildings of 1 or 2 storeys", "households"),
        ("households in apartment buildings of 11 storeys or more", "households"),
    ]
    for stats_id, want in ((pc.HOUSEHOLDS, households), (pc.LABOUR, labour), (pc.HOUSING, housing)):
        assert [lookup[f"{stats_id}{n:03d}"] for n in range(1, len(want) + 1)] == want, stats_id
    assert pc.label_en("\u4e00\u822c\u4e16\u5e2f\u6570\u3000\uff11\u4eba\u4e16\u5e2f\u6570") == (
        "single-person households",
        "households",
    )
    assert pc.label_en("\u5171\u540c\u4f4f\u5b85\u30003\uff5e5\u968e\u5efa") == (
        "households in apartment buildings of 3 to 5 storeys",
        "households",
    )
    assert pc.label_en("1\u4eba\u4e16\u5e2f\u6570\u3000\u7537") == (
        "single-person households, male",
        "households",
    )
    assert pc.label_en("\u5f93\u696d\u5730\u30fb\u901a\u5b66\u5730\u3000\u4ed6\u770c") == (
        None,
        None,
    )
    assert pc.label_en(
        "5\u5e74\u524d\u306e\u5e38\u4f4f\u5730\u304c\u4ed6\u770c\u306e\u4eba\u53e3"
    ) == (None, "persons")


def test_the_staged_indicators_the_national_totals_and_a_staged_label_not_found():
    profiles = _profiles()
    assert ec.staged_indicators(ec.lookup_rows(profiles, pc.label_en), pc.STAGED) == {
        "total_households": "T001141001",
        "single_person_households": "T001141003",
        "detached_house_households": "T001194004",
        "apartment_households": "T001194006",
    }
    lines = ec.summary(profiles, {pc.HOUSEHOLDS: [], pc.LABOUR: ["5340"], pc.HOUSING: []}, pc.POP)
    assert lines == [
        "T001141: 5 meshes, 6 indicators, 30 rows, 6 suppressed; none published for 0: -",
        "T001144: 2 meshes, 6 indicators, 12 rows, 2 suppressed; none published for 1: 5340",
        "T001194: 4 meshes, 8 indicators, 32 rows, 8 suppressed; none published for 0: -",
        "T001141 total_households (T001141001): 488",
        "T001141 single_person_households (T001141003): 163",
        "T001194 detached_house_households (T001194004): 270",
        "T001194 apartment_households (T001194006): 181",
        "no English label: T001144006",
    ]
    profiles[pc.HOUSING]["labels"] = tuple(
        l.replace("\u4e00\u6238\u5efa", "x") for l in profiles[pc.HOUSING]["labels"]
    )
    assert "staged, no indicator: detached_house_households" in ec.summary(
        profiles, {s: [] for s in pc.STATS}, pc.POP
    )


def test_the_tables_written_out_are_the_ones_stats_names():
    assert pc.DATA_TABLES == tuple(s["table"] for s in pc.STATS.values()) == pc.POP.data_tables
    assert (
        pc.STATS_OF == {s["table"]: stats_id for stats_id, s in pc.STATS.items()} == pc.POP.stats_of
    )
    assert (
        pc.POP.tables == pc.TABLES and pc.POP.name == pc.PIPELINE == pc.__name__.rsplit(".", 1)[1]
    )
    assert all(len(t) <= 63 for t in pc.TABLES)  # PostgreSQL's identifier length


def test_the_attribution_is_the_sources_own_verbatim():
    assert (
        pc.ATTRIBUTION
        == "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u7d71\u8a08\u5c40\u300c\u4ee4\u548c2\u5e74\u56fd\u52e2\u8abf\u67fb\u300d\u5730\u57df\u30e1\u30c3\u30b7\u30e5\u7d71\u8a08\uff08e-Stat \u7d71\u8a08\u5730\u7406\u60c5\u5831\u30b7\u30b9\u30c6\u30e0\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )


# ---- the files on disk -------------------------------------------------------------------------------------------------------------------
class _Client:
    """The polite client's interface, with e-Stat's two answers: a zip, or no file (an empty body is refused by the real client)."""

    def __init__(self, published):
        self.published, self.asked = published, []

    def get(self, url):
        self.asked.append(url)
        for (stats_id, code), raw in self.published.items():
            if f"statsId={stats_id}&code={code}&" in url:
                return raw, {}
        raise RuntimeError(f"{url}: empty body")


def test_fetch_keeps_the_files_in_the_census_folder_and_read_needs_them_pinned(tmp_path):
    published = {(s, c): raw for s, files in _files().items() for c, raw in files if c == "5339"}
    record = ec.fetch(tmp_path, _Client(published), codes=("5339", "5340"), sl=pc.POP)
    base = tmp_path / "data" / "estat" / "pop_census_2020"
    assert (base / pc.HOUSING / "tblT001194_5339.zip").read_bytes() == published[pc.HOUSING, "5339"]
    assert record["none_published"] == {s: ["5340"] for s in pc.STATS}
    assert (
        json.loads((base / "retrieval.json").read_text(encoding="utf-8"))["none_published"]
        == record["none_published"]
    )
    assert not (tmp_path / "data" / "estat" / "econ_census_2021").exists()
    verified = []
    pinned = ec.read(tmp_path, verify=verified.append, sl=pc.POP, codes=("5339", "5340"))
    assert sorted(pinned) == sorted(pc.STATS) and len(verified) == 6
    with pytest.raises(
        SystemExit, match=r"\[estat_pop_census_2020\] T001141: not fetched for 5341"
    ):
        ec.read(tmp_path, verify=verified.append, sl=pc.POP, codes=("5339", "5341"))


# ---- the load --------------------------------------------------------------------------------------------------------------------------
def test_a_load_writes_every_table_in_the_declared_columns(tmp_path):
    data = _data()
    load_id = _load(tmp_path, data)
    columns = ec.columns_of(pc.DATA_TABLES, pc.LOOKUP)
    for t in pc.TABLES:
        assert _query(tmp_path, f"SELECT count(*), min(_dlt_load_id) FROM public_data.{t}") == [
            (len(data[t]), load_id)
        ], t
        cols = [
            c
            for (c,) in _query(
                tmp_path,
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' "
                f"AND table_name = '{t}' ORDER BY ordinal_position",
            )
        ]
        assert cols == list(columns[t]), t
    assert _query(tmp_path, "SELECT schema_name FROM public_data._dlt_loads") == [(pc.PIPELINE,)]
    assert _query(
        tmp_path,
        f"SELECT DISTINCT source_id, survey_year FROM public_data.{pc.DATA_TABLES[2]}",
    ) == [("estat_t001194_2020", 2020)]
    # the national figure, as a reader takes it: the published values; a suppressed cell is counted as unknown, never as a number
    assert _query(
        tmp_path,
        f"SELECT sum(value), count(*) FILTER (WHERE suppressed) FROM public_data.{pc.DATA_TABLES[0]} "
        "WHERE indicator_code = 'T001141001'",
    ) == [(488, 1)]


def test_every_table_is_replaced_through_a_staging_copy_and_the_landed_check_runs_on_duckdb(
    tmp_path,
):
    from dt.db import bind

    _load(tmp_path, _data(batch=7), run=1)
    data = _data(batch=8)
    second = _load(tmp_path, data, run=2)
    assert _query(
        tmp_path, f"SELECT DISTINCT load_batch_id FROM public_data.{pc.DATA_TABLES[1]}"
    ) == [(8,)]
    assert _query(tmp_path, f"SELECT count(*) FROM public_data.{pc.LOOKUP}") == [
        (20,)
    ]  # replaced, not appended
    tables = {
        f"{s}.{t}"
        for s, t in _query(
            tmp_path, "SELECT table_schema, table_name FROM information_schema.tables"
        )
        if s in ("public_data", "staging")
    }
    assert (
        tables <= set(ec.relations_of(pc.TABLES)) and {f"staging.{t}" for t in pc.TABLES} <= tables
    )
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        (got,) = c.execute(bind(pc.LANDED_SQL, {"load": second})).fetchone()
    assert got == ec.expected_landed({t: len(data[t]) for t in pc.TABLES}, pc.POP)


def test_the_load_needs_an_explicit_write_and_the_privileges_checked_are_what_dlt_runs(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match=r"\[estat_pop_census_2020\] --load writes the database"):
        pc.main(["--load"])
    privileges = ec.privileges_of(pc.TABLES)
    assert {r for r, p in privileges if p == "TRUNCATE"} == {
        f"{s}.{t}" for s in ("public_data", "staging") for t in pc.TABLES
    }
    assert {r for r, p in privileges if p == "INSERT"} == set(ec.relations_of(pc.TABLES))


def test_the_catalogue_and_ingestion_rows_carry_the_census_words():
    from dt.db import bind

    for stats_id, item in pc.STATS.items():
        sql = bind(
            ec.CATALOGUE_SQL, ec.catalogue_params(stats_id, 2, 123, ["5340"], "2026-12-16", pc.POP)
        )
        assert item["source_id"] in sql and ec.TERMS_URL in sql and pc.ATTRIBUTION in sql
        assert (
            "'MIC Statistics Bureau (e-Stat)', 'public', 'population'" in sql
            and "survey date 2020-10-01" in sql
        )
        assert (
            f"data/estat/pop_census_2020/{stats_id}/" in sql
            and "'estat_pop_census_2020', 'edition 2020;" in sql
        )
    (table, stats_id) = next(iter(pc.STATS_OF.items()))
    assert ec.raw_ingestion_params(table, 3, "abc1234", pc.POP) == [
        pc.STATS[stats_id]["source_id"],
        table,
        "dt/ingest/estat_pop_census_2020.py",
        "abc1234",
        "estat_pop_census_2020",
        "3 files",
    ]
