"""The check-result table: what a check says, as one row that is appended and never changed (metadata.check_result in pgdt_pub, migrate_pub_011).

A producer (the freshness rows, the publication-integrity checks, the pipeline's hand-back, later the contracts, dbt tests and probes) builds rows with `result()`, writes them as JSON lines (`dumps`), and
db/pub/load_check_results.py appends them to the table. The monitoring page and the data catalogue read the table through GET /v1/checks and compute nothing themselves.
A producer writes every row, then exits 1 if any row it wrote is `fail` (`exit_code()`), so its run turns red and the run's alert opens the incident; `warn`, `skipped`
and `pass` exit 0, as dbt treats a `warn` (a data-quality circuit breaker; decisions 0076, 0077).

The columns, and the rules a row must keep (the table's CHECK constraints say the same, so a row accepted here is accepted there):

    result_id     a uuid made when the row is made; loading the same file twice adds nothing (ON CONFLICT DO NOTHING)
    checked_at    when the check ran, UTC
    check_id      what was checked ("freshness.loaded_vs_published", "restore.migrations_and_privileges", "C32")
    subject       the dataset id (decision 0049; docs/GLOSSARY.md): the dataset the check is about. Monitoring and the catalogue key their rows on it.
    column_name   the column the check is about, when it is about one (OpenLineage DataQualityAssertions `column`)
    scope         facets of the subject, such as {"area": "KYUSHU", "fy": 2024}: area and year are never part of the subject string
    source        what produced the row: dbt (a dbt test) | contract | freshness | restore | probe (a service-level measurement)
    status        pass | fail | warn | skipped (dbt run_results: error is fail)
    audience      member | internal (default internal); the member route serves only member rows. A row whose check_id lies under a family that dt/core/disclosure_rules.py
                  holds back from members (KEY_NUMBERS_HELD_BACK, such as `freshness`) is internal; a member row of such a family is refused here, before any loader sends it.
    reads_restricted  true when the check reads the validation schema. Such a row carries a status ONLY: measured, threshold and detail are None and the audience is
                  internal, so no figure derived from truth ever lands in the publication database (V10).
    measured, threshold, detail   short text for the figure, its limit and a sentence (detail is dbt's `message`)
    failures      the count of failing rows a dbt test reports, when it reports one
    run_id        the build or run the check judged, when it judged one
    producer      the script and commit that wrote the row; a role or a script, never a person's name
    duration_ms   how long the check took, when known

What is expected (`expected()`, served beside the rows by GET /v1/checks): each check a producer writes on every run (`producers()`), and its expected interval, the time
between two runs of that producer, derived from where the run is scheduled: the enabled task of conf/deploy/host_tasks.yaml whose action runs the producer
(a script, or a callable named as pgdt_pins.task takes it) with --results-jsonl, or the Airflow DAG under orchestration/dags whose code runs it so (its `schedule`, read from the file as text, never by importing it),
or the systemd timer file under conf/deploy/systemd whose service runs it so (its OnCalendar= lines; decision 0079). Nothing
here types an interval. A check whose producer no declaration runs has an unknown interval (null): the page can show when it last ran, never that it is stale. A check with
an interval and no row is unknown; one whose newest row is older than its interval is stale. The table holds no interval column.
The period of each Healthchecks check of infra/terraform/healthchecks is read from the same declarations (`ping_schedule()`), by the check the task, timer or DAG pings.
"""

import ast
import datetime
import json
import pathlib
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from dt.core import disclosure_rules

STATUSES = ("pass", "fail", "warn", "skipped")
AUDIENCES = ("member", "internal")
COLUMNS = (
    "result_id",
    "checked_at",
    "check_id",
    "subject",
    "column_name",
    "scope",
    "source",
    "status",
    "audience",
    "reads_restricted",
    "measured",
    "threshold",
    "detail",
    "failures",
    "run_id",
    "producer",
    "duration_ms",
)
SOURCES = ("dbt", "contract", "freshness", "restore", "probe")
CHECK_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
SUBJECT = re.compile(r"^[a-z0-9_.-]{1,80}$")
PRODUCER = re.compile(r"^[A-Za-z0-9_.:@/ -]{1,120}$")
MAX_TEXT = 500

Row = dict[str, Any]


def problems(row: Mapping[str, Any]) -> list[str]:
    """Every rule the row breaks, as sentences; empty when it is a row the table accepts."""
    out: list[str] = []
    unknown = set(row) - set(COLUMNS)
    missing = {
        "result_id",
        "checked_at",
        "check_id",
        "subject",
        "source",
        "status",
        "audience",
        "reads_restricted",
        "producer",
    } - set(row)
    if unknown:
        out.append(f"unknown column(s): {sorted(unknown)}")
    if missing:
        out.append(f"missing column(s): {sorted(missing)}")
    if out:
        return out
    if not CHECK_ID.match(str(row["check_id"])):
        out.append(f"check_id {row['check_id']!r} is not 1 to 80 of letters, digits and . _ : -")
    if not SUBJECT.match(str(row["subject"])):
        out.append(
            f"subject {row['subject']!r} is not a dataset id (1 to 80 of lower-case letters, digits and . _ -)"
        )
    if row["source"] not in SOURCES:
        out.append(f"source {row['source']!r} is not one of {SOURCES}")
    column = row.get("column_name")
    if column is not None and not (isinstance(column, str) and 1 <= len(column) <= 80):
        out.append("column_name must be text of 1 to 80 characters")
    failures = row.get("failures")
    if failures is not None and (
        not isinstance(failures, int) or isinstance(failures, bool) or failures < 0
    ):
        out.append("failures must be a whole number of at least 0")
    if row["status"] not in STATUSES:
        out.append(f"status {row['status']!r} is not one of {STATUSES}")
    if row["audience"] not in AUDIENCES:
        out.append(f"audience {row['audience']!r} is not one of {AUDIENCES}")
    if row["audience"] == "member" and disclosure_rules.key_number_held_back(str(row["check_id"])):
        out.append(
            f"check_id {row['check_id']!r} is of a family dt/core/disclosure_rules.py holds back from members (KEY_NUMBERS_HELD_BACK): its audience is internal"
        )
    if not isinstance(row["reads_restricted"], bool):
        out.append("reads_restricted must be true or false")
    scope = row.get("scope", {})
    if not isinstance(scope, dict):
        out.append("scope must be an object")
    if not PRODUCER.match(str(row["producer"])):
        out.append(f"producer {row['producer']!r} is not a script or role name")
    try:
        uuid.UUID(str(row["result_id"]))
    except ValueError:
        out.append(f"result_id {row['result_id']!r} is not a uuid")
    for name in ("measured", "threshold", "detail"):
        value = row.get(name)
        if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
            out.append(f"{name} must be text of at most {MAX_TEXT} characters")
    duration = row.get("duration_ms")
    if duration is not None and (
        not isinstance(duration, int) or isinstance(duration, bool) or duration < 0
    ):
        out.append("duration_ms must be a whole number of at least 0")
    if row["reads_restricted"] is True:
        if any(
            row.get(name) is not None for name in ("measured", "threshold", "detail", "failures")
        ):
            out.append(
                "a check that reads the validation schema carries a status only: measured, threshold, detail and failures must be empty"
            )
        if row["audience"] != "internal":
            out.append("a check that reads the validation schema is internal only")
    return out


def result(
    check_id: str,
    subject: str,
    status: str,
    producer: str,
    source: str,
    *,
    column_name: str | None = None,
    scope: Mapping[str, Any] | None = None,
    audience: str = "internal",
    reads_restricted: bool = False,
    measured: str | None = None,
    threshold: str | None = None,
    detail: str | None = None,
    failures: int | None = None,
    run_id: str | None = None,
    duration_ms: int | None = None,
    checked_at: datetime.datetime | None = None,
) -> Row:
    """One validated row. Raises ValueError, naming every broken rule, rather than building a row the table would refuse."""
    when = checked_at or datetime.datetime.now(datetime.UTC)
    row: Row = {
        "result_id": str(uuid.uuid4()),
        "checked_at": when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "check_id": check_id,
        "subject": subject,
        "column_name": column_name,
        "scope": dict(scope or {}),
        "source": source,
        "status": status,
        "audience": audience,
        "reads_restricted": reads_restricted,
        "measured": measured,
        "threshold": threshold,
        "detail": detail,
        "failures": failures,
        "run_id": run_id,
        "producer": producer,
        "duration_ms": duration_ms,
    }
    bad = problems(row)
    if bad:
        raise ValueError("; ".join(bad))
    return row


def dumps(rows: Iterable[Mapping[str, Any]]) -> str:
    """JSON lines, one row per line, columns in COLUMNS order, every row checked first."""
    lines = []
    for row in rows:
        bad = problems(row)
        if bad:
            raise ValueError("; ".join(bad))
        lines.append(
            json.dumps({c: row.get(c) for c in COLUMNS}, ensure_ascii=False, sort_keys=False)
        )
    return "".join(line + "\n" for line in lines)


def exit_code(rows: Iterable[Mapping[str, Any]]) -> int:
    """The producer's exit code once its rows are written: 1 when any row's status is `fail`, else 0 (the module's docstring)."""
    return 1 if any(row.get("status") == "fail" for row in rows) else 0


def loads(text: str) -> list[Row]:
    """The rows of a JSON lines file, each checked; a bad line raises ValueError with its number."""
    rows: list[Row] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise ValueError(f"line {number}: not JSON ({e.msg})") from e
        if not isinstance(row, dict):
            raise ValueError(f"line {number}: not an object")
        bad = problems(row)
        if bad:
            raise ValueError(f"line {number}: " + "; ".join(bad))
        rows.append({c: row.get(c) for c in COLUMNS})
    return rows


# Freshness: the five integers per utility that dt/publish/freshness_rows.py states, as check-result rows.
FRESHNESS_SUBJECT = "flow_measured"
FRESHNESS_CHECK = "freshness.loaded_vs_published"
FRESHNESS_STATUS = {0: "skipped", 1: "pass", 2: "pass", 3: "warn", 4: "fail"}
FRESHNESS_WORDS = {
    0: "no honest comparison exists (a record is missing)",
    1: "loaded and published agree",
    2: "the utility has published a year the project has not loaded yet",
    3: "the latest loaded year is not whole, or two or more published years are not loaded",
    4: "there is no whole FY2024 flow, which the estimate is of",
}


def freshness_measured(loaded: int | None, published: int | None) -> str:
    """The measured text of a freshness row. A year with no record (None) is named in words, never written as FYNone: the view was not read or holds no row for the
    utility (no loaded year), or the hand-kept record lists no published year (no published year). Either is the "a record is missing" of outcome 0, or the missing
    FY2024 flow of outcome 4, so the measured text and the detail say the same. Each text has its copy row in docs/product/copy/workbench.md."""
    if loaded is None and published is None:
        return "no loaded year and no published year on record"
    if loaded is None:
        return f"no loaded year on record, published through FY{published}"
    if published is None:
        return f"loaded through FY{loaded}, no published year on record"
    return f"loaded through FY{loaded}, published through FY{published}"


def freshness_audience() -> str:
    """The audience of the freshness rows: internal while dt/core/disclosure_rules.py holds `freshness` back from members, member once the hold is lifted."""
    return "internal" if disclosure_rules.key_number_held_back(FRESHNESS_CHECK) else "member"


def freshness_results(
    rows: Mapping[str, Mapping[str, int]], producer: str, run_id: str | None = None
) -> list[Row]:
    """One row per utility from freshness_rows.rows(): subject flow_measured, scope {area, fy}. The figures are the `freshness.*` key numbers, so the audience follows their hold
    in dt/core/disclosure_rules.py: internal while `freshness` is in KEY_NUMBERS_HELD_BACK, member once the Validator lifts it there."""
    audience = freshness_audience()
    out: list[Row] = []
    for area in sorted(rows):
        info = rows[area]
        status_code = info.get("status", 0)
        loaded = info.get("loaded_through_fy")
        published = info.get("published_through_fy")
        scope: dict[str, Any] = {"area": area}
        if loaded is not None:
            scope["fy"] = loaded
        out.append(
            result(
                FRESHNESS_CHECK,
                FRESHNESS_SUBJECT,
                FRESHNESS_STATUS[status_code],
                producer,
                "freshness",
                scope=scope,
                audience=audience,
                measured=freshness_measured(loaded, published),
                detail=FRESHNESS_WORDS[status_code],
                run_id=run_id,
            )
        )
    return out


# The publication-integrity checks of db/pub/restore_check.py, step by step.
RESTORE_SUBJECT = "publication"
RESTORE_STEPS = (
    "dump",
    "restored",
    "migrations_and_privileges",
    "key_numbers",
)  # the steps of every whole run, in order
RESTORE_STOPPED = "stopped"  # written only when a step stops the run, so never expected


def restore_result(
    check_id: str, status: str, producer: str, detail: str, run_id: str | None = None
) -> Row:
    """One step of the restore check as a row; `status` is one of STATUSES (a step that did not compare anything is skipped, not a success). A step outside RESTORE_STEPS
    and RESTORE_STOPPED is refused, so the checks `expected()` lists are the ones the producer writes."""
    if check_id not in RESTORE_STEPS + (RESTORE_STOPPED,):
        raise ValueError(
            f"restore step {check_id!r} is not one of {RESTORE_STEPS + (RESTORE_STOPPED,)}"
        )
    return result(
        f"restore.{check_id}",
        RESTORE_SUBJECT,
        status,
        producer,
        "restore",
        detail=detail[:MAX_TEXT],
        run_id=run_id,
    )


# The production pipeline's hand-back (orchestration/dags/pgdt_pipeline.py, task 10): whether a run left changes that main lacks in a patch of the state
# folder. It measures a job, as a service-level probe measures a service, so its source is `probe` and its subject the job's id (decision 0049). The DAG
# runs HAND_BACK_PRODUCER, pgdt_pins.task's callable form (no __main__ guard), at the end of each hand-back, and loads the row with
# db/pub/load_check_results.py, as pgdt_check_results loads its producers' rows.
HAND_BACK_CHECK = "pipeline.hand_back"
HAND_BACK_SUBJECT = "pipeline"
HAND_BACK_PRODUCER = "dt.publish.check_result:write_hand_back"
# What the hand-back did, and the status it gets: a kept patch is a warning, since its changes reach main only through a pull request someone opens.
HAND_BACK_STATUS = {
    "clean": "pass",  # the clone had no tracked change
    "stamp": "pass",  # every change was the generation stamp alone, which main holds: no patch
    "kept": "warn",  # a patch was saved and the clone restored
    "unsaved": "fail",  # no patch could be written: the clone keeps its changes
    "unrestored": "fail",  # the clone could not be restored, with or without a saved patch
}
# A patch named relative to the state folder, as the DAG names it: pgdt_pipeline/<time>_<commit>.patch.
PATCH_PATH = re.compile(r"^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.patch$")


def hand_back_result(
    outcome: str,
    producer: str,
    files: int | None = None,
    patch: str | None = None,
    run_id: str | None = None,
) -> Row:
    """The hand-back's one row: the status of `outcome` (HAND_BACK_STATUS), the count of changed files as its measured text, and the patch named in its
    detail. A kept patch must be named; a patch named outside the state folder's form (PATCH_PATH) is refused."""
    if outcome not in HAND_BACK_STATUS:
        raise ValueError(f"hand-back outcome {outcome!r} is not one of {tuple(HAND_BACK_STATUS)}")
    if patch is not None and not PATCH_PATH.fullmatch(patch):
        raise ValueError(f"patch {patch!r} is not <folder>/<name>.patch in the state folder")
    if outcome == "kept" and patch is None:
        raise ValueError("a kept patch is named")
    if files is not None and (isinstance(files, bool) or not isinstance(files, int) or files < 0):
        raise ValueError("files must be a whole number of at least 0")
    detail = {
        "clean": "the run changed no tracked file: no patch",
        "stamp": "every change is the generation stamp alone, which main holds: no patch",
        "kept": f"{patch} in the state folder holds changes main lacks: apply it in a worktree of main and open a pull request",
        "unsaved": "no patch could be written: the clone keeps its changes, and the next deploy refuses to move it until it is clean",
        "unrestored": (f"{patch} is saved, but " if patch else "")
        + "the clone could not be restored: the next deploy refuses to move it until it is clean",
    }[outcome]
    return result(
        HAND_BACK_CHECK,
        HAND_BACK_SUBJECT,
        HAND_BACK_STATUS[outcome],
        producer,
        "probe",
        measured=None if files is None else f"changed files: {files}",
        detail=detail,
        run_id=run_id,
    )


def write_hand_back(argv: list[str] | None = None) -> int:
    """`write_hand_back --results-jsonl PATH --outcome O [--files N] [--patch P] [--run-id R]`: the hand-back's row (hand_back_result), written to a JSON lines
    file that db/pub/load_check_results.py appends to the check-result table. Writes the one file and nothing else; returns 0."""
    import argparse

    ap = argparse.ArgumentParser(
        prog="write_hand_back", description="the hand-back's check-result row"
    )
    ap.add_argument(RESULTS_FLAG, dest="results_jsonl", required=True)
    ap.add_argument("--outcome", required=True, choices=tuple(HAND_BACK_STATUS))
    ap.add_argument("--files", type=int, default=None)
    ap.add_argument("--patch", default=None)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args(argv)
    row = hand_back_result(
        args.outcome,
        producer("pgdt_pipeline.hand_back"),
        files=args.files,
        patch=args.patch or None,
        run_id=args.run_id or None,
    )
    pathlib.Path(args.results_jsonl).write_text(dumps([row]), encoding="utf-8", newline="\n")
    print(f"{HAND_BACK_CHECK} {row['status']} written to {args.results_jsonl}")
    return 0


# What each producer writes on every run, and its expected interval, derived from the scheduling declarations (the module's docstring, "What is expected").
ROOT = pathlib.Path(__file__).resolve().parents[2]
SCHEDULES = ROOT / "conf" / "deploy" / "host_tasks.yaml"
DAGS = (
    ROOT / "orchestration" / "dags"
)  # the Airflow DAG files, read as text (data jobs are DAGs: decision 0049)
UNITS = (
    ROOT / "conf" / "deploy" / "systemd"
)  # the ESI accounts' systemd unit files, <role>/pgdt-*.timer and .service, read as text (decision 0079)
RESULTS_FLAG = "--results-jsonl"  # a producer writes rows only when it is given this file
PING_SCRIPT = "orchestration/liveness_ping.py"  # what a DAG task runs to ping a Healthchecks check
# The trigger phrases of conf/deploy/host_tasks.yaml (governance/host_tasks.py TRIGGER is their grammar), read for the time between two runs.
_TRIGGER = re.compile(
    r"^(?:daily (?P<daily>\d\d:\d\d)|every (?P<every>P\w+)|at [a-z ]+?)(?:, every (?P<repeat>P\w+)(?P<window> for P\w+)?)?(?:, |$)"
)
_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def producers() -> dict[str, list[tuple[str, str, str, str]]]:
    """{producer: [(check_id, subject, source, audience)]}: every check the producer writes on each whole run. A producer is a script, as a repository path, or
    a callable, "pkg.mod:name" as pgdt_pins.task takes it; a declaration that runs it names it so, with --results-jsonl. A check written only on a failure
    (restore.stopped) is not expected."""
    return {
        "db/pub/restore_check.py": [
            (f"restore.{step}", RESTORE_SUBJECT, "restore", "internal") for step in RESTORE_STEPS
        ],
        "dt/publish/freshness_rows.py": [
            (FRESHNESS_CHECK, FRESHNESS_SUBJECT, "freshness", freshness_audience())
        ],
        HAND_BACK_PRODUCER: [(HAND_BACK_CHECK, HAND_BACK_SUBJECT, "probe", "internal")],
    }


def seconds(duration: str) -> int | None:
    """An ISO 8601 duration of days, hours, minutes and seconds (P1D, PT5M) in seconds; None for anything else, or for zero."""
    m = _DURATION.match(duration or "")
    if not m or duration in ("P", "PT"):
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    total = ((d * 24 + h) * 60 + mi) * 60 + s
    return total or None


def every(trigger: str) -> str | None:
    """The time between two runs one trigger starts, as an ISO 8601 duration: 'daily 02:45' P1D, 'every PT10M' PT10M, 'at logon, every PT5M' PT5M (a repetition with
    no end); None for a trigger that fires once ('at logon', 'at startup', a repetition that ends) or a phrase this grammar does not read."""
    m = _TRIGGER.match(trigger.strip())
    if not m:
        return None
    if m["repeat"] and not m["window"] and seconds(m["repeat"]):
        return m["repeat"]
    if m["daily"]:
        return "P1D"
    if m["every"] and seconds(m["every"]):
        return m["every"]
    return None


# The ESI accounts' timers are unit files of conf/deploy/systemd (decision 0079), read by read_units(); their interval is read from the calendar
# expressions of their OnCalendar= lines, which calendar_gap() turns into a period.
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_GAP_WINDOW = (
    datetime.date(2027, 1, 1),
    731,
)  # two whole years (2027-2028), a leap day among them: every month and weekday pattern recurs


def _calendar_set(field: str, lo: int, hi: int, names: tuple[str, ...] = ()) -> set[int]:
    """The values one field of a calendar expression allows: `*`, a value, `a..b`, or a comma list of them; a weekday by its name."""
    if field == "*":
        return set(range(lo, hi + 1))
    out: set[int] = set()
    for part in field.split(","):
        a, dots, b = part.partition("..")
        ends = [
            names.index(x) if names and x in names else int(x) if x.isdigit() else -1
            for x in (a, b or a)
        ]
        if (dots and not b) or not all(lo <= v <= hi for v in ends) or ends[0] > ends[1]:
            raise ValueError(f"the calendar field {field!r} is not one this reader takes")
        out.update(range(ends[0], ends[1] + 1))
    return out


def _calendar_runs(expression: str, start: datetime.date, days: int) -> list[datetime.datetime]:
    """Every run one calendar expression starts in the `days` from `start`, in its own time zone. Reads `[weekdays] *-M-D H:M[:S] [zone]`; a
    zone is taken as it is (the declared timers all name Asia/Tokyo, which has no daylight saving). Anything else raises ValueError."""
    tokens = expression.split()
    if tokens and ("/" in tokens[-1] or tokens[-1] == "UTC"):
        tokens = tokens[:-1]
    weekdays = _calendar_set(tokens.pop(0), 0, 6, _WEEKDAYS) if len(tokens) == 3 else set(range(7))
    if len(tokens) != 2 or tokens[0].count("-") != 2 or tokens[1].count(":") not in (1, 2):
        raise ValueError(f"the calendar expression {expression!r} is not one this reader takes")
    year, month, day = tokens[0].split("-")
    if year != "*":
        raise ValueError(
            f"the calendar expression {expression!r} is pinned to a year, so it has no period"
        )
    months, mdays = _calendar_set(month, 1, 12), _calendar_set(day, 1, 31)
    hms = (tokens[1].split(":") + ["0"])[:3]
    times = [
        (h, m, s)
        for h in _calendar_set(hms[0], 0, 23)
        for m in _calendar_set(hms[1], 0, 59)
        for s in _calendar_set(hms[2], 0, 59)
    ]
    out = []
    for n in range(days):
        d = start + datetime.timedelta(days=n)
        if d.weekday() in weekdays and d.month in months and d.day in mdays:
            out += [datetime.datetime(d.year, d.month, d.day, h, m, s) for h, m, s in times]
    return out


def calendar_gap(expressions: Iterable[str]) -> str | None:
    """The longest time between two runs that the calendar expressions of a systemd .timer unit start (read_units() reads them from the
    unit's file), as an ISO 8601 duration: a dead-man check's period, so a schedule with uneven gaps (Sunday to
    Friday, the first Sunday of a month) never alarms on a run it did not miss. None when there is no expression. Raises ValueError for an
    expression _calendar_runs() does not read: a period is never guessed."""
    expressions = [e.strip() for e in expressions]
    if not expressions:
        return None
    runs = sorted({t for e in expressions for t in _calendar_runs(e, *_GAP_WINDOW)})
    if len(runs) < 2:
        raise ValueError(
            f"the calendar expression {expressions[0]!r} runs fewer than twice in two years"
        )
    gap = int(max(b - a for a, b in zip(runs, runs[1:], strict=False)).total_seconds())
    d, rest = divmod(gap, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    clock = "".join(f"{v}{u}" for v, u in ((h, "H"), (m, "M"), (s, "S")) if v)
    return "P" + (f"{d}D" if d else "") + (f"T{clock}" if clock else "")


def _runs(action_text: str, script: str) -> bool:
    text = action_text.replace(chr(92), "/")
    return (
        re.search(r"(^|[\s\"'/])" + re.escape(script) + r"([\s\"']|$)", text) is not None
        and RESULTS_FLAG in text
    )


def _shortest(
    declared: Mapping[str, Any],
    dags: Mapping[str, Mapping[str, Any]],
    task_runs: Callable[[Mapping[str, Any]], bool],
    dag_runs: Callable[[str], bool],
    units: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str | None, str | None]:
    """(the shortest interval, the task, timer or DAG that sets it) among the enabled tasks of the declared file, the DAGs of `dags` (read_dags())
    and the timer files of `units` (read_units(), by their calendar lines and calendar_gap()) that the predicates accept (a DAG's code and a timer
    file's service by dag_runs);
    (None, None) when none does, or when the ones that do fire only once or are run by hand."""
    found: list[tuple[int, str, str]] = []
    for name, task in (declared.get("tasks") or {}).items():
        if isinstance(task, dict) and task.get("enabled") is True and task_runs(task):
            found += [
                (seconds(e) or 0, e, str(name))
                for e in (every(t) for t in task.get("triggers") or [] if isinstance(t, str))
                if e
            ]
    for name, unit in (units or {}).items():
        e = calendar_gap(unit["calendars"]) if dag_runs(str(unit["code"])) else None
        if e:
            found.append((seconds(e) or 0, e, str(name)))
    for name, dag in dags.items():
        e = cron_every(dag.get("schedule"))
        if e and dag_runs(str(dag.get("code", ""))):
            found.append((seconds(e) or 0, e, str(dag.get("dag_id") or name)))
    if not found:
        return None, None
    _, interval, name = min(found)
    return interval, name


def schedule_of(
    script: str,
    declared: Mapping[str, Any],
    dags: Mapping[str, Mapping[str, Any]] | None = None,
    units: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str | None, str | None]:
    """(expected interval, the task, timer or DAG that sets it) for one producer script: the shortest interval among the enabled tasks of the declared
    file whose action runs the script with --results-jsonl, and the DAGs of `dags` (read_dags()) and the timer files of `units` (read_units()) whose code runs it so;
    (None, None) when none does, or when the ones that do fire only once or are run by hand."""
    return _shortest(
        declared,
        dags or {},
        lambda task: any(
            _runs(f"{a.get('command', '')} {a.get('arguments', '') or ''}", script)
            for a in task.get("actions") or []
            if isinstance(a, dict)
        ),
        lambda code: _runs(code, script),
        units,
    )


def ping_schedule(
    check: str,
    declared: Mapping[str, Any],
    dags: Mapping[str, Mapping[str, Any]] | None = None,
    units: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str | None, str | None]:
    """(expected interval, the task, timer or DAG that sets it) for one Healthchecks check of infra/terraform/healthchecks (its file key): the shortest interval
    among the enabled tasks of the declared file whose `healthchecks` lists the check, and the DAGs and the timer files of `units`
    (read_units(): the timers of the ESI accounts) whose code runs liveness_ping.py with it;
    (None, None) when none does. The checks' periods come from here, as the producers' intervals do, so neither is typed twice."""
    pinged = re.compile(re.escape(PING_SCRIPT) + r"\s+" + re.escape(check) + r"(?![\w-])")

    def lists(entry: Mapping[str, Any]) -> bool:
        return check in (entry.get("healthchecks") or [])

    return _shortest(
        declared, dags or {}, lists, lambda code: pinged.search(code) is not None, units
    )


_CRON_FIELD = re.compile(r"\d{1,2}")
_CRON_STEP = re.compile(r"\*/(\d{1,2})")
_CRON_PRESETS = {"@daily": "P1D", "@midnight": "P1D", "@hourly": "PT1H", "@weekly": "P7D"}


def cron_every(schedule: Any) -> str | None:
    """The time between two runs an Airflow `schedule` starts, as an ISO 8601 duration: '20 4 * * *' P1D, '15 * * * *' PT1H, '*/10 * * * *' PT10M, '0 */6 * * *' PT6H,
    '@daily' P1D; None for no schedule (a DAG run by hand), a timetable object, or an expression whose runs are not evenly spaced (a weekday list, a day of the month)."""
    if not isinstance(schedule, str):
        return None
    text = schedule.strip()
    if text in _CRON_PRESETS:
        return _CRON_PRESETS[text]
    fields = text.split()
    if len(fields) != 5 or fields[2:] != ["*", "*", "*"]:
        return None
    minute, hour = fields[:2]
    step_m, step_h = _CRON_STEP.fullmatch(minute), _CRON_STEP.fullmatch(hour)
    if _CRON_FIELD.fullmatch(minute) and _CRON_FIELD.fullmatch(hour):
        return "P1D"
    if _CRON_FIELD.fullmatch(minute) and hour == "*":
        return "PT1H"
    if step_m and hour == "*" and 0 < int(step_m[1]) < 60 and 60 % int(step_m[1]) == 0:
        return f"PT{int(step_m[1])}M"
    if (
        _CRON_FIELD.fullmatch(minute)
        and step_h
        and 0 < int(step_h[1]) < 24
        and 24 % int(step_h[1]) == 0
    ):
        return f"PT{int(step_h[1])}H"
    return None


def read_dag(source: str) -> dict[str, Any]:
    """What a DAG file says about its schedule, read from its text with `ast` and never imported (the API has no Airflow): {dag_id, schedule (the `schedule=` of its
    DAG(...) call: a string, or a module-level string it names; None for none or anything else), schedule_kind ('none' for a literal None, 'asset' for a call
    whose name starts with Asset or is pgdt_loaders.assets (#1431), 'cron' for a string as `schedule` reads it, 'other' for anything else, a `**kwargs` included), code (every string of the file but
    its docstring, joined, which is where a task's command is written)}. Raises SyntaxError for a file that does not parse, so an interval is never guessed from a
    broken file."""
    tree = ast.parse(source)
    constants = {
        t.id: n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
        for t in n.targets
        if isinstance(t, ast.Name)
    }
    docstring = (
        tree.body[0].value
        if tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        else None
    )
    strings = [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n is not docstring
    ]
    dag_id, schedule, kind = None, None, "other"
    for call in (
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "DAG"
    ):
        for kw in call.keywords:
            value = (
                kw.value.value
                if isinstance(kw.value, ast.Constant)
                else constants.get(kw.value.id)
                if isinstance(kw.value, ast.Name)
                else None
            )
            if kw.arg == "dag_id" and isinstance(value, str):
                dag_id = value
            elif kw.arg == "schedule":
                schedule = value if isinstance(value, str) else None
                func = kw.value.func if isinstance(kw.value, ast.Call) else None
                name = (
                    func.id
                    if isinstance(func, ast.Name)
                    else func.attr
                    if isinstance(func, ast.Attribute)
                    else ""
                )
                kind = (
                    "cron"
                    if schedule is not None
                    else "none"
                    if isinstance(kw.value, ast.Constant) and kw.value.value is None
                    else "asset"
                    if name.startswith("Asset") or name == "assets"
                    else "other"
                )
    return {
        "dag_id": dag_id,
        "schedule": schedule,
        "schedule_kind": kind,
        "code": " ".join(strings),
    }


def read_dags(folder: pathlib.Path | str = DAGS) -> dict[str, dict[str, Any]]:
    """{file name: read_dag()} for every DAG file of the folder. Raises OSError when the folder is not there: an image that did not carry it would otherwise serve no
    interval for a scheduled producer, a guess by omission."""
    folder = pathlib.Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"no DAG folder at {folder}")
    return {p.name: read_dag(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.py"))}


def read_units(folder: pathlib.Path | str = UNITS) -> dict[str, dict[str, Any]]:
    """{timer: {calendars (the values of its OnCalendar= lines), code (the text of the .service it starts)}} for every <role>/*.timer file of the folder, by the
    timer's name without .timer. Raises OSError when the folder, or a timer's service, is not there, as read_dags() does: an interval is never guessed."""
    folder = pathlib.Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"no unit folder at {folder}")
    return {
        p.stem: {
            "calendars": re.findall(r"^OnCalendar=(.+)$", p.read_text(encoding="utf-8"), re.M),
            "code": p.with_suffix(".service").read_text(encoding="utf-8"),
        }
        for p in sorted(folder.glob("*/*.timer"))
    }


# The Healthchecks checks as infra/terraform/healthchecks/main.tf declares them in local.checks, read as text. Product: none fits (searched
# python-hcl2, the HCL parser, which is not in requirements_lock.txt, and Terraform itself, which cannot run on the verify host while #1415
# parks the workspace token). The map is written one attribute per line in a fixed order, so a regular expression reads it whole and refuses
# any entry written another way; governance/host_tasks.py check_names reads the same block the same way. python-hcl2 replaces both readers
# once it is locked.
HEALTHCHECKS_TF = ROOT / "infra" / "terraform" / "healthchecks" / "main.tf"
KEY_LINE = re.compile(r'^    "([a-z0-9-]+)" = \{$', re.M)
ENTRY = re.compile(
    r'^    "(?P<key>[a-z0-9-]+)" = \{\n'
    r'      name    = "(?P<name>[^"]+)"\n'
    r"      timeout = (?P<timeout>\d+) *(?:#[^\n]*)?\n"
    r"      grace   = (?P<grace>\d+) *(?:#[^\n]*)?\n"
    r'      desc    = "(?P<desc>[^"]*)"\n'
    r"    \}$",
    re.M,
)


def healthchecks_checks(
    path: pathlib.Path | str = HEALTHCHECKS_TF,
) -> dict[str, tuple[str, int, int, str]]:
    """{file key: (check name, timeout, grace, description)}, in the file's order. Raises ValueError when an entry of the map is not in the
    expected shape, so a check written another way is never silently left out."""
    text = pathlib.Path(path).read_text(encoding="utf-8")
    block = text.split("\n  checks = {", 1)[1].split("\n  }\n", 1)[0]
    found = {
        m["key"]: (m["name"], int(m["timeout"]), int(m["grace"]), m["desc"])
        for m in ENTRY.finditer(block)
    }
    keys = KEY_LINE.findall(block)
    if keys != list(found):
        raise ValueError(
            f"entries of local.checks not in the expected shape: {sorted(set(keys) - set(found))}"
        )
    return found


def expected(
    path: pathlib.Path | str = SCHEDULES,
    dags: pathlib.Path | str = DAGS,
    units: pathlib.Path | str = UNITS,
) -> list[dict[str, Any]]:
    """Every expected check, ordered by subject and check id (byte order, as GET /v1/checks orders its rows): {check_id, subject, source, audience, expected_every (an ISO
    8601 duration, or None when no declaration schedules the producer), scheduled_by (the task, timer, DAG or timer file it comes from, or None)}. Raises OSError
    when the declared file, the DAG folder or the unit folder cannot be read, and SyntaxError for a DAG file that does not parse: an interval is never guessed."""
    import yaml

    declared = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8")) or {}
    read, timers = read_dags(dags), read_units(units)
    out = []
    for script, checks in producers().items():
        interval, by = schedule_of(script, declared, read, timers)
        out += [
            {
                "check_id": c,
                "subject": s,
                "source": src,
                "audience": aud,
                "expected_every": interval,
                "scheduled_by": by,
            }
            for c, s, src, aud in checks
        ]
    return sorted(out, key=lambda e: (e["subject"].encode(), e["check_id"].encode()))


def producer(script: str) -> str:
    """`script@abc1234`: the script and the commit it ran from; just the script when git cannot say. Never a person's name."""
    import subprocess

    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(pathlib.Path(__file__).resolve().parents[2]),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = ""
    return f"{script}@{sha}" if re.fullmatch(r"[0-9a-f]{4,40}", sha) else script


# PostgreSQL COPY text format, for the loader.
def copy_field(value: Any) -> str:
    if value is None:
        return chr(92) + "N"
    if isinstance(value, bool):
        return "t" if value else "f"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value)
    for raw, escaped in (
        (chr(92), chr(92) * 2),
        (chr(9), chr(92) + "t"),
        (chr(10), chr(92) + "n"),
        (chr(13), chr(92) + "r"),
    ):
        text = text.replace(raw, escaped)
    return text


def copy_block(rows: Iterable[Mapping[str, Any]]) -> str:
    return "".join(chr(9).join(copy_field(row[c]) for c in COLUMNS) + chr(10) for row in rows)
