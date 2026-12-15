"""freshness: what the data platform holds, per utility and fiscal year, beside what each utility has published (data-platform-0.1.0).

One static page, `freshness.html`, with TWO columns that are never merged into one verdict:

* **Loaded by the project** (counted from its database): rows, devices, first and last hour, last load time, from
  `public_data.input_coverage` (a view over the dbt model that counts `public_data.flow_estimation_input`, migration 058). Public data
  only; no truth-side table. Read through the view, never the physical table, so the Kyushu
  January-March rows that sit in the FY2023 partition land in the right year.
* **Published by the utility** (read by hand, with the date it was looked at): the year and the date from the dbt catalogue
  (`dbt/models/sources.yml`, `config.meta.published_through` of the flow source, read by `dt/publish/freshness_rows.py`), each utility's page
  from `orchestration/freshness_published.yaml`, and its terms address from `data/flow_sources.yaml` (`collection`).

Until the view exists, or when it cannot be read, the left column says "could not count" and the page says why. It never
shows a number that was not read from the database, and it never fills a gap with a guess.

    python orchestration/freshness.py --out <PGDT_state>/demo/freshness.html            # reads the view (read-only)
    python orchestration/freshness.py --out ... --rows-json rows.json                   # rows given, no database

The one statement it runs is the SELECT below, as the default read-only role through `dt.db`. `render()` is pure.
"""
import argparse
import datetime
import hashlib
import html
import json
import os
import pathlib
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dt.publish import freshness_rows  # noqa: E402  the one reader of the catalogue's `published_through`, shared with the freshness check

PUBLISHED = HERE / "freshness_published.yaml"
FLOW_SOURCES = HERE.parent / "data" / "flow_sources.yaml"      # its `collection` block holds each utility's terms address (load_published)
CATALOGUE = freshness_rows.CATALOGUE                           # dbt/models/sources.yml: each utility's published year and the date it was read
YEARS = (2024, 2025)                  # the fiscal years shown; FY2024 is the estimation year, FY2025 the new one
VIEW = "public_data.input_coverage"
SELECT = ("SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at "   # VIEW spelled out: one literal, nothing formatted into it
          "FROM public_data.input_coverage ORDER BY utility, fiscal_year")
COLUMNS = ("utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at")
BANNER_EN = "Internal preview — not for publication"
BANNER_JA = "内部プレビュー — 公表不可"                 # cjk-ok: ja-ui
TITLE = "Data freshness"

STYLE = """
:root{--bg:#fff;--fg:#1c2330;--mut:#5b6678;--line:#d5dbe5;--ok:#1d7a46;--warn:#8a6d00;--card:#f4f6fa}
@media (prefers-color-scheme:dark){:root{--bg:#10151d;--fg:#e4e8ef;--mut:#9aa6b8;--line:#2b3445;--ok:#5fcf8a;--warn:#e6c34a;--card:#171e29}}
body{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;margin:0 auto;max-width:1100px;padding:0 16px 40px}
.banner{position:sticky;top:0;background:#7a1f1f;color:#fff;font:600 13px sans-serif;padding:6px 16px;margin:0 -16px}
h1{font-size:20px;margin:18px 0 4px}p.sub{color:var(--mut);margin:0 0 10px}
.note{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:8px 12px;margin:10px 0}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;min-width:760px}
th,td{text-align:left;border-bottom:1px solid var(--line);padding:5px 8px;vertical-align:top}
th{color:var(--mut);font-weight:600}th.l{border-left:2px solid var(--line)}td.l{border-left:2px solid var(--line)}
.na{color:var(--warn)}.yes{color:var(--ok)}.mut{color:var(--mut)}a{color:inherit}h2{font-size:16px;margin:22px 0 4px}
"""


# The right column's as-of line (docs/product/copy/freshness.md, "data-platform-0.1.5"), placed as given; tests/unit/test_freshness.py compares
# these constants with that file. {checked} is the record-level `checked` of the catalogue's `published_through`; the second form is used only when the
# utilities' dates differ, and the line never shows only the newest.
LINE_CHECKED = "Right column checked by hand on {checked}."
LINE_CHECKED_RANGE = "Right column checked by hand between {oldest} and {newest}."
# The line under the table (docs/product/copy/freshness.md, "data-platform-0.2.0", item 4), placed as given: a rule, not a plan. It names no date and counts nothing, and
# it never says "loaded" for an area on its own: the left column, which counts the database, does that. tests/unit/test_freshness.py compares it with the copy row.
LINE_FY2025_ORDER = ("FY2025 flow is loaded area by area, after each utility publishes it. The left column shows where it is loaded. "
                     "No date is set. Loading it changes no published figure until a new estimate release.")


def _iso_date(value, where):
    """A `checked` value as ISO text, or ValueError: the date is read from the file and never defaulted, so a missing or malformed one stops the build."""
    if isinstance(value, datetime.datetime) or not isinstance(value, (datetime.date, str)):
        raise ValueError(f"{where}: `checked` must be a date (YYYY-MM-DD), got {value!r}")
    text = value.isoformat() if isinstance(value, datetime.date) else value
    try:
        if datetime.date.fromisoformat(text).isoformat() != text:
            raise ValueError
    except ValueError:
        raise ValueError(f"{where}: `checked` must be a date (YYYY-MM-DD), got {value!r}") from None
    return text


def checked_line(published, checked):
    """The as-of line for the right column. One date when every utility shares it (the record-level `checked` unless a utility carries its own), else the range."""
    dates = {_iso_date(info.get("checked", checked), u) for u, info in published.items()} or {_iso_date(checked, "checked")}
    if len(dates) == 1:
        return LINE_CHECKED.format(checked=next(iter(dates)))
    return LINE_CHECKED_RANGE.format(oldest=min(dates), newest=max(dates))


TYPED_ELSEWHERE = ("published_through", "checked")      # a fact of the catalogue's record; a copy in the published file is refused


def load_published(path=PUBLISHED, declared=FLOW_SOURCES, catalogue=CATALOGUE):
    """The record-level `checked` and the utilities' lines. Each line takes its published year (and its own `checked`, if it has one) from
    `config.meta.published_through` of the flow source in `catalogue` (dbt/models/sources.yml), and its `terms` address from `collection.<UTILITY>.terms`
    of `declared` (data/flow_sources.yaml): each is written once, there. A year, a date or a `terms` line in the published file is a second copy, and is
    refused; so is a utility that one of the two files lists and the other does not."""
    data = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    name = pathlib.Path(path).name
    for key in TYPED_ELSEWHERE:
        if key in data:
            raise ValueError(f"`{key}` is typed in {name}; it lives in dbt/models/sources.yml, config.meta.published_through of the flow source")
    checked, years = freshness_rows.published_through(catalogue)        # strict: a missing or malformed year or date is refused there
    if set(years) != set(data["utilities"]):
        raise ValueError(f"the utilities of {name} and of the catalogue's published_through differ: "
                         f"{sorted(set(data['utilities']) ^ set(years))}; every utility has one line in each")
    collection = yaml.safe_load(pathlib.Path(declared).read_text(encoding="utf-8")).get("collection") or {}
    for u, info in data["utilities"].items():
        for key in TYPED_ELSEWHERE:
            if key in info:
                raise ValueError(f"{u}: `{key}` is typed in {name}; it lives in dbt/models/sources.yml, config.meta.published_through.utilities.{u}")
        info.update(years[u])
        if "terms" in info:
            raise ValueError(f"{u}: `terms` is typed in {name}; the address lives in data/flow_sources.yaml, collection.{u}.terms")
        terms = (collection.get(u) or {}).get("terms")
        if terms:
            info["terms"] = terms
        elif "terms_read" in info:
            raise ValueError(f"{u}: terms were read ({info['terms_read']}) but data/flow_sources.yaml has no collection.{u}.terms")
    return checked, data["utilities"]


def normalise(rows):
    """{(utility, fiscal_year): row dict} from rows given as dicts or as sequences in COLUMNS order. A row is dropped
    only if it cannot be keyed; nothing is computed from it."""
    out = {}
    for r in rows:
        d = dict(zip(COLUMNS, r, strict=False)) if isinstance(r, (list, tuple)) else dict(r)
        try:
            out[(str(d["utility"]).upper(), int(d["fiscal_year"]))] = d
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _n(v):
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return "—"


def _ts(v):
    return html.escape(str(v)[:16].replace("T", " ")) if v not in (None, "") else "—"


EDGE = datetime.timedelta(days=1)       # a year counts as spanning its fiscal year when the first and last hour are within a day of its edges


def _parse_ts(v):
    """A datetime from the first 19 characters of a timestamp as the view or a JSON file gives it, or None."""
    t = str(v)[:19].replace("T", " ") if v not in (None, "") else ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(t[:len(datetime.datetime(2000, 1, 1).strftime(fmt))], fmt)
        except ValueError:
            continue
    return None


def fiscal_window(fy):
    """First and last hour of a Japanese fiscal year: FY2024 = 2024-04-01 00:00 to 2025-03-31 23:00."""
    return datetime.datetime(fy, 4, 1, 0), datetime.datetime(fy + 1, 3, 31, 23)


def coverage(d, fy):
    """'full', 'partial' or 'unknown' for a loaded row: whether its first and last hour are within EDGE (one day) of both ends of the fiscal year.
    Only the two edges are known from the view, so gaps inside a span are not checked, and 'full' is said that way on the page."""
    lo, hi = _parse_ts(d.get("min_ts")), _parse_ts(d.get("max_ts"))
    if lo is None or hi is None:
        return "unknown"
    start, end = fiscal_window(fy)
    return "full" if lo <= start + EDGE and hi >= end - EDGE else "partial"


def _loaded(d, fy):
    if d is None:
        return '<span class="na">nothing loaded</span>'
    span = f"{_ts(d.get('min_ts'))} → {_ts(d.get('max_ts'))}"
    start, end = fiscal_window(fy)
    cov = coverage(d, fy)
    if cov == "partial":
        lo, hi = _parse_ts(d.get("min_ts")), _parse_ts(d.get("max_ts"))
        how = "One hour only" if lo == hi else f"Covers {span}"
        flag = (f'<br><span class="na"><b>Partial</b>: the year is incomplete. {how}, of '
                f'{start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}.</span>')
    elif cov == "unknown":
        flag = '<br><span class="na"><b>Partial?</b> the period covered could not be read: do not read this as a full year.</span>'
    else:
        flag = '<br><span class="mut">first and last hour are within a day of both ends of the year; gaps inside are not checked.</span>'
    return (f"{_n(d.get('n_rows'))} rows · {_n(d.get('n_devices'))} devices<br>"
            f'<span class="mut">{span}; last loaded {_ts(d.get("loaded_at"))}</span>{flag}')


# The left column's wording is the product manager's too (docs/product/copy/freshness.md, "data-platform-0.1.4"), placed as given; tests/unit/test_freshness.py
# compares these constants with that file. "Canonical" is the project's internal word and "measured" means measured flow on these pages, so neither is on the page.
HEAD_LOADED = "Loaded by the project (counted from its database)"
NOTE_UNREAD = "Loaded by the project: could not be counted."
CELL_UNREAD = "could not count"

# The right column's wording is the product manager's, placed as given (docs/product/copy/freshness.md, English). A wording change goes back to the
# copy file first; tests/unit/test_freshness.py compares these constants with that file.
HEAD_PUBLISHED = "Published by the utility (checked by hand)"
HEAD_ASOF = "Checked"
PUBLISHED_STATUS, NOT_PUBLISHED_STATUS = "Published", "Not published yet"
NO_RECORD = "No record of the utility's page"
LINK_TEXT = "the utility's page"
FOOT_RIGHT = ("Source of the right column: each utility's own page, checked by hand on the date shown. "
              "A utility may revise its pages without notice.")


def _page_phrase(info, text):
    """`text` with the link around it when the page is a URL; the same words without a link otherwise."""
    page = html.escape(str(info.get("page", "")))
    if page.startswith("https://"):
        return f'<a href="{page}" rel="noopener noreferrer" target="_blank">{html.escape(text, quote=False)}</a>'
    return html.escape(text, quote=False)


def _published(info, fy, checked):
    if info is None:
        return f'<span class="mut">{html.escape(NO_RECORD, quote=False)}</span>'
    date, through = html.escape(str(info.get("checked", checked))), int(info["published_through"])
    if fy <= through:
        return (f'<span class="yes">{PUBLISHED_STATUS}</span><br><span class="mut">Listed on {_page_phrase(info, LINK_TEXT)}, '
                f'checked {date}</span>')
    return (f'<span class="na">{NOT_PUBLISHED_STATUS}</span><br><span class="mut">'
            f'{_page_phrase(info, LINK_TEXT[0].upper() + LINK_TEXT[1:])} lists up to FY{through}, checked {date}</span>')


# The utility column (docs/product/copy/freshness.md, data-platform-0.1.3): "{area name} ({publisher})". The area name is the glossary's, never the
# upper-case code; the publisher is the glossary's source-term company name (docs/GLOSSARY.md, the ten transmission and distribution companies).
# tests/unit/test_freshness.py compares this table with the glossary row.
# cjk-ok-begin: source-term
AREA = {"HOKKAIDO": ("Hokkaido", "北海道電力ネットワーク"), "TOHOKU": ("Tohoku", "東北電力ネットワーク"),      # JA source terms
        "TEPCO": ("TEPCO", "東京電力パワーグリッド"), "CHUBU": ("Chubu", "中部電力パワーグリッド"),
        "HOKURIKU": ("Hokuriku", "北陸電力送配電"), "KANSAI": ("Kansai", "関西電力送配電"),
        "CHUGOKU": ("Chugoku", "中国電力ネットワーク"), "SHIKOKU": ("Shikoku", "四国電力送配電"),
        "KYUSHU": ("Kyushu", "九州電力送配電"), "OKINAWA": ("Okinawa", "沖縄電力")}
# cjk-ok-end
HEAD_CONSENT, CONSENT_CELL = "Consent", "Not requested"
CONSENT_NOTE = "The project has not asked any utility for consent to reuse its flow data. Showing values derived from it to members was decided by the project lead."
FOOT_LEFT = "Source of the left column: the project's public-data tables, as loaded, read at the time shown above."


def _utility(u):
    """The utility column's cell: the area name with the publisher's Japanese name beside it. An unknown code is shown as it is."""
    if u not in AREA:
        return html.escape(u)
    name, publisher = AREA[u]
    return f"{html.escape(name)} ({html.escape(publisher)})"


NO_LICENCE = "Licence: none stated; all rights reserved; reuse beyond private use needs the utility's consent"


def _stated_terms(info):
    """What the Lead ruled (2026-10-16): the terms are stated as fact on an internal page, and nothing is permitted by it."""
    terms = html.escape(str(info["terms"]))
    link = (f'<a href="{terms}" rel="noopener noreferrer" target="_blank">terms</a>' if terms.startswith("https://") else terms)
    cond = f'<br><span class="mut">{html.escape(str(info["condition"]))}</span>' if info.get("condition") else ""
    read = f", read {html.escape(str(info['terms_read']))}" if info.get("terms_read") else ""
    return f"{html.escape(NO_LICENCE)}{cond}<br><span class=\"mut\">{link}{read}</span>"


def _sources(published, checked, names):
    """One row per utility: the page its figures are read from, as of when, and under what licence. A licence nobody has
    recorded is said to be unrecorded; it is never filled in."""
    out = ["<h2>Sources</h2>", f'<div class="wrap"><table><tr><th>Utility</th><th>Source page</th><th>{HEAD_ASOF}</th><th>Licence</th><th>{HEAD_CONSENT}</th></tr>']
    for u in names:
        info = published.get(u)
        if info is None:
            out.append(f'<tr><td>{_utility(u)}</td><td colspan="4"><span class="mut">not on record</span></td></tr>')
            continue
        page = html.escape(str(info.get("page", "")))
        src = (f'<a href="{page}" rel="noopener noreferrer" target="_blank">{page}</a>' if page.startswith("https://")
               else html.escape(str(info.get("page", ""))) or "—")
        asof = f'{html.escape(str(info.get("checked", checked)))}; lists up to FY{int(info["published_through"])}'
        lic = info.get("licence")
        if lic:
            licence = html.escape(str(lic))
        elif info.get("terms"):
            licence = _stated_terms(info)
        else:
            licence = '<span class="na">licence not yet recorded</span>'
        out.append(f"<tr><td>{_utility(u)}</td><td>{src}</td><td>{asof}</td><td>{licence}</td><td>{CONSENT_CELL}</td></tr>")
    out.append("</table></div>")
    out.append(f'<p class="sub">{html.escape(CONSENT_NOTE)}</p>')
    return "\n".join(out)


def render(rows, published, checked, generated, problem=None):
    """The page. rows = None when the view could not be read (problem says why); published = {UTILITY: {...}}."""
    measured = None if rows is None else normalise(rows)
    out = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           f"<title>{TITLE}</title><style>{STYLE}</style></head><body>",
           f'<div class="banner" data-pgdt-banner>{BANNER_EN} / {BANNER_JA}</div>',
           f"<h1>{TITLE}, per utility and fiscal year</h1>",
           f'<p class="sub">Generated {html.escape(generated)}. Two separate questions: what the database holds, and what '
           f"the utility has published. Fiscal years run April to March.</p>",
           f'<p class="sub" data-pgdt-checked>{html.escape(checked_line(published, checked), quote=False)}</p>']
    if measured is None:
        out.append(f'<div class="note"><b>{NOTE_UNREAD}</b> {html.escape(problem or "no rows given")}. '
                   "The published column below is read by hand and does not depend on it.</div>")
    out.append('<div class="wrap"><table><tr><th>Utility</th><th>Fiscal year</th>'
               f'<th class="l">{HEAD_LOADED}</th><th class="l">{HEAD_PUBLISHED}</th></tr>')
    names = sorted(set(published) | ({u for u, _y in measured} if measured else set()))
    for u in names:
        for fy in YEARS:
            left = f'<span class="na">{CELL_UNREAD}</span>' if measured is None else _loaded(measured.get((u, fy)), fy)
            out.append(f"<tr><td>{_utility(u)}</td><td>FY{fy}</td><td class=\"l\">{left}</td>"
                       f"<td class=\"l\">{_published(published.get(u), fy, checked)}</td></tr>")
    out.append("</table></div>")
    out.append('<p class="sub" data-pgdt-fy2025-order>' + html.escape(LINE_FY2025_ORDER, quote=False) + '</p>')
    out.append(_sources(published, checked, names))
    out.append('<p class="sub">' + html.escape(FOOT_LEFT, quote=False) + ' ' + html.escape(FOOT_RIGHT, quote=False) + '</p></body></html>')
    return "\n".join(out) + "\n"


def check_rows(rows):
    """Why `rows` cannot be called a measurement, or None. An empty result and a row that is not the view's seven columns
    are problems, never silently dropped: a column change in the view must turn the task red, not show an empty platform."""
    if not rows:
        return f"{VIEW} returned no rows"
    for r in rows:
        if isinstance(r, (list, tuple)):
            if len(r) != len(COLUMNS):
                return f"a row of {VIEW} has {len(r)} columns, expected {len(COLUMNS)}"
        elif isinstance(r, dict):
            missing = [c for c in COLUMNS if c not in r]
            if missing:
                return f"a row of {VIEW} lacks the column(s) {', '.join(missing)}"
        else:
            return f"a row of {VIEW} is a {type(r).__name__}, not a row"
    return None


def fetch_rows():
    """The one SELECT, as the default read-only role. Returns (rows, None), or (None, why) if it cannot be read or is not
    a measurement."""
    sys.path.insert(0, str(HERE.parent))
    try:
        from dt import db
        raw = db.rows(SELECT)
    except Exception as e:                        # the view absent is the expected case until migration 035
        return None, f"{VIEW} could not be read ({type(e).__name__}: {str(e)[-160:]})"
    why = check_rows(raw)
    return (None, why) if why else (raw, None)


NOT_LOADED = "none loaded yet"
COVERAGE_WORDS = {"full": "whole year (gaps inside not checked)", "partial": "partial", "unknown": "extent could not be read"}


def loaded_years(rows, utilities):
    """{UTILITY: text} of the fiscal years loaded for each utility, with how much of each, read from the same rows as the page's left column.
    The text is derived, never typed: a utility with no row says why no year can be stated."""
    got = normalise(rows)
    out = {}
    for u in utilities:
        parts = [f"FY{fy}, {COVERAGE_WORDS[coverage(d, fy)]}" for (name, fy), d in sorted(got.items()) if name == u]
        out[u] = "; ".join(parts) if parts else NOT_LOADED
    return out


def years_text(rows, utilities, recorded, page_sha256):
    """The text of the years file (never tracked; the serve run writes it next to the built page): what dbt/catalogue_facts.py reads for the year of each
    utility's flow files, with the sha256 of the page written in the same run, which it checks the page against."""
    years = loaded_years(rows, utilities)
    lines = ["# Written by orchestration/freshness.py --years-out from " + VIEW + " (the rows the freshness page's left column counts). Do not edit by hand.",
             "# The years the project holds for each utility's flow files, as of the date below; the freshness page is the live answer.",
             f"recorded: {recorded}", f"view: {VIEW}", f"page_sha256: {page_sha256}", f"not_loaded: {json.dumps(NOT_LOADED)}", "utilities:"]
    lines += [f"  {u}: {json.dumps(text, ensure_ascii=False)}" for u, text in years.items()]
    return "\n".join(lines) + "\n"


def write_atomic(path, text):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def main(argv=None, fetch=fetch_rows, now=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out")
    ap.add_argument("--years-out", help="also write the fiscal years loaded per utility (the file dbt/catalogue_facts.py reads) from the same rows")
    ap.add_argument("--rows-json", help="rows as JSON (a list of objects with the view's columns); no database is read")
    ap.add_argument("--published", default=str(PUBLISHED))
    a = ap.parse_args(argv)
    now = now or datetime.datetime.now(datetime.UTC).astimezone()
    checked, published = load_published(a.published)
    if a.rows_json:
        rows = json.loads(pathlib.Path(a.rows_json).read_text(encoding="utf-8"))
    else:
        rows, problem = fetch()
    if rows is not None:
        problem = check_rows(rows)                # the same test for rows from the database and rows given by file
        rows = None if problem else rows
    if not a.out and not a.years_out:
        ap.error("give --out, --years-out or both")
    page = render(rows, published, checked, now.strftime("%Y-%m-%d %H:%M %Z"), problem)
    if a.out:
        write_atomic(a.out, page)
        print(f"[freshness] wrote {a.out}: " + ("left column filled" if rows is not None else f"COULD NOT COUNT: {problem}"))
    if a.years_out and rows is not None:
        if not a.out:
            ap.error("--years-out needs --out: the years file records the sha256 of the page written with it")
        write_atomic(a.years_out, years_text(rows, list(published), now.strftime("%Y-%m-%d"), hashlib.sha256(page.encode("utf-8")).hexdigest()))
        print(f"[freshness] wrote {a.years_out}")
    return 0 if rows is not None else 2          # a page was written, but the DAG task must not read as green


if __name__ == "__main__":
    sys.exit(main())
