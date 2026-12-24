"""pub.key_number built by dbt (#1439, epic #1395): the stage dbt/models/pub_build/stg_pub__key_number.sql, the model pub_key_number, the tests of
dbt/tests/pub_build/ and the build role's migration. dbt is not in the engine's lock, so each file is compiled here the way dbt renders it (Jinja with
the project's vars) and run in DuckDB, the engine and the version (2.0.1) of dbt's own lock (dbt/uv.lock) that the pub target runs it on.

The parity of step 5 is held here: the stage's rows are the rows the retired Python loader of db/pub/ (its rows_of) gave, whose rule `reference` below
restates in Python, on the DOC fixture and on the real file, compared as sets of (key, value, unit, file_sha256). It replaces that loader's tests."""
import hashlib
import json
import pathlib
import re
import sys
import types

import duckdb
import jinja2
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
import restore_check  # noqa: E402

from dt.core import disclosure_rules as rules  # noqa: E402
from dt.core import seal  # noqa: E402
from dt.publish import build_record  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__key_number.sql"
MODEL = DBT / "models" / "pub_build" / "pub_key_number.sql"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__key_number_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_key_number_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612212000_build_role.sql"
KEY_NUMBERS = REPO / "docs" / "key_numbers.json"
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
COLUMNS = ("key", "value", "unit", "file_sha256")

DOC = {"_provenance": {"x": 1}, "stations": {"headline": 5968, "decision_layer": 5964, "estimated": 6270, "registry_daicho": 6378}, "regions": 10,
       "capture_fy2024": {"within_10pct": 0.25, "note": "a b'q", "in_band_102_108": True}, "tiers": {"register": {"total": {"T1": 1278}, "by_area": {"TEPCO": {"T1": 1249}}, "basis": "register stations with an estimate"}}, "valid_tiers": {"T1_measured": 1}, "src_layers": {"z1": 1378}}


def compiled(path, key_numbers=KEY_NUMBERS, refs=None, env=None):
    """The file as dbt compiles it on the pub target: the project's vars, with docs/key_numbers.json at `key_numbers`."""
    values = {**VARS, "pub_target": {**VARS["pub_target"], "key_number_file": pathlib.Path(key_numbers).as_posix()}}
    return jinja2.Environment().from_string(path.read_text(encoding="utf-8")).render(
        var=values.__getitem__, config=lambda **kw: "", ref=(refs or {}).get, env_var=lambda k, d="": (env or {}).get(k, d), execute=True,
        modules=types.SimpleNamespace(re=re), exceptions=types.SimpleNamespace(raise_compiler_error=lambda m: pytest.fail(m)))


def staged(path=KEY_NUMBERS):
    """A DuckDB connection holding the stage as the view stg_pub__key_number."""
    con = duckdb.connect()
    con.execute("create view stg_pub__key_number as " + compiled(STAGE, path))
    return con


def stage_rows(path=KEY_NUMBERS):
    """The stage's published rows as (key, value, unit, file_sha256)."""
    return staged(path).execute(f"select {', '.join(COLUMNS)} from stg_pub__key_number where disclosure = 'published' order by key").fetchall()


def stops(path):
    con = staged(path)
    return sorted(con.execute(compiled(STOPS, path, refs={"stg_pub__key_number": "stg_pub__key_number"})).fetchall(), key=str)


def reference(path):
    """The retired loader's rows, by its rule: restore_check's flattening, the published list, a float's repr, the digits of an int, a boolean as
    Python prints it, and the sha256 of the file with CRLF read as LF."""
    raw = pathlib.Path(path).read_bytes()
    sha = hashlib.sha256(build_record.content_bytes(raw, "lf")).hexdigest()
    return {(k, repr(v) if isinstance(v, float) else str(v), None, sha) for k, v in restore_check.flatten(json.loads(raw.decode("utf-8"))).items()
            if rules.key_number_listed(k, rules.KEY_NUMBERS_PUBLISHED)}


@pytest.fixture
def kn(tmp_path):
    path = tmp_path / "kn.json"
    path.write_text(json.dumps(DOC), encoding="utf-8")
    return path


def write(tmp_path, doc, name="doc.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_the_rows_are_the_published_leaves_as_text_with_the_files_hash_and_provenance_and_held_back_keys_left_out(kn):
    rows = stage_rows(kn)
    sha = hashlib.sha256(kn.read_bytes()).hexdigest()
    assert rows == [(k, v, None, sha) for k, v in [("capture_fy2024.in_band_102_108", "True"), ("capture_fy2024.within_10pct", "0.25"), ("regions", "10"),
                                                   ("stations.decision_layer", "5964"), ("stations.headline", "5968"),
                                                   ("tiers.register.by_area.TEPCO.T1", "1249"), ("tiers.register.total.T1", "1278")]]
    assert stops(kn) == []


@pytest.mark.parametrize("which", ["fixture", "real file"])
def test_the_stage_is_the_loaders_rows_with_no_differing_row(kn, which):
    """Step 5's parity: the symmetric difference between the stage and the retired loader's rows is empty, and so the count is equal."""
    path = kn if which == "fixture" else KEY_NUMBERS
    new, old = set(stage_rows(path)), reference(path)
    assert new ^ old == set() and len(stage_rows(path)) == len(old) > 0


def test_a_float_is_written_as_python_writes_it(tmp_path):
    """The likely difference (the issue's stop rule): DuckDB's text of a double is Python's repr, the shortest text that reads back."""
    values = [0.1, 1.0, 1e16, 1e15, 123456789012345.6, 1e-05, 0.0001, 1.5e-07, 2.5e22, -0.0, 100000.0, 1 / 3, 99.75, 12.3]
    path = write(tmp_path, {"capture": {str(i): v for i, v in enumerate(values)}})
    assert {k: v for k, v, _u, _s in stage_rows(path)} == {f"capture.{i}": repr(v) for i, v in enumerate(values)}


def test_lists_and_underscore_keys_are_left_out_as_restore_check_flattens(tmp_path):
    path = write(tmp_path, {"regions": 10, "capture": {"a": [1, 2], "_b": 3, "c": {"_d": 4, "e": False}}, "_x": {"regions": 1}})
    assert [(k, v) for k, v, _u, _s in stage_rows(path)] == [("capture.c.e", "False"), ("regions", "10")]
    assert set(stage_rows(path)) == reference(path)


def test_the_stops_are_the_loaders(tmp_path):
    assert stops(write(tmp_path, {**DOC, "brand_new": {"count": 1}})) == [("in neither list", "brand_new.count")]
    assert stops(write(tmp_path, {"regions": None})) == [("not a number or a boolean", "regions")]
    assert stops(write(tmp_path, {"regions": "x"})) == [("not a number or a boolean", "regions")]
    assert stops(write(tmp_path, {"regions": ""})) == [("not a number or a boolean", "regions")]
    assert stops(write(tmp_path, {"stations": {"estimated": 1}})) == [("no key number", None)]
    assert stops(write(tmp_path, {"capture": {"a\tb": 1}})) == [("a tab or a line break", "capture.a\tb")]
    # a key under tiers outside its two published prefixes and its basis stops too (the Validator's conditions, 2026-10-28)
    new_split = {"regions": 10, "tiers": {"register": {"total": {"T1": 1}, "by_area": {"TEPCO": {"T1": 1}}, "basis": "words", "new_split": {"T1": 1}}}}
    assert stops(write(tmp_path, new_split)) == [("in neither list", "tiers.register.new_split.T1")]


def test_every_tier_placeholder_of_the_copy_is_a_published_row_of_the_real_file_and_the_held_back_text_is_not():
    """22 `{kn:tiers...}` placeholders could not be filled while `tiers` was held back (the Validator's interim acceptance, 2026-10-28)."""
    keys = {k for k, _v, _u, _s in stage_rows()}
    wanted = {m for f in (REPO / "docs" / "product" / "copy").glob("*.md") for m in re.findall(r"\{kn:(tiers\.[^}]+)\}", f.read_text(encoding="utf-8"))}
    assert wanted and wanted <= keys, sorted(wanted - keys)
    areas = {k.split(".")[3] for k in keys if k.startswith("tiers.register.by_area.")}
    assert sum(1 for k in keys if k.startswith("tiers.register.")) == 4 + 4 * len(areas)
    every = restore_check.flatten(json.loads(KEY_NUMBERS.read_text(encoding="utf-8")))
    assert isinstance(every["capture_fy2024.note"], str) and "capture_fy2024.note" not in keys     # the note exists, so the hold-back does something
    assert not any(k.startswith(("tiers.register.basis", "valid_tiers", "src_layers", "stations.estimated", "stations.registry_daicho")) for k in keys)


def test_the_rows_carry_the_digest_of_the_lf_form_whether_the_checkout_is_crlf_or_lf(tmp_path):
    text = json.dumps(DOC, indent=2) + "\n"
    lf, crlf = tmp_path / "lf.json", tmp_path / "crlf.json"
    lf.write_bytes(text.encode("utf-8"))
    crlf.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    want = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert {r[3] for r in stage_rows(lf)} == {want} == {r[3] for r in stage_rows(crlf)}


def test_the_disclosure_var_is_the_two_lists_of_the_disclosure_rules():
    assert VARS["key_number_disclosure"] == {"published": list(rules.KEY_NUMBERS_PUBLISHED), "held_back": list(rules.KEY_NUMBERS_HELD_BACK)}


def test_the_real_file_restores_clean_by_restore_checks_comparison_and_holds_no_text_row():
    stored = {k: v for k, v, _u, _s in stage_rows()}
    published = restore_check.published_leaves(KEY_NUMBERS)
    assert restore_check.compare(published, stored) == ([], [], []) and len(stored) > 20 and stops(KEY_NUMBERS) == []
    assert "capture_fy2024.note" not in stored and not any(k.startswith(("valid_tiers", "src_layers", "stations.estimated")) for k in stored)


def test_the_model_serves_the_stages_published_rows_for_the_run_and_the_served_test_catches_a_difference(kn):
    con = staged(kn)
    env = {VARS["pub_target"]["run_id_var"]: "r1"}
    refs = {"stg_pub__key_number": "stg_pub__key_number", "pub_key_number": "key_number"}
    con.execute("create table key_number as " + compiled(MODEL, kn, refs=refs, env=env))
    con.execute("insert into key_number values ('r0', 'regions', '9', null, 'x')")                       # another run's rows are not this run's
    served = compiled(SERVED, kn, refs=refs, env=env)
    assert con.execute("select count(*) from key_number where run_id = 'r1'").fetchone()[0] == 7 and con.execute(served).fetchall() == []
    con.execute("update key_number set value = '5967' where run_id = 'r1' and key = 'stations.headline'")
    assert sorted(r[:3] for r in con.execute(served).fetchall()) == [("in the file, not served", "stations.headline", "5968"),
                                                                    ("served, not in the file", "stations.headline", "5967")]


def test_the_run_id_rule_is_seal_run_id_and_the_model_replaces_one_run_and_is_never_fully_refreshed():
    assert re.compile(VARS["pub_target"]["run_id_pattern"]).pattern.strip("^$") == seal.RUN_ID.pattern
    text = MODEL.read_text(encoding="utf-8")
    for fragment in ("incremental_strategy='delete+insert'", "unique_key='run_id'", "full_refresh=false", "on_schema_change='fail'", "alias='key_number'"):
        assert fragment in text, fragment
    assert "database='memory'" in STAGE.read_text(encoding="utf-8")                                         # the stage never reaches pgdt_pub
    props = yaml.safe_load((DBT / "models" / "pub_build" / "pub_build.yml").read_text(encoding="utf-8"))
    config = next(m["config"] for m in props["models"] if m["name"] == "pub_key_number")
    # dbt checks an incremental model's enforced contract against its properties' on_schema_change at parse, before config() applies: without it
    # every `dbt parse` stops, on every target, and with it the image build (#1447)
    assert config["contract"] == {"enforced": True} and config["on_schema_change"] == "fail"


def test_the_build_roles_migration_is_the_newest_runs_only_in_pgdt_pub_and_grants_what_grants_yml_declares():
    # a later migration's pull request bounds this to the versions below its own: pub_202612212359 (#1452) came after it
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert apply_pub.version_of(MIGRATION) == "pub_202612212000" == [v for v in versions if v < "pub_202612212359"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612212359_operating_capacity_names.sql") - 1
    assert migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    code = "\n".join(re.sub(r"--.*$", "", line) for line in MIGRATION.read_text(encoding="utf-8").splitlines())
    first = code.index("DO $$")
    assert code[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in code[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", code) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", code)
    for later in ("migrate_pub_202612221200_product_text_build.sql", "migrate_pub_202612221500_station_primary_kv_build.sql",   # #1483, #1504, #1524, #1549
                  "migrate_pub_202612222000_station_roster_build.sql", "migrate_pub_202612222201_area_build.sql",   # #1557
                  "migrate_pub_202612222300_legend_scale_build.sql", "migrate_pub_202612230100_station_typical_build.sql",   # #1569
                  "migrate_pub_202612230300_service_area_build.sql", "migrate_pub_202612230400_frames_build.sql",   # #1580, #1591
                  "migrate_pub_202612230500_station_rank_build.sql", "migrate_pub_202612230600_finding_build.sql",    # #1598, #1605
                  "migrate_pub_202612230800_lens_build.sql", "migrate_pub_202612230900_station_series_build.sql",    # #1609, #1613
                  "migrate_pub_202612231301_headroom_build.sql", "migrate_pub_202612232330_build_info_build.sql",   # #1671, #1395
                  "migrate_pub_202612242301_area_price_build.sql"):   # #2082
        code += "\n".join(re.sub(r"--.*$", "", line) for line in (REPO / "db" / "pub" / later).read_text(encoding="utf-8").splitlines())
    grants = re.findall(r"^GRANT ([A-Z, ]+) ON (?:SCHEMA |DATABASE )?([a-z_., ]+) TO pub_build_w;", code, re.M)
    role = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    held = {(p.strip(), rel.strip()) for ps, rels in grants for p in ps.split(",") for rel in rels.split(",")}
    want = ({("CONNECT", "pgdt_pub")} | {("USAGE", s) for s in role["usage"]}
            | {(p.upper(), t) for p in ("select", "insert", "delete") for t in role[p]})
    assert held == want


def test_the_database_itself_refuses_the_build_roles_write_into_a_sealed_run():
    # the seal holds in the database, not only in dbt's guard: a session with pub_build_w's DSN that skips the guard cannot insert into or delete
    # from a sealed run, nor insert into an unrecorded one; the migration asserts the trigger is present and enabled
    code = " ".join(re.sub(r"--.*$", "", line) for line in MIGRATION.read_text(encoding="utf-8").splitlines())
    flat = re.sub(r"\s+", " ", code)
    function = "metadata.key_number_build_refuses_sealed_run()"
    assert ("CREATE TRIGGER key_number_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.key_number FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {function};") in flat
    body = flat[flat.index(f"CREATE FUNCTION {function}"):flat.index("CREATE TRIGGER key_number_build_refuses_sealed_run")]
    assert "SECURITY DEFINER" not in body and "SET search_path = pg_catalog" in body
    assert f"d.run_id = run AND d.name = '{seal.SEAL_NAME}' AND d.value = run" in body                       # the seal row refuse_if_sealed reads
    assert "TG_OP = 'INSERT' AND NOT EXISTS (SELECT 1 FROM metadata.build_info i WHERE i.run_id = run)" in body
    assert flat.index("CREATE TRIGGER key_number_build_refuses_sealed_run") < flat.index("RESET ROLE;")     # created as pub_owner, the table's owner
    assert "tgname = 'key_number_build_refuses_sealed_run' AND tgenabled = 'O'" in flat[flat.index("RESET ROLE;"):]
