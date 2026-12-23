"""The build record of the publication database (dt/publish/build_record.py), built by dbt (epic #1395): the stage dbt/models/pub_build/stg_pub__build_info.py
(a Python model over the rule, loaded by path), its row in pub_build_info (the incremental merge on run_id that never overwrites) and
pub_build_info_is_the_stage, and the champion's provenance as `python -m dt model-registry resolve --provenance` prints it. dbt is not in the engine's
lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy writes it from the model's
merge_clauses, and the Python model is called with a DuckDB session.

Parity: the stage's row is the retired loader's, db/pub/load_build_record.py at BASE, read through git show. The loader's main() is driven in its dry run
with apply_pub.psql replaced by a fake database and champion_provenance faked, and its row is read from the INSERT it sent; the stage reads the same files
and the same provenance, as the champion file. Both are equal, and both stop alike. A clone without BASE skips."""
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
from test_pub_legend_scale import merge_sql  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import build_record as br  # noqa: E402
from dt.registry import model_registry as R  # noqa: E402

DBT = REPO / "dbt"
PB = DBT / "models" / "pub_build"
STAGE, MODEL, PROPS = PB / "stg_pub__build_info.py", PB / "pub_build_info.sql", PB / "pub_build.yml"
SERVED = DBT / "tests" / "pub_build" / "pub_build_info_is_the_stage.sql"
PUB = VARS["pub_target"]
BASE = "a27c9e4389aa047aba0592223c61d5dd4d5d87ee"                              # main before the build record moved to dbt
RULE, KEY_NUMBERS = DBT / PUB["build_record_file"], DBT / PUB["key_number_file"]
AREAS = ("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")
CHANGELOG = chr(10).join(["# Changelog: estimate", "", "## [Unreleased]", "", "### Run ids", "", "| area | run id |", "|---|---|"]
                         + [f"| {a} | `run_{a.lower()}` |" for a in AREAS]
                         + ["", "### Baseline", "the frozen database", "", "## [estimate-0.6.4] - 2026-06-01", "", "released", "", "## [estimate-0.6.5] - never released", "",
                            "held in the frozen database", ""])
SHA = "a" * 40
H64 = "b" * 64
VALUES = "# a comment\nBEGIN\nSET\nlong_feeder_radius_km|4|km\nlong_feeder_stations|5968|stations\nno_unit_row|7|\nROLLBACK\n"
VERSION = "national_estimate.3"  # what champion_provenance gives: the registered model's name and version
COLUMNS = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256", "fiscal_year")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__build_info", STAGE)


# ---- the rule ---------------------------------------------------------------------------------------------------------------------------------------

def test_the_values_file_is_read_line_by_line_and_the_psql_chatter_is_skipped():
    assert br.parse_values(VALUES) == [("long_feeder_radius_km", "4", "km"), ("long_feeder_stations", "5968", "stations"), ("no_unit_row", "7", None)]


@pytest.mark.parametrize("text, message", [("a|1|u\nthis is not a value\n", "line 2"), ("a|1|u\na|2|u\n", "appears twice"), ("a||u\n", "line 1"), ("a|1\n", "line 1"),
                                           ("1bad|1|u\n", "line 1"), ("", "no build value"), ("# only a comment\nBEGIN\n", "no build value")])
def test_a_line_that_is_not_a_build_value_a_repeat_or_an_empty_file_stops(text, message):
    with pytest.raises(SystemExit, match=message):
        br.parse_values(text)


def test_the_operators_capture_footer_is_accepted_only_with_exit_code_zero():
    ok = "a|1|u\n\n--- stderr (NOTICE lines) ---\n\nrc 0\n"
    assert br.parse_values(ok) == [("a", "1", "u")]
    for bad in ("a|1|u\n--- stderr ---\nrc 3\n", "a|1|u\n--- stderr ---\n"):
        with pytest.raises(SystemExit, match="exit code"):
            br.parse_values(bad)


def test_the_recorded_values_file_of_the_operator_parses():
    rows = br.parse_values((REPO / "db" / "pub" / "build_values_out_2026-10-22.txt").read_text(encoding="utf-8"))
    names = {n for n, _, _ in rows}
    assert "long_feeder_stations" in names and "capacity_both_stations" in names and len(rows) == len(names) > 50


def test_the_definitions_add_the_named_choice_in_byte_order_and_a_name_in_both_stops():
    rows = br.definitions(br.parse_values(VALUES))
    assert [r["name"] for r in rows] == sorted(r["name"] for r in rows)
    assert {"name": "opening_finding_margin_pp", "value": "2", "unit": "percentage points"} in rows
    with pytest.raises(SystemExit, match="named definition"):
        br.definitions([("opening_finding_margin_pp", "3", "pp")])


def test_the_info_checks_its_hashes_version_and_year():
    assert br.info("r1", SHA, VERSION, H64, H64, 2024)["main_sha"] == SHA and br.info("r1", SHA, VERSION, H64, H64, 2027)["fiscal_year"] == 2027
    for bad in (("r1", "abc", "v", H64, H64, 2024), ("r1", SHA, "v", "xyz", H64, 2024), ("r1", SHA, "v", H64, "z" * 64, 2024),
                ("r1", SHA, "bad version'", H64, H64, 2024), ("r1", SHA, "v", H64, H64, "2024"), ("r1", SHA, "v", H64, H64, None)):
        with pytest.raises(SystemExit):
            br.info(*bad)


def test_the_year_is_the_export_manifests_and_a_manifest_without_one_stops():
    assert br.export_year({"fiscal_year": 2027, "files": {}}) == 2027
    for bad in ({}, {"fiscal_year": "2024"}, {"fiscal_year": True}, None):
        with pytest.raises(br.RecordStop, match="records no fiscal_year"):
            br.export_year(bad)


def test_the_definitions_carry_the_run_ids_and_the_changelog_hash_derived_from_the_changelog():
    rows = {r["name"]: r for r in br.definitions(br.parse_values(VALUES), CHANGELOG)}
    ids = rows["estimate_run_ids"]["value"].split(";")
    assert ids == [f"{a}=run_{a.lower()}" for a in sorted(AREAS)] and len(ids) == 10
    import hashlib
    assert rows["estimate_changelog_sha256"]["value"] == hashlib.sha256(CHANGELOG.encode("utf-8")).hexdigest()
    assert rows["headroom_claim_id"]["value"] == "headroom-indicative" and "estimate-" not in rows["headroom_claim"]["value"]
    assert {n: rows[n]["value"] for n in ("opening_finding_margin_pp", "opening_finding_agreed", "share_below_zero_rule_agreed")} == {
        "opening_finding_margin_pp": "2", "opening_finding_agreed": "1", "share_below_zero_rule_agreed": "1"}
    with pytest.raises(SystemExit, match="named definition"):
        br.definitions([("estimate_run_ids", "x", None)], CHANGELOG)
    with pytest.raises(SystemExit):
        br.definitions(br.parse_values(VALUES), CHANGELOG.replace("| TEPCO | `run_tepco` |", "| TEPCO | `run_tepco` |" + chr(10) + "| TEPCO | `x` |"))        # an area twice stops in the changelog parser


def test_a_claim_text_that_names_an_estimate_tag_is_refused(monkeypatch):
    br.refuse_tag_in_text("headroom_claim", "A screening value built on this project's estimated hourly net flow.")
    for bad in ("Built on estimate-0.6.5.", "see estimate-1.0.0 for the basis"):
        with pytest.raises(SystemExit, match="names the estimate tag"):
            br.refuse_tag_in_text("headroom_claim", bad)
    monkeypatch.setitem(br.NAMED, "headroom_claim", ("Indicative headroom, as in estimate-0.6.5.", None))
    with pytest.raises(SystemExit, match="names the estimate tag"):
        br.definitions(br.parse_values(VALUES), CHANGELOG)


def test_the_claim_line_is_the_validators_amended_wording_word_for_word():
    # PGDT_state/validator/headroom_claim_text_2026-10-23.md, amended after Zetrach-Solution/power-grid-dt-history#850
    assert br.NAMED["headroom_claim"][0] == (
        "Indicative headroom is a screening value from each substation's operating capacity and this project's "
        "estimated hourly net flow; it is not an engineering study and not the available capacity a utility publishes.")


def test_a_crlf_checkout_and_the_lf_blob_have_one_file_digest_and_a_binary_file_is_hashed_as_it_is(tmp_path):
    lf, crlf, binary = tmp_path / "lf.json", tmp_path / "crlf.json", tmp_path / "b.bin"
    lf.write_bytes(b'{\n  "a": 1\n}\n')
    crlf.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')
    assert br.file_sha256(crlf, "lf") == br.file_sha256(lf, "lf") and br.file_sha256(crlf) != br.file_sha256(lf)      # the default is the bytes: the tier notes are not in git
    binary.write_bytes(b"\x00\r\n\x01")
    assert br.file_sha256(binary, "lf") ==__import__("hashlib").sha256(b"\x00\r\n\x01").hexdigest()


# ---- the champion's commit and version (decision 0082 point 2, #1241), and the line resolve --provenance prints -----------------------------------
@pytest.fixture()
def registry(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    client = mlflow.MlflowClient(tracking_uri=uri, registry_uri=uri)
    exp = client.create_experiment("toy", artifact_location=(tmp_path / "artifacts").as_uri())

    def champion(name, git_sha=SHA):
        run = client.create_run(exp, tags={"mlflow.source.git.commit": git_sha} if git_sha else {})
        client.create_registered_model(name)
        version = client.create_model_version(name, f"runs:/{run.info.run_id}/model", run_id=run.info.run_id)
        client.set_registered_model_alias(name, "champion", version.version)
        return version

    yield client, champion
    mlflow.set_registry_uri(None)


def test_the_commit_and_the_version_are_the_champions_read_through_the_alias(registry):
    client, champion = registry
    champion("toy-engine")
    assert br.champion_provenance("toy-engine", client) == (SHA, "toy-engine.1")
    sha, version = br.champion_provenance("toy-engine", client)
    assert br.info("r1", sha, version, H64, H64, 2024)["estimate_version"] == "toy-engine.1"


def test_no_champion_or_a_champion_whose_run_records_no_commit_stops(registry):
    client, champion = registry
    with pytest.raises(SystemExit, match="does not resolve"):
        br.champion_provenance("nothing-registered", client)
    champion("no-commit", git_sha=None)
    with pytest.raises(SystemExit, match="records no full commit hash"):
        br.champion_provenance("no-commit", client)


def test_resolve_provenance_prints_the_champion_file_and_stops_on_a_champion_with_no_commit(registry, capsys, monkeypatch):
    _, champion = registry
    champion("toy-engine")
    assert R.main(["resolve", "toy-engine", "--provenance"]) == 0
    line = capsys.readouterr().out
    assert line.count("\n") == 1 and json.loads(line) == {"engine": "toy-engine", "main_sha": SHA, "estimate_version": "toy-engine.1"}
    assert list(json.loads(line)) == list(stage.CHAMPION)
    from dt.engine import registry as engines
    monkeypatch.setattr(engines, "champion", lambda entries=None: {"id": "toy-engine"})        # the default: the engine registry's champion
    assert R.main(["resolve", "--provenance"]) == 0 and json.loads(capsys.readouterr().out)["engine"] == "toy-engine"
    champion("no-commit", git_sha=None)
    with pytest.raises(SystemExit, match="records no full commit hash"):
        R.main(["resolve", "no-commit", "--provenance"])
    assert capsys.readouterr().out == ""                                                        # nothing for the Operator to write
    for argv in (["resolve"], ["resolve", "toy-engine", "--provenance", "--alias", "challenger"]):
        with pytest.raises(SystemExit):
            R.main(argv)


# ---- parity with the retired loader -------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader as it was at BASE, imported from a copy; it imports today's build_record, whose rule is BASE's (checked below)."""
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:db/pub/load_build_record.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode != 0:
        pytest.skip(f"this clone does not hold {BASE}")
    path = tmp_path_factory.mktemp("base") / "load_build_record_at_base.py"
    path.write_text(got.stdout, encoding="utf-8")
    return _load("load_build_record_at_base", path)


class Db:
    """The retired loader's database for a first load: no record of the run; a script's read-back echoes the row its INSERT sent."""

    def __init__(self):
        self.scripts = []

    @staticmethod
    def sent(text):
        return tuple(re.findall(r"'([^']*)'", text.split("VALUES (", 1)[1].split(", now())", 1)[0]))

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            return "info\t" + "\t".join(self.sent(self.scripts[-1])) + "\n"
        if "FROM metadata.build_info WHERE" in sql:
            return "\n"
        raise AssertionError(sql)


LF, CRLF = b'{\n  "a": 1\n}\n', b'{\r\n  "a": 1\r\n}\r\n'
CASES = {                                                                           # (tier file, key numbers file); None: the repository's
    "LF files": (LF, LF),
    "a CRLF tier file (rule bytes)": (CRLF, LF),
    "a CRLF key_numbers.json (rule lf)": (LF, CRLF),
    "the repository's docs/key_numbers.json": (LF, None),
}
STOP_CASES = {                                                                      # (main_sha, estimate_version, tier file), and the message
    "a short commit hash": (("a" * 7, VERSION, LF), "main sha 'aaaaaaa' is not a full 40-character hash"),
    "a version that contains a space": ((SHA, "national estimate.3", LF), "estimate version 'national estimate.3' is not a plain version name"),
    "a missing tier file": ((SHA, VERSION, None), "the tier notes sha256 is not 64 hex characters"),
}


def files(tmp_path, tier, key):
    paths = tmp_path / "tier_notes.json", tmp_path / "key_numbers.json"
    if tier is not None:
        paths[0].write_bytes(tier)
    if key is None:
        return paths[0], KEY_NUMBERS
    paths[1].write_bytes(key)
    return paths


def old(base, tmp_path, monkeypatch, tier=LF, key=LF, provenance=(SHA, VERSION)):
    """The row the retired loader sent in its dry run."""
    tier_path, key_path = files(tmp_path, tier, key)
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)

    def provenance_of(engine, client=None):
        if isinstance(provenance, BaseException):
            raise provenance
        return provenance
    monkeypatch.setattr(br, "champion_provenance", provenance_of)
    real = br.info                                                              # BASE's info had no year (#1924 added it): the loader gets BASE's five fields
    monkeypatch.setattr(br, "info", lambda *a: {k: v for k, v in real(*a, FY).items() if k != "fiscal_year"})
    fake = Db()
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.main(["--run-id", "r1", "--tier-notes", str(tier_path), "--key-numbers", str(key_path), "--engine", "national_estimate"]) == 0
    (script,) = fake.scripts
    assert script.rstrip().endswith("ROLLBACK;")
    return Db.sent(script)


def champion_file(tmp_path, main_sha=SHA, version=VERSION, text=None):
    path = tmp_path / "champion.json"
    path.write_text(text if text is not None else json.dumps({"engine": "national_estimate", "main_sha": main_sha, "estimate_version": version}) + "\n",
                    encoding="utf-8")
    return path


FY = 2024                                                                           # the fixtures' export year


def export_dir(folder, year=FY):
    """The run's hourly export folder, holding the manifest alone: the record reads its fiscal year."""
    export = pathlib.Path(folder) / "export"
    export.mkdir(exist_ok=True)
    (export / "manifest.json").write_text(json.dumps({"fiscal_year": year, "files": {}}), encoding="utf-8")
    return str(export)


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, champion, tier, key, run="r1", export=None):
        self.seen = {}
        self.values = {"run_id": run, "champion_file": champion, "tier_notes_file": tier, "key_number_file": key, "build_record_file": str(RULE),
                       "export_dir": export_dir(pathlib.Path(tier).parent) if export is None else export}   # the tier file is the test's own

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def run_stage(con, champion, tier, key, run="r1", export=None):
    dbt = types.SimpleNamespace(config=Config(champion, tier, key, run, export), ref=pytest.fail, source=pytest.fail)
    return stage.model(dbt, con), dbt.config


def new(tmp_path, tier=LF, key=LF, main_sha=SHA, version=VERSION, run="r1", con=None):
    tier_path, key_path = files(tmp_path, tier, key)
    relation, _ = run_stage(con or duckdb.connect(), str(champion_file(tmp_path, main_sha, version)), str(tier_path), str(key_path), run)
    (row,) = relation.fetchall()
    return row


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_stage_is_the_retired_loaders_row(case, base, tmp_path, monkeypatch):
    tier, key = CASES[case]
    want, got = old(base, tmp_path, monkeypatch, tier, key), new(tmp_path, tier, key)
    assert got[:5] == want and got[:3] == ("r1", SHA, VERSION) and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in got[3:5]) and got[5] == FY
    assert got[3] == br.file_sha256(tmp_path / "tier_notes.json") and got[4] == br.file_sha256(files(tmp_path, tier, key)[1], "lf")
    if key == CRLF:
        assert got[4] == br.file_sha256(tmp_path / "key_numbers.json", "lf") != br.file_sha256(tmp_path / "key_numbers.json")
    if tier == CRLF:
        assert got[3] != br.file_sha256(tmp_path / "tier_notes.json", "lf")


@pytest.mark.parametrize("case", sorted(STOP_CASES))
def test_both_stop_alike(case, base, tmp_path, monkeypatch):
    (main_sha, version, tier), message = STOP_CASES[case]
    with pytest.raises(SystemExit) as was:
        old(base, tmp_path, monkeypatch, tier=tier, provenance=(main_sha, version))
    with pytest.raises(ValueError) as now:
        new(tmp_path, tier=tier, main_sha=main_sha, version=version)
    assert message in str(was.value) and str(was.value) == str(now.value)


def test_a_champion_with_no_commit_stops_both(base, tmp_path, monkeypatch):
    # the loader asked champion_provenance itself; now resolve --provenance does, and stops before it prints a line (above). A file without the
    # commit stops the stage too.
    with pytest.raises(SystemExit, match="records no full commit hash"):
        old(base, tmp_path, monkeypatch, provenance=br.RecordStop("stop: the run behind models:/national_estimate@champion records no full commit hash"))
    with pytest.raises(ValueError, match="main sha '' is not a full 40-character hash"):
        new(tmp_path, main_sha="")


@pytest.mark.parametrize("text, message", [(None, "PGDT_PUB_CHAMPION names no file"), ("", "is not JSON"), ("not json", "is not JSON"),
                                           ("[]", "is not one object"), ('{"main_sha": "x", "estimate_version": "y"}', "is not one object"),
                                           (json.dumps({"engine": "e", "main_sha": SHA, "estimate_version": 3}), "is not one object"),
                                           (json.dumps({"engine": "e", "main_sha": SHA, "estimate_version": VERSION, "x": "1"}), "is not one object")])
def test_a_missing_or_malformed_champion_file_stops_the_stage(text, message, tmp_path):
    tier, key = files(tmp_path, LF, LF)
    champion = str(tmp_path / "none.json") if text is None else str(champion_file(tmp_path, text=text))
    with pytest.raises(ValueError, match=message):
        run_stage(duckdb.connect(), champion, str(tier), str(key))
    with pytest.raises(ValueError, match="PGDT_PUB_CHAMPION names no file"):
        run_stage(duckdb.connect(), "", str(tier), str(key))
    with pytest.raises(ValueError, match="not a publication run id"):
        new(tmp_path, run="r1'; drop")


@pytest.mark.parametrize("manifest, message", [(None, "PGDT_PUB_EXPORT names no export folder"), ("not json", "is not JSON"),
                                               ('{"files": {}}', "records no fiscal_year"), ('{"fiscal_year": "2024"}', "records no fiscal_year")])
def test_a_missing_export_manifest_or_one_without_a_fiscal_year_stops_the_stage(manifest, message, tmp_path):
    tier, key = files(tmp_path, LF, LF)
    export = tmp_path / "bad_export"
    if manifest is not None:
        export.mkdir()
        (export / "manifest.json").write_text(manifest, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        run_stage(duckdb.connect(), str(champion_file(tmp_path)), str(tier), str(key), export=str(export))


def without_the_records_year(text):
    """The rule's code below its docstring without what #1924 added (export_year and info's fiscal_year): what a BASE before it held."""
    body = text.split('\n"""\n', 1)[1]
    body = body.replace(body[body.index("def export_year("):body.index("def info(")], "").replace(", fiscal_year):\n", "):\n")
    body = body.replace('    if type(fiscal_year) is not int:\n        raise RecordStop(f"stop: the fiscal year {fiscal_year!r} is not an integer")\n', "")
    return body.replace('        "fiscal_year": fiscal_year,\n', "")


def test_the_rule_is_bases_but_the_records_year_and_the_stage_loads_on_the_standard_library():
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/build_record.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode == 0:                                                     # the docstring changed, and #1924 added the record's fiscal year; no other line did
        assert got.stdout.split('\n"""\n', 1)[1] == without_the_records_year(RULE.read_text(encoding="utf-8"))
    for path in (STAGE, RULE):
        imported = {line.split()[1].split(".")[0] for line in path.read_text(encoding="utf-8").splitlines() if line.startswith(("import ", "from "))}
        assert imported <= set(sys.stdlib_module_names), (path.name, imported)
    assert not re.search(r"\{\{|\{%|\{#", STAGE.read_text(encoding="utf-8"))                    # no Jinja delimiter in a Python model (#1599)


def test_the_python_model_its_config_and_its_columns(tmp_path):
    tier, key = files(tmp_path, LF, LF)
    relation, config = run_stage(duckdb.connect(), str(champion_file(tmp_path)), str(tier), str(key))
    assert config.seen == {"materialized": "table", "database": "memory"} and tuple(relation.columns) == COLUMNS == stage.COLUMNS
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    cfg = models["stg_pub__build_info"]
    assert cfg["champion_file"] == "{{ env_var('PGDT_PUB_CHAMPION', '') }}" and cfg["tier_notes_file"] == "{{ env_var('PGDT_PUB_TIER_NOTES', '') }}"
    assert cfg["export_dir"] == "{{ env_var('PGDT_PUB_EXPORT', '') }}" and [str(t) for t in relation.types][-1] == "INTEGER"
    assert cfg["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}"
    assert all(cfg[k] == f"{{{{ var('pub_target').{k} }}}}" for k in ("build_record_file", "key_number_file"))
    assert (RULE.resolve(), KEY_NUMBERS.resolve()) == (REPO / "dt" / "publish" / "build_record.py", REPO / "docs" / "key_numbers.json")
    assert "read_text('{{ var('pub_target').key_number_file }}')" in (PB / "stg_pub__key_number.sql").read_text(encoding="utf-8")   # the path the key numbers' stage reads
    assert cfg["tags"] == ["pub_record"] and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$") and PUB["record_tag"] == "pub_record"


# ---- pub_build_info over two runs, compiled and run in DuckDB ----------------------------------------------------------------------------------

REFS = {"stg_pub__build_info": "stg_pub__build_info", "pub_build_info": "pgdt_pub.metadata.build_info"}


def database():
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it, and metadata.build_info as migrate_pub_001 creates it."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.metadata")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, main_sha varchar not null, estimate_version varchar not null,"
                " tier_notes_sha256 varchar, key_numbers_sha256 varchar, built_at timestamptz not null, fiscal_year integer not null)")   # + migrate_pub_202612241700
    return con


def model_config():
    captured = {}
    compiled(MODEL, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_build_info")


def build(con, tmp_path, run, tier=LF, year=FY):
    """The record step for the run: the stage, then the model's merge as dbt-duckdb runs it. Returns the merge count."""
    tier_path, key_path = files(tmp_path, tier, None)
    run_stage(con, str(champion_file(tmp_path)), str(tier_path), str(key_path), run, export=export_dir(tmp_path, year))
    con.execute("create or replace table stg_pub__build_info as select * from stg_pub__build_info_rows")
    con.execute("create or replace temp table pub_build_info__dbt_tmp as " + compiled(MODEL, REFS, run))
    return con.execute(merge_sql("pgdt_pub.metadata.build_info", "pub_build_info__dbt_tmp", model_config())).fetchone()[0]


def table(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select * from pgdt_pub.metadata.build_info{where} order by run_id").fetchall()  # noqa: S608 (the test's table)


def problems(con, run="r1"):
    return con.execute(compiled(SERVED, REFS, run)).fetchall()


def test_the_merge_inserts_a_second_build_changes_nothing_another_run_stays_and_the_test_catches_other_content(tmp_path):
    con = database()
    assert build(con, tmp_path, "r0") == 1
    other = table(con, "r0")
    con.execute("create or replace table stg_pub__build_info as select 'r1' as run_id, * exclude (run_id) from stg_pub__build_info")
    assert problems(con, "r1") == [("build_info: the run is not recorded", "r1")]
    assert build(con, tmp_path, "r1") == 1                                                                         # insert
    after = table(con)
    assert problems(con, "r1") == [] and table(con, "r0") == other and [r[:5] for r in table(con, "r1")] == [("r1", *other[0][1:5])]
    assert build(con, tmp_path, "r1") == 0 and table(con) == after                                                # a second build changes nothing, built_at with it
    assert build(con, tmp_path, "r1", tier=CRLF) == 0 and table(con) == after                                     # a record of other content: never overwritten,
    assert problems(con, "r1") == [("build_info: the run is recorded with other content (a run id names one build)", "r1")]   # and the test fails
    assert table(con, "r0") == other                                                                              # another run's record stays equal
    assert build(con, tmp_path, "r1", year=2027) == 0 and table(con) == after and problems(con, "r1") != []         # nor by another year
    assert build(con, tmp_path, "r27", year=2027) == 1 and table(con, "r27")[0][-1] == 2027 and other[0][-1] == FY  # each run records its export's year


def test_the_model_never_creates_the_table_and_reads_the_run_id_from_the_environment():
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop table metadata.build_info; --")
    config = model_config()
    assert (config["alias"], config["schema"], config["unique_key"], config["incremental_strategy"], config["full_refresh"]) == (
        "build_info", "metadata", ["run_id"], "merge", False)
    assert config["tags"] == ["pub_record"] and config["grants"] == {"select": ["pub_api_internal", "pub_api_ro", "pub_scenario_runner"]}
    assert "now() as built_at" in MODEL.read_text(encoding="utf-8") and "config(tags=['pub_record'])" in SERVED.read_text(encoding="utf-8")
    for path in (MODEL, SERVED):
        assert "ref('stg_pub__build_info')" in path.read_text(encoding="utf-8"), path.name


# ---- the loader is gone, its rollback is seal_run.py --discard, and the runbook ----------------------------------------------------------------

def test_the_loader_is_gone_and_the_runbook_records_the_run_with_dbt_first():
    assert not (REPO / "db" / "pub" / ("load_build" + "_record.py")).exists()
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    steps = dict(re.findall(r"(?ms)^# (\d)\. (.*?)(?=^# \d\. |^```)", section))
    record, build4 = steps["4"].split(".venv/bin/dbt build")[1:3]
    assert "model-registry resolve --provenance > " in steps["4"] and "PGDT_PUB_CHAMPION=" in steps["4"] and "PGDT_PUB_TIER_NOTES=" in steps["4"]
    assert record.split("\n")[0].strip() == "--target pub --select tag:pub_record" and "--exclude tag:pub_record" not in record
    assert "--exclude tag:pub_after_series tag:pub_after_headroom tag:pub_record" in build4
    assert "seal_run.py --run-id <run> --discard" in section and "--rollback`, which deletes the run's" not in section
