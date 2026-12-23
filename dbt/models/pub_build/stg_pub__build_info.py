"""The run's build record as metadata.build_info's one row (epic #1395): (run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256,
fiscal_year). A table of the pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub; pub_build_info merges it into the run's row.
The fiscal year is the one the run's hourly export records in its manifest (export_dir, PGDT_PUB_EXPORT; build_record.export_year, #1924): the build's
partition key, which every reader of the build takes from the record.

The rule is not restated here: dt/publish/build_record.py (`info`, `file_sha256`) is loaded by file path, as dbt's lock has not the dt package. The
champion's commit and version are read once, through MLflow, by `python -m dt model-registry resolve --provenance` (build_record.champion_provenance,
decision 0082 point 2), whose one JSON line {"engine", "main_sha", "estimate_version"} the Operator writes to the file the config value champion_file
names (PGDT_PUB_CHAMPION). The tier file (tier_notes_file, PGDT_PUB_TIER_NOTES) is digested by the rule "bytes", as it sits on disk, and
docs/key_numbers.json (key_number_file, the path stg_pub__key_number reads) by the rule "lf". Each stop raises ValueError, so `dbt build` fails at this
stage and nothing is written: a run id of the wrong form, no champion file, a champion file that is not one JSON object of the three texts, and every
stop of the rule (RecordStop, raised again): a commit that is not a full hash, a digest that is not 64 hex characters (a missing file among them) and a
version that is not a plain version name. The run is the config value run_id and the rule's file build_record_file (pub_build.yml), relative to dbt/."""

import importlib.util
import json
import pathlib
import re

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
COLUMNS = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256", "fiscal_year")
CHAMPION = ("engine", "main_sha", "estimate_version")


def export_manifest(export_dir):
    """The run's hourly export manifest (dt/publish/hourly_export.py), from the folder the config value export_dir names (PGDT_PUB_EXPORT)."""
    path = pathlib.Path(export_dir) / "manifest.json" if export_dir else None
    if path is None or not path.is_file():
        raise ValueError(f"PGDT_PUB_EXPORT names no export folder with a manifest ({export_dir!r}): set it to the run's hourly export")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"the export manifest {path} is not JSON: {e}") from None


def rule(build_record_file):
    spec = importlib.util.spec_from_file_location("pgdt_build_record", build_record_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def champion(champion_file):
    """(main_sha, estimate_version) of the champion file: one JSON object of the three texts, as resolve --provenance prints it."""
    path = pathlib.Path(champion_file) if champion_file else None
    if path is None or not path.is_file():
        raise ValueError(f"PGDT_PUB_CHAMPION names no file ({champion_file!r}): write `python -m dt model-registry resolve --provenance` to it")
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"the champion file {path} is not JSON: {e}") from None
    if not isinstance(got, dict) or set(got) != set(CHAMPION) or not all(isinstance(got[k], str) for k in CHAMPION):
        raise ValueError(f"the champion file {path} is not one object of {', '.join(CHAMPION)}, each a text")
    return got["main_sha"], got["estimate_version"]


def row(record, run_id, champion_file, tier_notes_file, key_number_file, export_dir):
    """The run's one row of the rule. Raises ValueError on every stop."""
    main_sha, version = champion(champion_file)
    manifest = export_manifest(export_dir)
    try:
        got = record.info(run_id, main_sha, version, record.file_sha256(tier_notes_file or "", "bytes"), record.file_sha256(key_number_file, "lf"),
                          record.export_year(manifest))
    except record.RecordStop as stop:
        raise ValueError(str(stop)) from None
    return tuple(got[c] for c in COLUMNS)


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    out = row(rule(dbt.config.get("build_record_file")), run_id, dbt.config.get("champion_file"), dbt.config.get("tier_notes_file"),
              dbt.config.get("key_number_file"), dbt.config.get("export_dir"))
    session.execute("create or replace temp table stg_pub__build_info_rows ("
                    + ", ".join(f"{c} {'integer' if c == 'fiscal_year' else 'varchar'}" for c in COLUMNS) + ")")
    session.execute("insert into stg_pub__build_info_rows values (?, ?, ?, ?, ?, ?)", list(out))
    return session.table("stg_pub__build_info_rows")
