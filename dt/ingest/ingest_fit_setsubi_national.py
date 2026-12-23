#!/usr/bin/env python3
"""Load one fiscal year of ANRE's FIT per-facility certifications (solar) into public_data.fit_setsubi_pv, from the held year-end edition of
the list. `--fiscal-year N` names the year and is required (#1418). The base for method C, commercial PV geocoded by street address.

Source: fit-portal.go.jp/publicinfo (PAGE), one workbook per prefecture, 47 in all. The list carries no year: it is revised in place.

Landing (`--fetch`), which is not loading, reads no database and takes no `--fiscal-year` or `--load`: PAGE is read through
dt/ingest/polite_http.py on every run, and must link exactly 47 workbooks with distinct prefecture names (`listed`). F is the current
fiscal year (Tokyo time). Nothing is due when FY F-1's year-end edition is held; else the first workbook is fetched, and an edition saved
before 1 April F lands nothing. Otherwise all 47 are fetched, one at a time, into a hidden folder `.landing-*` of FOLDER, each accepted only
when its Content-Disposition names it `<NN>.<prefecture>_<YYYYMM>.xlsx` (NN its JIS code, the prefecture its anchor's text, one YYYYMM for
all) and parse() reads rows from it, with retrieval.json beside them. The folder is then renamed to FOLDER/<edition date>; on any refusal
it is removed, so an edition is a complete folder or nothing. Run by pgdt_load_fit_facilities as `fit_setsubi_land`, before `fit_setsubi`.

Editions. An edition is the 47 workbooks 00.xlsx to 46.xlsx (Hokkaido to Okinawa) in one folder: FOLDER itself or one subfolder of it.
Its date is the newest `dcterms:modified` of the 47 workbooks' core properties (docProps/core.xml, read by `saved`), taken in Tokyo time.
FY N's edition is the year-end one: the earliest complete edition whose date falls in FY N+1 (1 April N+1 to 31 March N+2). `held_years`
is the release watcher's `held` rule (dt/ingest/release_check.py).

Columns of the certified-facility sheet: [1] facility ID, [6] generation type, [7] output kW, [8] representative address, [10] total PV
module kW, [11] first certification date. Solar rows with an address only. The portal's list leaves out solar under 20 kW (its own words,
checked 2026-10-25), so the table is in practice business PV. Refused, by name: a workbook with no such sheet or header, an edition missing
a workbook, two workbooks with the same bytes, and a facility id repeated with different values (an identical repeat is kept once).

Check mode is the default: it resolves the edition, parses it, prints rows and kW by prefecture, compares them with the year's stored rows,
and writes nothing. `--load` writes, and is refused without ALLOW_DB_WRITE=1: one psql script in one transaction (`load_script`) deletes the
year's rows and the rows stored before the table had a year (fiscal_year NULL), copies the edition's rows with their year and edition date,
and records the load in canonical.correction_log.
"""

import argparse
import datetime as dt
import hashlib
import os
import pathlib
import re
import sys
import zipfile
from zoneinfo import ZoneInfo

import openpyxl

from dt import db as _db

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data" / "fit_setsubi"
WORKBOOKS = tuple(f"{seq:02d}.xlsx" for seq in range(47))
SHEET = "\u8a8d\u5b9a\u8a2d\u5099"  # the certified-facility sheet, "certified facilities"
HEADER = "\u8a2d\u5099ID"  # the header cell, "facility ID"
SOLAR = "\u592a\u967d\u5149"  # the generation type, "solar"
MODIFIED = re.compile(rb"<dcterms:modified[^>]*>([^<]+)</dcterms:modified>")
COPY_SQL = (
    "COPY public_data.fit_setsubi_pv(setsubi_id,pref_seq,output_kw,pv_total_kw,address,nintei_date,fiscal_year,edition) "
    "FROM STDIN WITH (FORMAT csv)"
)
STORED_SQL = (
    "SELECT pref_seq, count(*), coalesce(sum(output_kw),0) FROM public_data.fit_setsubi_pv "
    "WHERE fiscal_year = %s OR fiscal_year IS NULL GROUP BY 1 ORDER BY 1"
)
CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_fit_setsubi_national.py','public_data.fit_setsubi_pv',%s,
 'fit-portal.go.jp/publicinfo, 47 prefectures, the year-end edition of the list: street address and output kW. The base for method C');"""


class Refused(ValueError):
    """An edition, a workbook or a pair of them the loader will not load; the message names the files."""


def saved(path):
    """The date the workbook was last saved: its core properties' `dcterms:modified`, in Tokyo time."""
    with zipfile.ZipFile(path) as z:
        m = MODIFIED.search(z.read("docProps/core.xml"))
    if m is None:
        raise Refused(f"{pathlib.Path(path).name}: no dcterms:modified in its core properties")
    when = dt.datetime.fromisoformat(m.group(1).decode().strip().replace("Z", "+00:00"))
    # the zone is looked up here, not at import: ZoneInfo reads the tz database, and an import of a loader reads nothing
    return (when.astimezone(ZoneInfo("Asia/Tokyo")) if when.tzinfo else when).date()


def _list(folder):
    return list(folder.iterdir()) if folder.is_dir() else []


def editions(folder=FOLDER, listing=None, saved=saved):
    """{edition folder: its date} of every complete edition: `folder` itself or one subfolder holding all 47 workbooks."""
    folder = pathlib.Path(folder)
    listing = listing or _list
    entries = [pathlib.Path(p) for p in listing(folder) if not pathlib.Path(p).name.startswith(".")]
    out = {}
    for where, files in [
        (folder, entries),
        *((p, [pathlib.Path(f) for f in listing(p)]) for p in entries if p.is_dir()),
    ]:
        names = {f.name: f for f in files}
        if all(n in names for n in WORKBOOKS):
            out[where] = max(saved(names[n]) for n in WORKBOOKS)
    return out


def fiscal_year_of(day):
    """The fiscal year, April to March, a date falls in."""
    return day.year if day.month >= 4 else day.year - 1


def year_end_editions(folder=FOLDER, listing=None, saved=saved):
    """{N: (edition folder, its date)}: FY N's edition is the earliest complete one whose date falls in FY N+1."""
    out: dict[int, tuple[pathlib.Path, dt.date]] = {}
    for where, day in sorted(editions(folder, listing, saved).items(), key=lambda e: e[1]):
        out.setdefault(fiscal_year_of(day) - 1, (where, day))
    return out


def held_years(folder=FOLDER, listing=None, saved=saved):
    """The fiscal years N, ascending, whose year-end edition is held: the release watcher's `held` rule for the FIT facility list.
    `listing(folder)` lists a folder's entries and `saved(path)` reads a workbook's date (the tests pass their own)."""
    return sorted(year_end_editions(folder, listing, saved))


def cell(row, i):
    return row[i] if i < len(row) else None


def _kw(v):
    try:
        return float(str(v).replace(",", "")) if v not in (None, "", "-") else None
    except ValueError:
        return None


def parse(path, seq):
    """The solar rows of one workbook: (setsubi_id, pref_seq, output kW, total PV module kW, address, first certification date)."""
    path = pathlib.Path(path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if SHEET not in wb.sheetnames:
            raise Refused(f"{path.name}: no certified-facility sheet")
        table = list(wb[SHEET].iter_rows(values_only=True))
    finally:
        wb.close()
    head = next(
        (i for i, r in enumerate(table) if any(c == HEADER for c in r if isinstance(c, str))), None
    )
    if head is None:
        raise Refused(f"{path.name}: no facility-ID header")
    rows = []
    # one sub-header row (representative address / other parcels) follows the header
    for row in table[head + 2 :]:
        sid, kind, addr = cell(row, 1), cell(row, 6), cell(row, 8)
        if not sid or kind != SOLAR or not addr or not str(addr).strip():
            continue
        nd = cell(row, 11)
        rows.append(
            (
                str(sid).strip(),
                seq,
                _kw(cell(row, 7)),
                _kw(cell(row, 10)),
                str(addr).strip(),
                str(nd).strip() if nd else "",
            )
        )
    return rows


def read_edition(where):
    """(rows, identical repeats) of the edition in folder `where`; Refused when a workbook is missing or refused, two share bytes, or a
    facility id repeats with different values."""
    where = pathlib.Path(where)
    seen: dict[str, str] = {}
    by_id: dict[str, tuple[tuple, str]] = {}
    repeats = 0
    for seq, name in enumerate(WORKBOOKS):
        path = where / name
        if not path.is_file():
            raise Refused(f"{name}: not held in {where}")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha in seen:
            raise Refused(f"{seen[sha]} and {name} have the same bytes (sha256 {sha[:12]})")
        seen[sha] = name
        for r in parse(path, seq):
            if r[0] in by_id:
                # the facility's own values are compared; the first workbook's pref_seq is kept
                first = by_id[r[0]][0]
                if first[:1] + first[2:] != r[:1] + r[2:]:
                    raise Refused(f"facility {r[0]} differs between {by_id[r[0]][1]} and {name}")
                repeats += 1
                continue
            by_id[r[0]] = (r, name)
    return [r for r, _ in by_id.values()], repeats


def delete_sql(fy):
    return f"DELETE FROM public_data.fit_setsubi_pv WHERE fiscal_year = {int(fy)} OR fiscal_year IS NULL;"  # noqa: S608


def _csv(v):
    """One CSV field as COPY reads it: None unquoted (NULL), a number bare, text quoted (so an empty text stays text)."""
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return repr(v)
    return '"' + str(v).replace('"', '""') + '"'


def load_script(fy, edition, rows):
    """The year's replacement as one psql script: the DELETE, the COPY and the correction_log row in one transaction."""
    csv_text = "".join(",".join(map(_csv, (*r, int(fy), edition.isoformat()))) + "\n" for r in rows)
    note = _db.bind(
        CORRECTION_SQL,
        [f"FY{int(fy)} loaded from the edition saved {edition.isoformat()}, {len(rows)} rows"],
    )
    return f"BEGIN;\n{delete_sql(fy)}\n{COPY_SQL};\n{csv_text}\\.\n{note}\nCOMMIT;\n"


def by_prefecture(rows):
    """{pref_seq: (rows, kW)} of parsed rows."""
    out: dict[int, tuple[int, float]] = {}
    for r in rows:
        n, kw = out.get(r[1], (0, 0.0))
        out[r[1]] = (n + 1, kw + (r[2] or 0.0))
    return out


def differing_prefectures(parsed, stored):
    """The pref_seq whose row count or kW (to 0.1 kW) differ between two {pref_seq: (rows, kW)}."""

    def key(d, s):
        n, kw = d.get(s, (0, 0.0))
        return n, round(kw, 1)

    return sorted(s for s in set(parsed) | set(stored) if key(parsed, s) != key(stored, s))


# ---- the fetch: landing, not loading -----------------------------------------------------------------------------------
PAGE = "https://www.fit-portal.go.jp/publicinfo"
HOST = "www.fit-portal.go.jp"
FETCH_METHOD = "ingest_fit_setsubi_national --fetch"
PUBLISHED = re.compile(r"(\d{2})\.(.+)_(\d{6})\.xlsx")
DISPOSITION = re.compile(r"""filename\*?=(?:UTF-8'')?"?([^";]+)"?""", re.I)


def _anchors(markup):
    """[(url, NFKC text)] of every anchor whose href, resolved against PAGE, is HOST's /servlet/servlet.FileDownload with a `file` value."""
    import unicodedata
    import urllib.parse

    import lxml.html

    out = []
    for a in lxml.html.fromstring(markup).iter("a"):
        url = urllib.parse.urljoin(PAGE, a.get("href") or "")
        parts = urllib.parse.urlsplit(url)
        if (
            parts.hostname == HOST
            and parts.path == "/servlet/servlet.FileDownload"
            and urllib.parse.parse_qs(parts.query).get("file")
        ):
            out.append((url, unicodedata.normalize("NFKC", a.text_content()).strip()))
    return out


def listed(markup):
    """{seq: url} of the 47 workbooks PAGE links, in its order; Refused unless there are 47 with distinct prefecture names."""
    found = _anchors(markup)
    names = [t for _, t in found]
    if twice := sorted({t for t in names if names.count(t) > 1}):
        raise Refused(f"{PAGE}: prefectures linked twice: {', '.join(twice)}")
    if len(found) != len(WORKBOOKS):
        raise Refused(
            f"{PAGE}: links {len(found)} workbooks, not {len(WORKBOOKS)}: {', '.join(names)}"
        )
    return {seq: url for seq, (url, _) in enumerate(found)}


def _published(headers):
    """The unquoted file name of a reply's Content-Disposition, or ''."""
    import urllib.parse

    m = DISPOSITION.search(headers.get("content-disposition") or "")
    return urllib.parse.unquote(m.group(1)).strip() if m else ""


def _land(landing, body, headers, url, name, seen, month):
    """Write one accepted body as landing/<NN-1>.xlsx and return its record; Refused, naming the file, when it is not accepted."""
    import unicodedata

    published = unicodedata.normalize("NFKC", _published(headers))
    m = PUBLISHED.fullmatch(published)
    if m is None:
        raise Refused(
            f"{name}: {url} is published as {published!r}, not <NN>.<prefecture>_<YYYYMM>.xlsx"
        )
    nn, pref, ym = int(m.group(1)), m.group(2), m.group(3)
    if not 1 <= nn <= len(WORKBOOKS) or nn in seen:
        raise Refused(f"{published}: code {nn:02d} is not 01 to 47 or came twice")
    if pref != name:
        raise Refused(f"{published}: names {pref}, its link {name}")
    if month.setdefault("yyyymm", ym) != ym:
        raise Refused(f"{published}: of {ym}, the edition's other workbooks of {month['yyyymm']}")
    path = landing / WORKBOOKS[nn - 1]
    with open(path, "xb") as fh:  # "x": nothing is overwritten
        fh.write(body)
    try:
        rows = parse(path, nn - 1)
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001 - any unreadable body is refused by name
        raise Refused(f"{published}: not a facility workbook ({type(e).__name__})") from None
    if not rows:
        raise Refused(f"{published}: holds no solar row")
    seen.add(nn)
    return {
        "seq": nn - 1,
        "published": published,
        "url": url,
        "sha256": hashlib.sha256(body).hexdigest(),
        "size_bytes": len(body),
        "last_modified": headers.get("last-modified"),
        "etag": headers.get("etag"),
    }


def fetch(folder=FOLDER, client=None, now=None):
    """Land the edition PAGE links as FOLDER/<its date> when FY F-1 has no held year-end edition and the edition is saved in FY F;
    returns (the landed folder or None, what was done). Refused, leaving no folder behind, when the page or a workbook is refused."""
    import json
    import shutil
    import tempfile

    if client is None:
        from dt.ingest.polite_http import PoliteClient

        client = PoliteClient()
    now = now or dt.datetime.now(dt.UTC)
    fy = fiscal_year_of(now.astimezone(ZoneInfo("Asia/Tokyo")).date())
    folder = pathlib.Path(folder)
    try:
        markup, _ = client.get_page(PAGE)
    except (RuntimeError, OSError) as e:
        raise Refused(f"{PAGE}: {e}") from None
    urls = listed(markup)  # read on every run: a layout change is red at once
    names = {seq: t for seq, (_, t) in enumerate(_anchors(markup))}
    if fy - 1 in held_years(folder):
        return None, f"FY{fy - 1}'s year-end edition is held: nothing is due"
    folder.mkdir(parents=True, exist_ok=True)
    landing = pathlib.Path(tempfile.mkdtemp(dir=folder, prefix=".landing-"))
    try:
        seen: set[int] = set()
        month: dict[str, str] = {}
        records = []
        for seq, url in urls.items():
            try:
                body, headers = client.get(url)
            except (RuntimeError, OSError) as e:
                raise Refused(f"{names[seq]}: {url}: {e}") from None
            records.append(_land(landing, body, headers, url, names[seq], seen, month))
            if seq == 0:
                first = saved(landing / WORKBOOKS[records[0]["seq"]])
                if first < dt.date(fy, 4, 1):
                    shutil.rmtree(landing)
                    return (
                        None,
                        f"the portal's edition is saved {first.isoformat()}, before FY{fy}: nothing landed",
                    )
        with open(landing / "retrieval.json", "x", encoding="utf-8") as fh:
            json.dump(
                {
                    "page": PAGE,
                    "method": FETCH_METHOD,
                    "retrieved_at": now.isoformat(timespec="seconds"),
                    "workbooks": sorted(records, key=lambda r: r["seq"]),
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
        [day] = editions(landing).values()
        if fiscal_year_of(day) != fy:
            raise Refused(f"the edition is saved {day.isoformat()}, not in FY{fy}")
        target = folder / day.isoformat()
        if target.exists():
            raise Refused(f"{target}: exists; nothing overwritten")
        os.replace(landing, target)
    except BaseException:
        shutil.rmtree(landing, ignore_errors=True)
        raise
    return (
        target,
        f"landed the edition saved {day.isoformat()}, 47 workbooks and retrieval.json, in {target}",
    )


def main(argv=None, folder=FOLDER, client=None, now=None):
    """`folder`, `client` and `now` are the fetch's (the tests pass their own)."""
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument(
        "--fetch",
        action="store_true",
        help="land the portal's edition when one is due; no database",
    )
    p.add_argument(
        "--fiscal-year",
        type=int,
        help="the fiscal year, April to March (required but with --fetch)",
    )
    p.add_argument("--load", action="store_true", help="write the year (needs ALLOW_DB_WRITE=1)")
    args = p.parse_args(argv)
    if args.fetch:
        if args.fiscal_year is not None or args.load:
            p.error(
                "--fetch takes no --fiscal-year and no --load: it lands files and loads nothing"
            )
        try:
            _, said = fetch(folder, client, now)
        except Refused as e:
            print(f"[fit_setsubi] refused {e}; nothing landed", file=sys.stderr)
            return 1
        print(f"[fit_setsubi] {said}")
        return 0
    if args.fiscal_year is None:
        p.error("the argument --fiscal-year is required")
    if args.load and os.environ.get("ALLOW_DB_WRITE") != "1":  # before anything is read
        raise SystemExit(
            "[fit_setsubi] --load writes the database; set ALLOW_DB_WRITE=1 to mean it"
        )
    fy = args.fiscal_year
    try:
        found = year_end_editions().get(fy)
        if found is None:
            raise Refused(
                f"no complete edition of {FOLDER} is dated in FY{fy + 1}, so FY{fy} has no year-end edition"
            )
        where, edition = found
        rows, repeats = read_edition(where)
    except Refused as e:
        raise SystemExit(f"[fit_setsubi] refused: {e}") from None
    print(
        f"[fit_setsubi] FY{fy}: the edition in {where} saved {edition.isoformat()}, {len(rows)} rows, {repeats} identical repeats kept once"
    )
    parsed = by_prefecture(rows)
    for seq, (n, kw) in sorted(parsed.items()):
        print(f"  {seq:02d}  {n:7d} rows  {kw:14.1f} kW")
    if not args.load:
        stored = {int(s): (int(n), float(kw)) for s, n, kw in _db.rows(STORED_SQL, params=[fy])}
        differ = differing_prefectures(parsed, stored)
        n_stored = sum(n for n, _ in stored.values())
        print(
            f"[fit_setsubi] FY{fy}: {len(rows)} rows parsed, {n_stored} stored; "
            + (
                "equal by prefecture"
                if not differ
                else "differs in prefectures " + ", ".join(f"{s:02d}" for s in differ)
            )
        )
        return 0
    from dt.db import lock as _dblock

    _dblock.acquire_for_process("ingest_fit_setsubi_national")  # held until the process exits
    out = _db.psql(
        ["-v", "ON_ERROR_STOP=1"],
        input=load_script(fy, edition, rows).encode("utf-8"),
        capture_output=True,
    )
    if out.returncode:
        print(
            "[fit_setsubi] load failed:",
            out.stderr.decode("utf-8", "replace")[:400],
            file=sys.stderr,
        )
        return 1
    print(
        f"[fit_setsubi] FY{fy}: loaded {len(rows)} rows from the edition saved {edition.isoformat()}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
