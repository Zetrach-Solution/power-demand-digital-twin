"""What went into a run, in a form that can be checked afterwards.

A run record that says "engine v6.5, FY2024" cannot answer the question that
actually matters months later: *is this number still the one I would get today?*
Answering it needs the state of the inputs, not their names.

Three parts, each cheap to compute:

    model      the scientific parameters (conf/model), by digest
    files      the artifacts the engine refuses to start without, by sha256 of their
               content with CRLF read as LF (the same on every host; a heuristic for the
               committed form, not git's object; see HASH_RULES)
    data       the raw public data, by the manifest digest
    tables     the database tables the engine reads, by row count and latest row

Table state is deliberately coarse. A full checksum of 55 million rows would cost
minutes and buy little: what changes in practice is that a table gets reloaded or
extended, and row count plus latest timestamp catches that. The engine's required
files, which are small and decide the level, are hashed exactly.
"""

import hashlib
import json
import pathlib
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]

# The files the engine will not start without. If one of these changes, the numbers
# change with it — so they are hashed, not merely listed.
REQUIRED_FILES = [
    "artifacts/out/station_levels_v6.csv",
    "artifacts/out/national_verdict_v5.csv",
    "artifacts/out/monthly_factor_tepco.json",
    "artifacts/out/hourshape_factor_tepco.json",
    "artifacts/out/tepco_edges_raw.csv",
    "artifacts/fit/fit_regional_capacity_202409.csv",
]

# Tables the engine reads. Coarse state is enough to notice a reload.
ENGINE_TABLES = [
    "canonical.haihen_roster",
    "canonical.mesh_substation_allocation",
    "canonical.substation_pv",
    "lab_data.substation_master",
    "lab_data.pv_regional_gen",
    "public_data.census_mesh_1km",
    "public_data.econ_census_mesh_1km",
    "public_data.flow_estimation_input",
]


# How a file is hashed (IWA-136). One rule, used by this module, dt/registry/runs.py and
# governance/golden.py alike.
#
#   "lf"     the rule for everything written from 2026-09-13: a file with no NUL byte is
#            read with every CRLF as LF; a lone CR is kept, and a file with a NUL byte is
#            hashed as it is. It is a heuristic for the committed form, not git's object,
#            and it consults neither .gitattributes nor core.autocrlf. For the files hashed
#            here, which git stores with LF (i/lf), it gives the content git stores, so a
#            Windows checkout (core.autocrlf=true, CRLF on disk) and a Linux one (LF) give
#            one digest for one content. A file committed with CRLF would still hash the
#            same on every host, but not as git stores it.
#   "bytes"  the file exactly as it sits on disk: the rule of every record written before.
#            A record that names no rule was written with it, and is checked with it.
HASH_RULES = ("lf", "bytes")
DEFAULT_RULE = "lf"


def content_bytes(data: bytes, rule: str = DEFAULT_RULE) -> bytes:
    """The bytes a digest is taken over, under `rule`."""
    if rule == "bytes":
        return data
    if rule == "lf":
        return data if b"\0" in data else data.replace(b"\r\n", b"\n")
    raise ValueError(f"unknown file hash rule {rule!r}; one of {HASH_RULES}")


def file_sha256(p: str | pathlib.Path, rule: str = DEFAULT_RULE) -> str | None:
    p = pathlib.Path(p)
    return hashlib.sha256(content_bytes(p.read_bytes(), rule)).hexdigest() if p.exists() else None


def files(rule: str = DEFAULT_RULE) -> dict[str, str | None]:
    return {rel: file_sha256(ROOT / rel, rule) for rel in REQUIRED_FILES}


def data_manifest() -> dict[str, Any]:
    """Digest of the raw-data manifest — one line standing in for 6.4 GB."""
    p = ROOT / "data" / "MANIFEST.yaml"
    if not p.exists():
        return {
            "present": False,
            "note": "raw data is carried separately; a git worktree will not have it",
        }
    text = p.read_text(encoding="utf-8")
    count = next(
        (l.split(":")[1].strip() for l in text.splitlines() if l.startswith("file_count:")), None
    )
    return {
        "present": True,
        "file_count": count,
        "sha256": hashlib.sha256(text.encode()).hexdigest()[:16],
    }


def tables(
    db: Any = None,
) -> dict[str, dict[str, Any]]:  # db: dt.db, or a stand-in with its text() and rows()
    """Row count and latest row per engine input table."""
    if db is None:
        from dt import db as _db

        db = _db
    out: dict[str, dict[str, Any]] = {}
    for t in ENGINE_TABLES:
        try:
            has_ts = (
                db.text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema=split_part(%s,'.',1) "
                    "AND table_name=split_part(%s,'.',2) AND column_name='ts'",
                    params=[t, t],
                )
                == "1"
            )
            expr = "max(ts)::text" if has_ts else "''"
            r = db.rows(f"SELECT count(*), {expr} FROM {t}")  # noqa: S608 (ENGINE_TABLES; expr is one of two fixed expressions)
            out[t] = {"rows": int(r[0][0]), "latest": r[0][1] or None}
        except SystemExit:
            out[t] = {"error": "unreadable"}
    return out


def collect(
    model_version: str = "v6_5", with_tables: bool = True, rule: str = DEFAULT_RULE
) -> dict[str, Any]:
    """The fingerprint. Under the "bytes" rule it is exactly what it was before IWA-136, so
    an old record compares with it; any other rule is named in it, and so in its digest."""
    from dt import config

    fp: dict[str, Any] = {
        "model": config.fingerprint(model_version),
        "files": files(rule),
        "data": data_manifest(),
    }
    if rule != "bytes":
        fp["file_hash_rule"] = rule
    if with_tables:
        fp["tables"] = tables()
    blob = json.dumps(fp, sort_keys=True, ensure_ascii=False)
    fp["digest"] = hashlib.sha256(blob.encode()).hexdigest()[:16]
    return fp
