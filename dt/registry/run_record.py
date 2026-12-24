"""What a run's rows contain, recorded when persist writes them (migrate_056, 2026-11-23).

the generator's `--check` used to count stations, runs and the source mix by scanning lab_data.estimated_demand (about 55 million rows, about 50 s of its 56 s in CI). Those are
properties of a run's rows and known the moment persist writes them, so persist records them on lab_data.estimation_run.persist_record in the transaction that
writes the rows, and the generator's `--check` reads the record (discipline 5: computed and recorded, never configured). The full recomputation from the rows is `compare`, run in the
full tier (the state contracts' rule: not a pull request in CI), where it must equal the record.

Record: {"fiscal_year": 2024, "stations": N, "rows": N, "by_src": {"<src>": [["<utility>", "<station_id>"], ...]}, "recorded_by": "..."}.
The lists are kept so that the register bridge (the 5,968 headline) joins them to validation.station_key_map live, which a stored bridged count could not.
Nothing here is an estimate value, a measured flow or an examiner statistic: it counts the rows of the estimate that was written.

Pure functions and reads only: this module writes nothing (the write is persist's, in its own transaction)."""

import json
from collections.abc import Iterable, Mapping
from typing import Any

from dt.db import bind

TABLE = "lab_data.estimated_demand"
REFRESH_HINT = "re-run pipelines/persist_stage2_fy2024.py for the area (it writes the record with the rows), or apply db/migrate_056 for the first backfill"


def published_run_pattern(fiscal_year: int) -> str:
    """The LIKE pattern of a fiscal year's published runs (stage2_pvaware_fy<Y>_<area>): the one place the run-id shape of a year is written."""
    return f"stage2_pvaware_fy{int(fiscal_year)}_%"


def load_sql(fiscal_year: int) -> str:
    """Every run of the year's rows, its record: the one query the generator's `--check` makes."""
    return bind(
        "SELECT coalesce(json_object_agg(run_id, persist_record), '{}'::json) FROM lab_data.estimation_run "
        "WHERE persist_record IS NOT NULL AND (persist_record->>'fiscal_year')::int = %s",
        [int(fiscal_year)],
    )


def fresh_sql(fiscal_year: int) -> str:
    """The recomputation: the grouping the generator's `--check`'s old queries used (one group per run, utility and station; max(src); one count per row)."""
    return bind(
        "SELECT coalesce(json_agg(json_build_object('run_id', run_id, 'utility', utility, 'station_id', station_id, 'src', src, 'n', n)), '[]'::json) "  # noqa: S608 (TABLE, this module's constant)
        f"FROM (SELECT run_id, utility, station_id, coalesce(max(src), '') AS src, count(*) AS n FROM {TABLE}"
        " WHERE fiscal_year = %s GROUP BY run_id, utility, station_id) t",
        [int(fiscal_year)],
    )


def build(
    stations: Iterable[object],
    src: Iterable[object],
    rows_per_station: int,
    utility: str,
    recorded_by: str = "persist",
    fiscal_year: int = 2024,
) -> dict[str, Any]:
    """The record of one run, from what persist holds in memory: station ids, the source layer of each, the hours each has, the utility, the year (persist's is FY2024)."""
    by_src: dict[str, list[list[str]]] = {}
    for sid, s in zip(stations, src, strict=False):
        by_src.setdefault(str(s), []).append([utility, str(sid)])
    for k in by_src:
        by_src[k].sort()
    n = sum(len(v) for v in by_src.values())
    return {
        "fiscal_year": int(fiscal_year),
        "stations": n,
        "rows": n * int(rows_per_station),
        "by_src": dict(sorted(by_src.items())),
        "recorded_by": recorded_by,
    }


def canonical(rec: Mapping[str, Any]) -> dict[str, Any]:
    """The comparable part of a record: counts and the sorted station lists (not who wrote it, not the order the database sorted them in)."""
    return {
        "fiscal_year": int(rec["fiscal_year"]),
        "stations": int(rec["stations"]),
        "rows": int(rec["rows"]),
        "by_src": {
            k: sorted([str(a), str(b)] for a, b in v) for k, v in sorted(rec["by_src"].items())
        },
    }


def from_groups(groups: Iterable[Mapping[str, Any]], fiscal_year: int) -> dict[str, dict[str, Any]]:
    """Records computed from the year's rows' groups ([{run_id, utility, station_id, src, n}, ...]), run by run, in the shape persist writes."""
    per: dict[str, dict[str, Any]] = {}
    for g in groups:
        r = per.setdefault(g["run_id"], {"rows": 0, "by_src": {}})
        r["rows"] += int(g["n"])
        r["by_src"].setdefault(g["src"], []).append([g["utility"], g["station_id"]])
    return {
        rid: canonical(
            {
                "fiscal_year": int(fiscal_year),
                "stations": sum(len(v) for v in r["by_src"].values()),
                "rows": r["rows"],
                "by_src": r["by_src"],
            }
        )
        for rid, r in per.items()
    }


def _query_json(db: Any, sql: str) -> Any:  # db: dt.db, or a stand-in with its psql()
    p = db.psql(
        ["-tA", "-c", sql], options="-c max_parallel_workers_per_gather=0", capture_output=True
    )
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:300])
    return json.loads(p.stdout.decode("utf-8", "replace").strip() or "null")


def load(db: Any, fiscal_year: int) -> dict[str, Any]:
    """{run_id: record} for every run of the year that has a record. Read-only; empty when nothing is recorded."""
    return _query_json(db, load_sql(fiscal_year)) or {}


def fresh(db: Any, fiscal_year: int) -> dict[str, dict[str, Any]]:
    """{run_id: canonical record} computed now from the year's rows themselves. The scan the generator's `--check` no longer makes in a pull request."""
    return from_groups(_query_json(db, fresh_sql(fiscal_year)) or [], fiscal_year)


def summarise(
    records: Mapping[str, Any],
) -> tuple[int, dict[str, int], list[str], list[tuple[str, str]]]:
    """What the generator's `--check` publishes, from the records: (n_estimated, srcs, run_ids, station_pairs).

    n_estimated counts distinct (utility, station); srcs the stations by source layer, one layer per station (the largest value, as max(src) was);
    run_ids the runs; station_pairs the distinct (utility, station_id) for the register bridge."""
    layer: dict[tuple[str, str], str] = {}
    for rid in records:
        for s, ids in records[rid]["by_src"].items():
            for u, sid in ids:
                k = (u, sid)
                layer[k] = max(layer[k], s) if k in layer else s
    srcs: dict[str, int] = {}
    for s in layer.values():
        srcs[s] = srcs.get(s, 0) + 1
    return len(layer), srcs, sorted(records), sorted(layer)


def register_bridge(
    rows: Iterable[list[str]],
) -> tuple[int, list[tuple[str, ...]]]:
    """(n_covered, published_pairs) from the rows of the generator's `--check`'s register bridge (dt/publish/gen_key_numbers.py), each
    [published 't' or 'f', utility, engine id, register id, name, capacity]: the records' stations joined to the register, one row per distinct
    (published, utility, engine id) and register station.

    n_covered: the distinct register stations over every recorded run, keyed utility:register id as count(DISTINCT sm.utility||':'||sm.station_id) keyed them.
    published_pairs: (utility, engine id, register id, name, capacity) of the runs the flag marks published, each field stripped and the list sorted,
    as dt/validate/tier_notes.py's rows() gives its own bridge; the input of tier_notes.tier_counts. A published row of another shape stops, as rows() does."""
    rows = list(rows)
    covered = {f"{r[1]}:{r[3]}" for r in rows}
    published = []
    for r in rows:
        if r[0] != "t":
            continue
        if len(r) != 6:
            raise SystemExit(f"unexpected row shape {r!r} in the register bridge")
        published.append(tuple(x.strip() for x in r[1:]))
    return len(covered), sorted(published)


def problem(records: Mapping[str, Any], fiscal_year: int) -> str | None:
    """Why the record cannot be used, or None: nothing recorded at all for the year."""
    if not records:
        return f"lab_data.estimation_run.persist_record holds no record for fiscal year {int(fiscal_year)}; {REFRESH_HINT}"
    return None


def compare(db: Any, fiscal_year: int) -> str | None:
    """None when every recorded run equals a fresh count of its rows, both ways (a run in the rows without a record, a record without rows), else why.

    The full recomputation (about 50 s); the full tier and a developer's run make it, a pull request does not."""
    rec = {rid: canonical(r) for rid, r in load(db, fiscal_year).items()}
    new = fresh(db, fiscal_year)
    out = []
    for rid in sorted(set(rec) | set(new)):
        if rid not in new:
            out.append(f"{rid}: a record but no rows")
        elif rid not in rec:
            out.append(f"{rid}: rows but no record")
        elif rec[rid] != new[rid]:
            a, b = rec[rid], new[rid]
            out.append(
                f"{rid}: record {a['stations']} stations / {a['rows']} rows, rows say {b['stations']} / {b['rows']}"
                + ("" if a["by_src"] == b["by_src"] else " (source mix or station list differs)")
            )
    if not out:
        return None
    return (
        "the stored persist_record differs from the rows: " + "; ".join(out) + f"; {REFRESH_HINT}"
    )
