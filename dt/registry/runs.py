"""Every run records its code, data and model version (IWA-75).

The project lead ruled on 2026-09-11 that estimation experiments are managed on
three versions, each traceable from a published number back to all three:

    code    the commit, whether the tree was dirty, and the diff if it was allowed
    model   the model version, the digest of conf/model, a hash of the run's
            parameters, and the parent run it challenges
    data    an exact content digest of every input the engine reads: its required
            files, the raw-data manifest, and its input tables, with the latest
            recorded load of each table

`lab_data.estimation_run.run_id` stays the published slot. Each registration of a
run appends one row to `lab_data.run_registration` and its inputs to
`lab_data.run_input` (db/migrate_019). Nothing here updates or deletes; the
database refuses it.

A registration is refused, and names what moved, when the inputs differ from the
previous registration of the same run or from its parent, unless the caller says
why. That is the difference between "the numbers moved and nobody knows why" and
"they moved because census_mesh_1km was reloaded, and here is who accepted that".

    from dt.registry import runs
    reg = runs.register("trial_0911_tepco", "TEPCO", "v6_5", params,
                        parent_run_id="stage2_pvaware_fy2024_tepco")
    runs.promote("TEPCO", "trial_0911_tepco", reason="...", decision_ref="IWA-nn")

    python -m dt trail stage2_pvaware_fy2024_tepco
    python -m dt trail key_numbers
"""

import hashlib
import io
import json
import pathlib
import subprocess
import sys
import types
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, cast

# The binding dt/db uses on its own routes: register() and promote() send their statements through psql -c, so they bind here.
from dt.db import bind

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXACT_MAX_ROWS = 2_000_000  # above this a table is recorded by row count only
# Tables whose coarse digest is taken over ONE fiscal year when the run names one. The estimation input is a view over every
# year loaded; digested whole, loading or holding any other year changes a FY2024 run's digest and registration refuses without
# accept_input_change. Scoped, only that year's rows count: their number, their latest timestamp and their latest ingestion.
FISCAL_YEAR_SCOPED = ("public_data.flow_estimation_input",)


# ── pure helpers ─────────────────────────────────────────────────────────────


def canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def data_digest(inputs: Iterable[Mapping[str, Any]]) -> str:
    """One digest for a set of inputs, independent of their order."""
    key = sorted((i["kind"], i["name"], i.get("digest"), i.get("rows")) for i in inputs)
    return "sha256:" + sha256_text(canonical_json(key))


def diff_inputs(old: Iterable[Mapping[str, Any]], new: Iterable[Mapping[str, Any]]) -> list[str]:
    """Names of inputs that were added, removed, or whose digest or row count moved."""
    o = {(i["kind"], i["name"]): (i.get("digest"), i.get("rows")) for i in old}
    n = {(i["kind"], i["name"]): (i.get("digest"), i.get("rows")) for i in new}
    out = []
    for k in sorted(set(o) | set(n)):
        if k not in o:
            out.append(f"{k[0]} {k[1]}: added")
        elif k not in n:
            out.append(f"{k[0]} {k[1]}: removed")
        elif o[k] != n[k]:
            out.append(f"{k[0]} {k[1]}: {o[k][0]} ({o[k][1]} rows) -> {n[k][0]} ({n[k][1]} rows)")
    return out


def check_code(code: Mapping[str, Any], allow_dirty: bool) -> str | None:
    """None if the code state may be registered, else the reason it may not."""
    if code["dirty"] and not allow_dirty:
        return (
            "the working tree has uncommitted changes. Commit them, or register with "
            "allow_dirty=True, which records the hash of the diff"
        )
    return None


# A file's digest names its hash rule (dt/registry/fingerprint.py, IWA-136): "sha256:" is
# the file as it sat on disk, in registrations before 2026-09-13; "sha256-lf:" is its
# committed form, the same on every host.
BYTES_PREFIX, LF_PREFIX = "sha256:", "sha256-lf:"


def _disk_digests(rel: str) -> tuple[str | None, str | None]:
    """(bytes digest, committed-form digest) of a file as it is now."""
    from dt.registry import fingerprint

    return fingerprint.file_sha256(ROOT / rel, "bytes"), fingerprint.file_sha256(ROOT / rel, "lf")


def bridge(
    old: Iterable[dict[str, Any]],
    new: Iterable[Mapping[str, Any]],
    disk: Callable[[str], tuple[str | None, str | None]] = _disk_digests,
) -> list[dict[str, Any]]:
    """`old` inputs, with each file digest taken under the old rule re-described under the
    new one, where both describe the file as it is now: its bytes are the ones `old`
    recorded, and its committed form is the one `new` recorded. Anything else is left as
    recorded, so a real change, or a digest taken on a checkout with other line endings,
    still shows."""
    now = {(i["kind"], i["name"]): i.get("digest") or "" for i in new}
    out: list[dict[str, Any]] = []
    for i in old:
        d, n = i.get("digest") or "", now.get((i["kind"], i["name"]), "")
        if i["kind"] == "file" and d.startswith(BYTES_PREFIX) and n.startswith(LF_PREFIX):
            b, lf = disk(i["name"])
            if (b, lf) == (d[len(BYTES_PREFIX) :], n[len(LF_PREFIX) :]):
                i = dict(i, digest=n)
        out.append(i)
    return out


def decide(
    inputs: list[dict[str, Any]],
    previous: Mapping[str, Any] | None,
    parent: Mapping[str, Any] | None,
    accept_input_change: str | None,
    disk: Callable[[str], tuple[str | None, str | None]] = _disk_digests,
) -> tuple[bool, dict[str, list[str]]]:
    """(ok, changes). `previous` and `parent` are earlier registrations with their inputs."""
    changes: dict[str, list[str]] = {}
    for label, ref in (("previous registration", previous), ("parent", parent)):
        if ref:
            d = diff_inputs(bridge(ref["inputs"], inputs, disk), inputs)
            if d:
                changes[f"{label} (reg {ref['reg_id']}, {ref['run_id']})"] = d
    return (not changes or bool(accept_input_change)), changes


# ── what the run is made of ──────────────────────────────────────────────────


def _git(*args: str) -> "subprocess.CompletedProcess[bytes]":
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)


def code_state() -> dict[str, Any]:
    head = _git("rev-parse", "HEAD").stdout.decode().strip() or None
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no").stdout.strip())
    diff = hashlib.sha256(_git("diff", "HEAD").stdout).hexdigest() if dirty else None
    in_repo = head is not None and _git("cat-file", "-t", head).returncode == 0
    return {"commit": head, "in_repo": in_repo, "dirty": dirty, "diff_sha256": diff}


def run_fiscal_year(
    params: Mapping[str, Any] | None, fiscal_year: int | str | None = None
) -> int | None:
    """The year a run is for: the one named, else the one in its parameters (`params["fiscal_year"]`, which the FY2024 persist writes), else None."""
    y = fiscal_year if fiscal_year is not None else (params or {}).get("fiscal_year")
    return None if y is None else int(y)


def collect_inputs(
    model_version: str, db: Any, fiscal_year: int | None = None
) -> list[dict[str, Any]]:
    """Every input the engine reads, with an exact digest where that is affordable.

    `fiscal_year`: the year the run is for. The tables in FISCAL_YEAR_SCOPED are then digested over that year only, with a digest that
    names the year ("coarse-fy:fy=2024,..."), so it can never equal a whole-view digest. None keeps the whole-view digest."""
    from dt import config
    from dt.registry import fingerprint

    inputs: list[dict[str, Any]] = []
    for rel, sha in fingerprint.files("lf").items():
        inputs.append({"kind": "file", "name": rel, "digest": f"{LF_PREFIX}{sha}" if sha else None})
    m = fingerprint.data_manifest()
    inputs.append(
        {
            "kind": "manifest",
            "name": "data/MANIFEST.yaml",
            "digest": f"sha256:{m['sha256']}" if m.get("present") else None,
            "rows": int(m["file_count"]) if m.get("file_count") else None,
        }
    )
    mf = config.fingerprint(model_version)
    inputs.append(
        {
            "kind": "model",
            "name": f"conf/model/{model_version}",
            "digest": f"sha256:{mf['model_sha256']}",
        }
    )
    # `t` is a name of fingerprint.ENGINE_TABLES, a fixed table of that module: it is the identifier of the statements below that carry
    # `noqa: S608`, and every value is bound.
    for t in fingerprint.ENGINE_TABLES:
        row: dict[str, Any] = {"kind": "table", "name": t, "digest": None}
        if fiscal_year is not None and t in FISCAL_YEAR_SCOPED:
            fy = int(fiscal_year)
            if db.text("SELECT to_regclass(%s) IS NOT NULL", params=[t]) == "t":
                r = db.rows(
                    f"SELECT count(*), max(ts)::text, max(ingested_at)::text FROM {t} WHERE fiscal_year = %s",  # noqa: S608 (ENGINE_TABLES)
                    params=[fy],
                )[0]
                row["rows"], row["latest"], row["loaded_at"] = int(r[0]), r[1] or None, r[2] or None
                row["digest"] = (
                    f"coarse-fy:fy={fy},rows={row['rows']},latest={row['latest']},ingested={row['loaded_at']}"
                )
            inputs.append(row)
            continue
        if db.text("SELECT to_regclass(%s) IS NOT NULL", params=[t]) == "t":
            n = int(db.text(f"SELECT count(*) FROM {t}"))  # noqa: S608 (ENGINE_TABLES)
            row["rows"] = n
            last = _latest_load(t, db)
            if last:
                row["source_id"], row["loaded_at"] = last
            if n <= EXACT_MAX_ROWS:
                md5 = db.text(
                    f"SELECT md5(coalesce(string_agg(x::text, E'\\n' ORDER BY x::text), '')) FROM {t} x"  # noqa: S608 (ENGINE_TABLES)
                )
                row["digest"] = f"md5:{md5}"
            else:
                # Too large to hash per run (public_data.flow_estimation_input is a
                # 94-million-row view). Row count, the latest timestamp and the latest
                # load of the tables beneath it still move when a source is reloaded.
                has_ts = (
                    db.text(
                        """SELECT count(*) FROM information_schema.columns
                                     WHERE table_schema = %s
                                       AND table_name = %s AND column_name = 'ts'""",
                        params=t.split(".", 1),
                    )
                    == "1"
                )
                row["latest"] = (
                    db.text(f"SELECT max(ts)::text FROM {t}")  # noqa: S608 (ENGINE_TABLES)
                    if has_ts
                    else None
                )
                loads = [x for x in (_latest_load(b, db) for b in _base_tables(t, db)) if x]
                loaded = max((x[1] for x in loads), default=None)
                row["digest"] = f"coarse:rows={n},latest={row['latest']},loaded={loaded}"
        inputs.append(row)
    return inputs


def _latest_load(table: str, db: Any) -> tuple[str, str] | None:
    """(source_id, loaded_at) of the latest successful ingestion into a table, or None.

    Read from lab_data.latest_ingestion (db/migrate_023), a view over
    metadata.raw_ingestion with only these columns, so the estimation role can
    register a run without the metadata schema (IWA-79).
    """
    s, t = table.split(".", 1)
    r = db.rows(
        """SELECT source_id, loaded_at::text FROM lab_data.latest_ingestion
                    WHERE target_schema = %s AND target_table = %s
                    ORDER BY loaded_at DESC, source_id LIMIT 1""",
        params=[s, t],
    )
    return (r[0][0], r[0][1]) if r else None


def _base_tables(relation: str, db: Any) -> list[str]:
    """The tables a view reads; a table is its own base."""
    r = db.rows(
        """SELECT DISTINCT n.nspname || '.' || c.relname
                    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid
                    JOIN pg_class c ON c.oid = d.refobjid JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE w.ev_class = %s::regclass AND c.oid <> w.ev_class
                      AND c.relkind IN ('r', 'p') ORDER BY 1""",
        params=[relation],
    )
    return [x[0] for x in r] or [relation]


# ── the registry ─────────────────────────────────────────────────────────────


def _db() -> types.ModuleType:
    from dt import db

    return db


def present(db: Any = None) -> bool:  # db: dt.db, or a stand-in with its text(), rows() and psql()
    db = db or _db()
    return db.text("SELECT to_regclass('lab_data.run_registration') IS NOT NULL") == "t"


# The rows of lab_data.champion that are current. A consumer that selects an area's estimate by champion writes `run_id IN CHAMPION_RUNS` (or asks champion_of) instead of a
# literal run id; it also calls champions() once at its start, because a select by champion over an empty table returns no rows and a silent empty result is a shrunken one.
CHAMPION_RUNS = "(SELECT run_id FROM lab_data.champion WHERE retired_at IS NULL)"


def champions(regions: Sequence[str] | None = None, db: Any = None) -> dict[str, str]:
    """{area: run_id} of the current champions. Stops, naming them, when the registry is absent or any area in `regions` (default: conf/run/fy2024.yaml) has none or two."""
    db = db or _db()
    if regions is None:
        import yaml

        regions = yaml.safe_load(
            (ROOT / "conf" / "run" / "fy2024.yaml").read_text(encoding="utf-8")
        )["regions"]
    if not present(db):
        sys.exit(
            "[runs] lab_data.champion does not exist (migrate_019 is not applied); no consumer can select by champion."
        )
    rows = [
        l.split("|")
        for l in db.text(
            "SELECT utility || '|' || run_id FROM lab_data.champion WHERE retired_at IS NULL ORDER BY 1"
        ).splitlines()
        if l.strip()
    ]
    out: dict[str, list[str]] = {}
    for u, r in rows:
        out.setdefault(u, []).append(r)
    bad = [u for u in regions if len(out.get(u, [])) != 1]
    if bad:
        sys.exit(
            "[runs] no single current champion for: "
            + ", ".join(f"{u} ({len(out.get(u, []))})" for u in bad)
            + ". A consumer that selects by champion would read nothing for them."
        )
    return {u: out[u][0] for u in regions}


def champion_of(utility: str, db: Any = None) -> str:
    """The run id of one area's current champion; stops when there is not exactly one."""
    return champions([utility], db)[utility]


def latest(run_id: str | None, db: Any = None) -> dict[str, Any] | None:
    """The latest registration of a run, with its inputs, or None."""
    db = db or _db()
    if not run_id or not present(db):
        return None
    r = db.text(
        """SELECT row_to_json(r) FROM (
                      SELECT * FROM lab_data.run_registration WHERE run_id = %s
                      ORDER BY reg_id DESC LIMIT 1) r""",
        params=[run_id],
    )
    if not r:
        return None
    reg = json.loads(r)
    ins = db.text(
        """SELECT coalesce(json_agg(i ORDER BY kind, name), '[]') FROM lab_data.run_input i
                      WHERE reg_id = %s""",
        params=[reg["reg_id"]],
    )
    reg["inputs"] = json.loads(ins)
    return reg


def register(
    run_id: str,
    utility: str,
    model_version: str,
    params: Mapping[str, Any],
    parent_run_id: str | None = None,
    allow_dirty: bool = False,
    accept_input_change: str | None = None,
    db: Any = None,
    fiscal_year: int | None = None,
) -> int:
    """Append a registration of this run and return its reg_id, or stop and say why.
    `fiscal_year` scopes the estimation-input digest to that year (see collect_inputs); not named, the run's own `params["fiscal_year"]` is used."""
    from dt import config
    from dt.registry import derived

    db = db or _db()
    if not present(db):
        sys.exit(
            "[runs] lab_data.run_registration does not exist: db/migrate_019 is not applied here."
        )
    code = code_state()
    why = check_code(code, allow_dirty)
    if why:
        sys.exit(f"[runs] not registering {run_id}: {why}.")
    inputs = collect_inputs(model_version, db, run_fiscal_year(params, fiscal_year))
    previous, parent = latest(run_id, db), latest(parent_run_id, db)
    if parent_run_id and parent is None:
        sys.exit(f"[runs] parent {parent_run_id} has no registration; register it first.")
    ok, changes = decide(inputs, previous, parent, accept_input_change)
    if not ok:
        lines = [f"[runs] not registering {run_id}: its inputs differ from"]
        for label, names in changes.items():
            lines.append(f"  the {label}:")
            lines += [f"    {n}" for n in names]
        lines.append(
            "  If this is intended, register with accept_input_change='<why>', which is recorded."
        )
        sys.exit("\n".join(lines))
    mf = config.fingerprint(model_version)
    reg_cols = dict(
        run_id=run_id,
        utility=utility,
        code_commit=code["commit"],
        code_in_repo=code["in_repo"],
        code_dirty=code["dirty"],
        code_diff_sha256=code["diff_sha256"],
        model_version=model_version,
        model_sha256=mf["model_sha256"],
        params_sha256=sha256_text(canonical_json(params)),
        params=canonical_json(params),
        parent_run_id=parent_run_id,
        parent_reg_id=parent["reg_id"] if parent else None,
        data_digest=data_digest(inputs),
        input_change=accept_input_change if changes else None,
        derived=canonical_json(derived.values(model_version)),
    )
    sql, values = registration_sql(reg_cols, inputs)
    p = db.psql(
        ["-q", "-tA", "-v", "ON_ERROR_STOP=1", "-c", bind(sql, values)],
        strict=True,
        capture_output=True,
    )
    return int(p.stdout.decode().strip())


# The columns of lab_data.run_registration that are jsonb: their value is bound as canonical JSON text and cast.
JSONB_COLUMNS = ("params", "derived")
INPUT_COLUMNS = ("kind", "name", "digest", "rows", "latest", "source_id", "loaded_at")


def registration_sql(
    reg_cols: Mapping[str, Any], inputs: Sequence[Mapping[str, Any]]
) -> tuple[str, list[Any]]:
    """(statement, values) of one registration and its inputs: every value is a `%s` placeholder, bound by dt.db.bind.

    The column names are the keys of `reg_cols`, which register() writes in code, and INPUT_COLUMNS; nothing from a caller
    reaches the statement's text but placeholders, one row of them per input."""
    cols = ", ".join(reg_cols)
    marks = ", ".join("%s::jsonb" if c in JSONB_COLUMNS else "%s" for c in reg_cols)
    rows = ", ".join(["(" + ", ".join(["%s"] * len(INPUT_COLUMNS)) + ")"] * len(inputs))
    sql = (
        f"WITH r AS (INSERT INTO lab_data.run_registration ({cols}) "  # noqa: S608 (columns of register(); placeholders only)
        f"VALUES ({marks}) RETURNING reg_id), "
        f"i AS (INSERT INTO lab_data.run_input (reg_id, kind, name, digest, rows, latest, source_id, loaded_at) "
        f"SELECT r.reg_id, v.kind, v.name, v.digest, v.rows::bigint, v.latest, v.source_id, v.loaded_at::timestamptz "
        f"FROM r, (VALUES {rows}) AS v(kind, name, digest, rows, latest, source_id, loaded_at) RETURNING 1) "
        f"SELECT reg_id FROM r, (SELECT count(*) FROM i) n;"
    )
    values = list(reg_cols.values()) + [i.get(k) for i in inputs for k in INPUT_COLUMNS]
    return sql, values


def promote(
    utility: str, run_id: str, reason: str, decision_ref: str | None = None, db: Any = None
) -> int:
    """Make this run's latest registration the area's champion. The only way one changes."""
    db = db or _db()
    reg = latest(run_id, db)
    if reg is None:
        sys.exit(f"[runs] {run_id} has no registration; only a registered run can be champion.")
    sql = bind(PROMOTE_SQL, [utility, utility, run_id, reg["reg_id"], reason, decision_ref])
    db.psql(["-q", "-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)
    return reg["reg_id"]


# promote(): retire the area's champion and insert the new one, in one transaction (psql -c runs it as one).
PROMOTE_SQL = (
    "BEGIN; UPDATE lab_data.champion SET retired_at = now() "
    "WHERE utility = %s AND retired_at IS NULL; "
    "INSERT INTO lab_data.champion (utility, run_id, reg_id, reason, decision_ref) "
    "VALUES (%s, %s, %s, %s, %s); COMMIT;"
)


# ── the trail ────────────────────────────────────────────────────────────────


def trail_run(run_id: str, db: Any = None) -> list[str]:
    """Lines describing one run's code, model and data, or exactly what is missing."""
    db = db or _db()
    out = [f"run {run_id}"]
    er = db.text(
        """SELECT row_to_json(e) FROM (SELECT utility, git_commit, engine, created_at::text,
                       is_published FROM lab_data.estimation_run WHERE run_id = %s) e""",
        params=[run_id],
    )
    er = json.loads(er) if er else None
    if er:
        out.append(
            f"  slot     {er['utility']}, created {er['created_at']}, engine {er['engine']}, "
            f"published {er['is_published']}"
        )
    else:
        out.append("  slot     not in lab_data.estimation_run")
    reg = latest(run_id, db)
    missing = []
    if reg:
        c = reg
        out.append(
            f"  code     {c['code_commit']} ({'in this repository' if c['code_in_repo'] else 'NOT in this repository'})"
            + (
                f", dirty, diff sha256 {c['code_diff_sha256'][:16]}"
                if c["code_dirty"]
                else ", dirty state not known (a retroactive registration)"
                if (c.get("derived") or {}).get("code_dirty_known") is False
                else ", clean"
            )
        )
        out.append(
            f"  model    {c['model_version']}, conf digest {c['model_sha256']}, params {c['params_sha256'][:16]}"
            + (
                f", parent {c['parent_run_id']} (reg {c['parent_reg_id']})"
                if c["parent_run_id"]
                else ", no parent"
            )
        )
        out.append(
            f"  data     {c['data_digest'][:23]} over {len(c['inputs'])} inputs"
            + (f"; inputs changed on purpose: {c['input_change']}" if c["input_change"] else "")
        )
        for i in c["inputs"]:
            if i["digest"] is None:
                missing.append(f"input {i['kind']} {i['name']} was absent when registered")
        champ = db.text(
            """SELECT coalesce(json_agg(c), '[]') FROM lab_data.champion c
                            WHERE utility = %s AND retired_at IS NULL""",
            params=[reg["utility"]],
        )
        champ = json.loads(champ)
        if champ:
            ch = champ[0]
            if ch["run_id"] == run_id:
                out.append(
                    f"  champion of {reg['utility']} since {ch['promoted_at']} ({ch['reason']})"
                )
            else:
                cref = latest(ch["run_id"], db)
                d = (
                    diff_inputs(bridge(cref["inputs"], reg["inputs"]), reg["inputs"])
                    if cref
                    else []
                )
                out.append(
                    f"  challenges {ch['run_id']} (champion of {reg['utility']}); "
                    f"inputs differing: {len(d)}"
                )
                out += [f"    {x}" for x in d[:10]]
        if reg["derived"]:
            out.append(
                "  derived  " + ", ".join(f"{k}={v}" for k, v in sorted(reg["derived"].items()))
            )
    else:
        if not present(db):
            missing.append("the registration log does not exist here (db/migrate_019 not applied)")
        missing.append(
            "no registration: data inputs, model version and parameter hash are not recorded"
        )
        commit = er["git_commit"] if er else None
        if not commit:
            missing.append("no git commit recorded on the slot")
        else:
            ok = _git("cat-file", "-t", commit).returncode == 0
            out.append(
                f"  code     {commit} ({'in this repository' if ok else 'NOT in this repository'}), "
                f"from the slot, not from a registration; dirty state unknown"
            )
            if not ok:
                missing.append(f"commit {commit} is not in this repository")
        rj = ROOT / "artifacts" / "runs" / f"{run_id}.reproduce.json"
        if rj.exists():
            doc = json.loads(rj.read_text(encoding="utf-8"))
            rcommit = doc.get("code", {}).get("git_commit")
            out.append(
                f"  partial  {rj.relative_to(ROOT).as_posix()}: code {rcommit}, "
                f"inputs digest {doc.get('inputs', {}).get('digest')}; "
                f"`python -m dt reproduce --check` compares it with now"
            )
            if (
                commit
                and rcommit
                and not (commit.startswith(rcommit) or rcommit.startswith(commit))
            ):
                missing.append(
                    f"{rj.name} was written at {rcommit}, not at the slot's commit {commit}, "
                    f"so it does not describe the code that produced this run"
                )
    if missing:
        out.append("  missing:")
        out += [f"    - {m}" for m in missing]
    return out


def trail(target: str, db: Any = None) -> list[str]:
    """A run id, or `key_numbers` for the runs behind the published figures."""
    if target == "key_numbers" or target.startswith("key_numbers."):
        kn = json.loads((ROOT / "docs" / "key_numbers.json").read_text(encoding="utf-8"))
        prov = kn.get("_provenance", {})
        out = [
            f"docs/key_numbers.json (generated {prov.get('generated')}) <- {prov.get('ssot_table')}, "
            f"{prov.get('ssot_run_count')} runs"
        ]
        for rid in prov.get("ssot_run_ids", []):
            out += trail_run(rid, db)
        return out
    return trail_run(target, db)


def main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="dt trail")
    ap.add_argument("target", help="a run id, or key_numbers")
    a = ap.parse_args(argv)
    cast(io.TextIOWrapper, sys.stdout).reconfigure(encoding="utf-8")
    print("\n".join(trail(a.target)))
    return 0
