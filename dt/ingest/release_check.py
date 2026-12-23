"""The release watcher's check: each public source's publisher page, read for the latest fiscal year it lists, or, for a `held` rule, the
local folder of the files its loader reads. It reads web pages and local folders; no database.

Layer: source/ingest. Single source: the `release` rule of each source-inventory row in the dbt sources (dbt/catalogue_facts.py releases();
decision 0049: a catalogue fact is written once). Run by the DAG pgdt_release_check (orchestration/dags/pgdt_release_check.py) as

    python -c 'import sys; from dt.ingest.release_check import main; sys.exit(main())'

For each row whose rule is a pattern: one GET of the page (TIMEOUT seconds, a generic User-Agent), the page decoded, the pattern applied to its
markup and to its text, and the highest fiscal year taken (a `reiwa` year n is FY 2018 + n, the first year written as the character for "first").
The last line printed is one JSON list, a row per page read:
{inventory, family, utility, page, status, fiscal_year, held, etag, last_modified, checked}. `status` is FOUND, NO_MATCH, `http_<code>` for a
page that did not answer 200, or UNREACHABLE; only FOUND carries a year. A page that refuses or fails is a row, never a crash, and the DAG's
`announce` decides what a FOUND row means. With `--report` (#1885) every other row becomes one StatsD gauge,
`pgdt.release_unread.<inventory>.<utility or all>.<status>`, which conf/observability/statsd-mapping.yml maps and the rule PgdtPublisherPageUnread
turns into one issue per source: an unread page is the metrics store's incident, not the DAG's red run. The exit code is 0 once every gauge is
sent, unread pages included, and 1 for a pipeline fault alone (a row without a rule, a label part not [A-Za-z0-9_-]+, StatsD settings unset,
a send that raises). A row whose rule is `none` (a page a machine does not read) is not
listed. A row whose rule is `held` ("dt.ingest.<module>:<function>", for a page a machine may not read) makes no request: the named function,
the loader's own, lists its folder and returns the fiscal years its held files complete; the row is FOUND with the newest, else NO_MATCH, and
its `page` is the folder read. A `held` rule with `utilities` gives one row per utility, and a function that takes `utility` is asked
for that utility's years alone. The fetch and the listing are arguments, so the tests pass recorded responses and folders and never reach the web.

Product: Airflow 3.3 data-aware scheduling (the DAG's `source-release` AssetAlias events). Airflow's FileSensor, FileTrigger and an
AssetWatcher were searched and none fits: a file sensor or trigger fires when a path appears, not when a fiscal year is complete, and it
carries no year. An AssetWatcher needs an event trigger (a message queue) that local folders do not have.
"""

import datetime as dt
import importlib
import importlib.util
import inspect
import json
import pathlib
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

TIMEOUT = 30
USER_AGENT = "pgdt-release-check/1"  # names the software, never a person
FOUND, NO_MATCH, UNREACHABLE = "found", "no_match", "unreachable"
REIWA_BEFORE = 2018  # Reiwa 1 is FY2019: a Reiwa year n is FY 2018 + n
FIRST = "\U00005143"  # "first", as the first year of an era is written
CHARSET = re.compile(rb"""charset\s*=\s*["']?([A-Za-z0-9_.:-]+)""", re.I)
REPO = pathlib.Path(__file__).resolve().parents[2]


class Page(NamedTuple):
    """One answer of a publisher's server: its status (0 when nothing answered), body and headers. A NamedTuple, not a dataclass: a
    dt/ingest module makes no call at import (tests/unit/test_flow_followups.py), and `@dataclass(...)` is one."""

    status: int
    body: bytes = b""
    headers: Mapping[str, str] = {}  # never mutated: read only


def fetch(url: str) -> Page:
    """One GET of `url`, as the check makes it; a connection that fails is Page(0)."""
    import requests

    try:
        r = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    except requests.RequestException:
        return Page(0)
    return Page(r.status_code, r.content, dict(r.headers))


def decode(page: Page) -> str:
    """The page as text to match: its markup and its text content (so a year and its word split by a tag still match), NFKC-normalised so
    full-width digits read as digits. The charset is the header's, else the page's own meta, else UTF-8; a byte it cannot decode is replaced."""
    found = CHARSET.search(page.headers.get("Content-Type", "").encode()) or CHARSET.search(
        page.body[:4096]
    )
    charset = found.group(1).decode() if found else "utf-8"
    try:
        markup = page.body.decode(charset, errors="replace")
    except LookupError:  # a charset Python does not know
        markup = page.body.decode("utf-8", errors="replace")
    try:
        import lxml.html

        text = lxml.html.document_fromstring(markup).text_content()
    except Exception:  # an empty or unparsable page (lxml's ParserError, or ValueError): its markup alone is matched
        text = ""
    return unicodedata.normalize("NFKC", f"{markup}\n{text}")


def fiscal_years(text: str, pattern: str, era: str) -> list[int]:
    """Every fiscal year the pattern's one group finds in `text`, as a western year."""
    years = []
    for m in re.finditer(pattern, text):
        group = m.group(1)
        n = 1 if group == FIRST else int(group)
        years.append(REIWA_BEFORE + n if era == "reiwa" else n)
    return years


def check_row(row: Mapping[str, Any], get: Callable[[str], Page], checked: str) -> dict[str, Any]:
    """The JSON row of one inventory row (from releases()) whose rule is a pattern."""
    page = get(row["page"])
    out = {k: row[k] for k in ("inventory", "family", "utility", "page", "held")}
    out.update(
        status=UNREACHABLE,
        fiscal_year=None,
        checked=checked,
        etag=page.headers.get("ETag"),
        last_modified=page.headers.get("Last-Modified"),
    )
    if page.status == 0:
        return out
    if page.status != 200:
        out["status"] = f"http_{page.status}"
        return out
    years = fiscal_years(decode(page), row["release"]["pattern"], row["release"]["era"])
    out.update(status=FOUND if years else NO_MATCH, fiscal_year=max(years) if years else None)
    return out


def list_folder(folder: pathlib.Path) -> list[pathlib.Path]:
    """The files of `folder`, as a `held` rule's function lists it; none when the folder is not there."""
    return list(folder.iterdir()) if folder.is_dir() else []


def check_held(
    row: Mapping[str, Any],
    listing: Callable[[pathlib.Path], Iterable[pathlib.Path]],
    checked: str,
) -> dict[str, Any]:
    """The JSON row of one inventory row whose rule is `held`: the named function's newest complete fiscal year, and no request."""
    module, name = row["release"]["held"].split(":")
    function = getattr(importlib.import_module(module), name)
    parameters = inspect.signature(function).parameters
    folder = pathlib.Path(parameters["folder"].default)
    # a rule held per utility (its row names one) is asked for that utility's years alone
    own = {"utility": row["utility"]} if "utility" in parameters else {}
    years = function(folder, listing=listing, **own)
    out = {k: row[k] for k in ("inventory", "family", "utility", "held")}
    page = folder.relative_to(REPO).as_posix() if folder.is_relative_to(REPO) else str(folder)
    out.update(
        page=page,
        status=FOUND if years else NO_MATCH,
        fiscal_year=max(years) if years else None,
        checked=checked,
        etag=None,
        last_modified=None,
    )
    return out


def rules() -> list[dict[str, Any]]:
    """dbt/catalogue_facts.py's releases(), by its file (dbt/ is not a package): each inventory row with its rule."""
    sys.path.insert(0, str(REPO / "dbt"))
    spec = importlib.util.spec_from_file_location(
        "catalogue_facts", REPO / "dbt" / "catalogue_facts.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("dbt/catalogue_facts.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.releases()


def check(
    rows: Iterable[Mapping[str, Any]],
    get: Callable[[str], Page] = fetch,
    today: dt.date | None = None,
    listing: Callable[[pathlib.Path], Iterable[pathlib.Path]] = list_folder,
) -> list[dict[str, Any]]:
    """The JSON rows of every row whose rule is a pattern or `held`. A row whose rule is not one (dbt/catalogue_facts.py --check refuses it)
    is an error."""
    checked = (today or dt.datetime.now(ZoneInfo("Asia/Tokyo")).date()).isoformat()
    rows = list(rows)
    bad = [r for r in rows if r.get("problem")]
    if bad:
        raise ValueError(
            f"inventory rows without a release rule: {', '.join(str(r['inventory']) for r in bad)}; run dbt/catalogue_facts.py --check"
        )
    return [
        check_row(r, get, checked) if "pattern" in r["release"] else check_held(r, listing, checked)
        for r in rows
        if "pattern" in r["release"] or "held" in r["release"]
    ]


# inventory, utility (`all` for a source with one page), status: statsd-mapping.yml's pgdt_release_unread; each part matches freshness_rows.LABEL.
GAUGE = "pgdt.release_unread.{}.{}.{}"


def report(rows: Iterable[Mapping[str, Any]], send: Callable[[str], Any]) -> int:
    """The exit code of `--report`: one gauge through `send(name)` for every row whose status is not FOUND (a page or a folder not read). 0 once
    every gauge is sent: the unread page is the store's alert, not the task's. 1 for a pipeline fault: a label part that is not
    [A-Za-z0-9_-]+ (nothing is sent then), or a send that raises."""
    from dt.publish.freshness_rows import LABEL

    gauges = [
        (r["inventory"], r["utility"] or "all", r["status"]) for r in rows if r["status"] != FOUND
    ]
    bad = [g for g in gauges if not all(LABEL.fullmatch(str(p)) for p in g)]
    if bad:
        print(
            f"the release report failed: a label of {bad[0]} is not [A-Za-z0-9_-]+", file=sys.stderr
        )
        return 1
    try:
        for gauge in gauges:
            name = GAUGE.format(*gauge)
            send(name)
            print(f"unread: {name}", file=sys.stderr)
    # the statsd client's socket error, or any other: the report did not reach the store
    except Exception as e:
        print(f"the release report failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """Read every page and print the JSON list as the last line. Without `--report`, 0 whenever the check ran; with it, report()'s exit code,
    and 1 when the StatsD settings are unset or a row has no rule."""
    import argparse

    ap = argparse.ArgumentParser(description="The release watcher's check of every publisher page")
    ap.add_argument(
        "--report", action="store_true", help="send one gauge per page or folder not read"
    )
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    send = None
    if args.report:
        from dt.publish.freshness_rows import ReportError, statsd_sender

        try:
            send = statsd_sender()
        except ReportError as e:
            print(f"the release report failed: {e}", file=sys.stderr)
            return 1
    try:
        found = check(rules(), get=fetch)
    except ValueError as e:
        if send is None:
            raise
        print(f"the release report failed: {e}", file=sys.stderr)
        return 1
    for r in found:
        print(
            f"{r['inventory']}{' ' + r['utility'] if r['utility'] else ''}: {r['status']}"
            + (f", FY{r['fiscal_year']}" if r["fiscal_year"] else ""),
            file=sys.stderr,
        )
    code = 0 if send is None else report(found, send)
    print(json.dumps(found, ensure_ascii=True, sort_keys=True))  # the last line: announce reads it
    return code
