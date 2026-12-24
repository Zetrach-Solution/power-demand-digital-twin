"""Text tests of the read-only SQL inputs of the publication loaders. They run no SQL: they pin the lines whose meaning a rewrite could change without any other test noticing
(the Reviewer, on Zetrach-Solution/power-grid-dt-history#847: the fallback predicate's mutants survived, and Zetrach-Solution/power-grid-dt-history#845 holds a second copy of it). The SQL itself is run on a real Postgres by the rehearsal scripts."""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"


def flat(name):
    """The file without its comment lines, with every run of white space made one space."""
    text = (PUB / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--")))


# the fallback predicate of the Validator's ruling of 2026-10-23: layer z2, a PV estimate of zero in every hour, and no allocation row for the register station
FALLBACK = ("(e.src = 'z2' AND e.pv_zero AND NOT EXISTS (SELECT 1 FROM canonical.mesh_substation_allocation a WHERE a.utility = sm.utility AND a.station_id = sm.station_id)) AS series_fallback")
PV_ZERO = "bool_and(coalesce(e.pv_mw, 0) = 0) AS pv_zero"


def test_the_roster_input_holds_the_fallback_predicate_exactly():
    sql = flat("station_roster_input.sql")
    assert FALLBACK in sql
    assert PV_ZERO in sql                                                       # null PV counts as zero, and every hour must be zero
    assert "WITH runs AS ( SELECT run_id FROM canonical.v_champion_run )" in sql                                                # each area's champion run (#2101)
    assert "ORDER BY sm.utility, sm.station_id, e.station_id COLLATE \"C\"" in sql                                                # the smallest estimate key in byte order decides
    assert "bool_or(e.demand_gross_mw < 0) AS neg_gross" in sql
    assert sql.count("NOT EXISTS") == 1 and "e.src = 'z2'" in sql


def test_the_radius_count_in_build_values_counts_distinct_meshes():
    """build_values.sql records the long-feeder count the legend reads. The headroom loader flags with the radius station_roster_input.sql reads (#1372): one definition in both."""
    pieces = ("count(DISTINCT a.mesh_code) AS n", "FROM canonical.mesh_substation_allocation a", "JOIN public_data.census_mesh_1km c ON c.mesh_1km = a.mesh_code AND c.population > 0",
              "WHERE length(a.mesh_code) = 8", "threshold AS (SELECT 4::numeric AS km)", "sqrt(coalesce(i.n, 0) / pi())",
              "JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id",
              "JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'")
    for name in ("build_values.sql", "station_roster_input.sql"):
        sql = flat(name)
        for piece in pieces if name == "build_values.sql" else [x for x in pieces if not x.startswith("threshold AS")]:
            assert piece in sql, (name, piece)
        block = sql[sql.index("inhabited AS ("):sql.index("GROUP BY 1, 2")]
        assert "count(*)" not in block, name                                                     # a row count would count an allocation twice


EXTRACTS = ("area_price_input.sql", "build_values.sql", "service_area_input.sql", "station_primary_kv_input.sql", "station_roster_input.sql")


def test_each_extract_runs_as_the_read_layers_login_never_the_superuser():
    """#479 slice 3: the extracts (five since #2082) run as pgdt_ops_ro (db/migrate_202612181620) through docker exec, read-only, and none names the superuser."""
    assert sorted(p.name for p in [PUB / "build_values.sql", *PUB.glob("*_input.sql")]) == sorted(EXTRACTS)
    for name in EXTRACTS:
        text = (PUB / name).read_text(encoding="utf-8")
        assert "-U postgres" not in text, name
        header = text[: text.index("BEGIN READ ONLY;")]
        # the database by its physical name, or by its host setting where the retired-names hook reads the file (area_price_input.sql, #2082)
        assert re.search(rf'^--\s+.*docker exec -i pgdt-db psql -U pgdt_ops_ro -d (?:lab_database|"\$PGDT_DB_NAME") -X .*< {re.escape(name)}\b', header, re.M), name
        assert "pgdt_ops_ro (db/migrate_202612181620)" in header, name
        assert flat(name).lstrip().startswith("BEGIN READ ONLY;") and flat(name).rstrip().endswith("ROLLBACK;"), name


def test_the_area_price_export_writes_the_area_rows_of_every_held_year_with_the_stored_price():
    """#2082: never the system row, every year (the stage keeps the build's), and the price as stored, never cast."""
    sql = flat("area_price_input.sql")
    assert "json_build_object('area', s.area, 'date', s.delivery_date, 'slot', s.slot, 'price', s.price_yen_per_kwh)::text" in sql
    assert "FROM public_data.jepx_spot s WHERE s.area <> 'system' ORDER BY" in sql
    assert "price_yen_per_kwh::" not in sql and "fiscal" not in sql.lower() and "delivery_date >" not in sql


# The run prefixes a run-name rule spells; the champion pointer replaces every such rule (#1101, #2101). A migration is frozen and keeps its own.
LITERAL_RUN = re.compile(r"stage2_pvaware_fy2024_|v5r_reconciled_fy2024_")


def _literal_run_rules(text):
    """The lines of an extract's SQL, comments stripped, that name a run by a literal prefix."""
    return [line for line in (re.sub(r"--.*$", "", l) for l in text.splitlines()) if LITERAL_RUN.search(line)]


def test_no_extract_names_a_run_by_a_literal_prefix():
    files = sorted(p for p in PUB.glob("*.sql") if not p.name.startswith("migrate_"))
    assert {p.name for p in files} >= set(EXTRACTS)
    assert {p.name: _literal_run_rules(p.read_text(encoding="utf-8")) for p in files} == {p.name: [] for p in files}


def test_the_ratchet_finds_a_literal_prefix_in_a_fixture_extract():
    fixture = "-- a header may name stage2_pvaware_fy2024_tepco\nSELECT 1 FROM lab_data.estimated_demand_fy2024 e WHERE e.run_id = 'stage2_pvaware_fy2024_' || lower(e.utility);\n"
    assert len(_literal_run_rules(fixture)) == 1
    assert _literal_run_rules("SELECT run_id FROM lab_data.estimation_run WHERE run_id LIKE 'v5r_reconciled_fy2024_%';")
    assert not _literal_run_rules(fixture.splitlines()[0])


def test_both_run_readers_select_the_champion_and_name_it_in_their_header():
    """build_values.sql's capacity readings and station_roster_input.sql's layer, negative demand and fallback read each area's champion run (#2101)."""
    assert "FROM lab_data.estimated_demand_fy2024 e JOIN canonical.v_champion_run c ON c.utility = e.utility AND c.run_id = e.run_id WHERE e.demand_net_mw IS NOT NULL" in flat("build_values.sql")
    for name in ("build_values.sql", "station_roster_input.sql"):
        text = (PUB / name).read_text(encoding="utf-8")
        assert "canonical.v_champion_run, migrate_202612250000" in " ".join(text[: text.index("BEGIN READ ONLY;")].replace("--", " ").split()), name
