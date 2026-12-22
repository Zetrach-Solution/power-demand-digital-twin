#!/usr/bin/env python3
"""Load the FY2024 power flow of the remaining five utility areas (TOHOKU, KANSAI, HOKKAIDO, HOKURIKU, OKINAWA)
into flow_measured, value for value.

The old utility_flow table is not carried over: its equipment_id was the device's name, so distinct circuits with the
same name collided (738,671 duplicate rows with differing values), an identity defect. The raw files tell devices apart
by column position, so parsing them again (scope_type#column position) restores a unique identity; that is the correct
repair, not a deduplication.

The parser is driven by labels: it reads the header rows by their label, not at fixed offsets, so one parser absorbs
every publisher's layout. It finds the number row, takes every row from there to the first data row (a timestamp) as
the header, keyed by label, and maps: voltage or primary voltage -> kv; secondary voltage -> kv_sec; line, substation,
equipment or circuit name -> name; positive flow direction -> dir; sending end and receiving end -> from/to, combined
into dir. (The labels themselves are matched in Japanese in parse_labeled.)

Values: a leading apostrophe and thousands separators are removed, a dash or an empty cell is NULL, and nothing is
estimated or interpolated."""

import csv
import datetime
import glob
import io
import json
import os
import re
import subprocess
import sys

import openpyxl

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[2])
from dt import db as _db
from dt.ingest import flow_reload
from dt.ingest import flow_source_hash as _fsh


def psql(sql, params=None):
    """Run one statement; `params` are bound into it by dt.db.bind (a sequence for %s, a mapping for %(name)s)."""
    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-tAc", _db.bind(sql, params)], capture_output=True)
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    return p.stdout.decode("utf-8", "replace").strip()


# The load's statements. Every value is bound (dt.db.bind through psql() above), never formatted into the text (#345);
# for the values a load passes, the bound text is the text the loader wrote before (tests/unit/test_flow_loader_binds.py).
# cjk-ok-begin: data
SOURCE_CATALOG_SQL = """INSERT INTO metadata.source_catalog(source_id,dataset_name,provider,tier,category,official_url,
        license,data_period,original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
      VALUES(%(sid)s,%(dataset)s,%(provider)s,'public','flow',%(official_url)s,%(licence)s,
        %(period)s,'csv',%(file_name)s,%(local_path)s,%(n_bytes)s,'shift_jis',
        %(download_date)s,'ingest_flow_measured_rest','raw values as published, nothing estimated; parsed by label; the raw parse repairs the identity defect of the old utility_flow (same-name collisions)')
      ON CONFLICT (source_id) DO UPDATE SET license=EXCLUDED.license, notes=EXCLUDED.notes, registered_at=now()"""
# cjk-ok-end
RAW_INGESTION_SQL = """INSERT INTO metadata.raw_ingestion
      (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
      VALUES(%(sid)s,'public_data','flow_measured',%(spec)s::jsonb,
        'dt/ingest/ingest_flow_measured_rest.py',%(git)s,'partial','ingest_flow_measured_rest',
        %(notes)s) RETURNING ingestion_id"""
N_ROWS_SQL = "SELECT count(*) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"
N_DEVICES_SQL = "SELECT count(DISTINCT equipment_id) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"


def source_catalog_statement(
    *,
    sid,
    util,
    fy,
    provider,
    official_url,
    licence,
    n_files,
    tag,
    local_path,
    n_bytes,
    download_date,
):
    """(query, params) of the source's metadata.source_catalog row."""
    # cjk-ok-begin: data
    return SOURCE_CATALOG_SQL, {
        "sid": sid,
        "dataset": f"{util}送配電 潮流実績 FY{fy}",
        "provider": provider,
        "official_url": official_url,
        "licence": licence,
        "period": f"FY{fy} ({fy}-04〜{fy + 1}-03)",
        "file_name": f"{n_files}ファイル({tag})",
        "local_path": local_path,
        "n_bytes": int(n_bytes),
        "download_date": str(download_date or "2026-07-16"),
    }
    # cjk-ok-end


def raw_ingestion_statement(*, sid, spec, git, fy):
    """(query, params) of the load's batch in metadata.raw_ingestion, status 'partial'."""
    return RAW_INGESTION_SQL, {
        "sid": sid,
        "spec": json.dumps(spec, ensure_ascii=False),
        "git": git,
        "notes": f"FY{fy} flow, raw parse",
    }


def fy_of(ts):
    return ts.year if ts.month >= 4 else ts.year - 1


_num = re.compile(r"^-?\d+(\.\d+)?$")


def clean(s):
    return (
        str(s).strip().lstrip("'").replace(",", "").replace(" ", "").replace("　", "")
        if s is not None
        else ""
    )


def val(x):
    s = clean(x)
    if s in ("", "−", "－", "—", "ー", "-", "‐", "―", "･", "※"):  # cjk-ok: data
        return None
    return float(s) if _num.match(s) else None


def kv_of(x):  # the number in a voltage cell: "500", "66kV" or a "voltage [kV]" value
    s = clean(x)
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


_TS = re.compile(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})\s+(\d{1,2}):(\d{2})")


def ts_of(x):
    # Not clean(): it removes spaces, which breaks "2024/4/1 1:00". Only quotes are stripped here.
    s = str(x).strip().lstrip("'").strip('"') if x is not None else ""
    m = _TS.match(s)
    if not m:
        return None
    y, mo, d, h, mi = map(int, m.groups())
    try:
        return (
            datetime.datetime(y, mo, d, h, mi)
            if h < 24
            else datetime.datetime(y, mo, d, 0, mi) + datetime.timedelta(days=1)
        )
    except ValueError:
        return None


# Labels of Hokuriku's files before FY2023: the number row ("line number", "substation number") and the name row ("name").
_NUMBER_ROW = ("\u9001\u96fb\u7dda\u756a\u53f7", "\u5909\u96fb\u6240\u756a\u53f7")
_NAME_ROW = "\u540d\u79f0"

# The publishers' csv files are Windows' Shift_JIS, code page 932: their labels use its NEC row (circled digits, the
# numero sign), which strict Shift_JIS decoded to replacement characters. Their values decode alike either way.
# A file that starts with the UTF-8 byte order mark is UTF-8, whatever the publisher's other files use: Tohoku's FY2025
# files mostly are, and read as Shift_JIS their labels decoded to replacement characters, so transformers were typed as
# lines with no name and most line files gave no device at all.
_UTF8_BOM = b"\xef\xbb\xbf"


def _encoding_of(head, default):
    return "utf-8-sig" if head.startswith(_UTF8_BOM) else default


def parse_labeled(fp, enc="cp932", rows=None):
    """Parse by label, absorbing every publisher's header layout: [(etype,col,no,name,kv,kv_sec,dir,series)]."""
    if (
        rows is None
    ):  # given for a csv read from inside an archive (zip_member_rows); fp then names the member
        with open(fp, "rb") as f:
            enc = _encoding_of(f.read(len(_UTF8_BOM)), enc)
        with open(fp, encoding=enc, errors="replace") as f:
            rows = list(csv.reader(f))
    # find the number row
    hi = None
    for i, r in enumerate(rows[:12]):
        c0 = clean(r[0]) if r else ""
        # the number row ends in "No"/"No." or is labelled "abbreviation" (Kansai's 154more file); unit and note rows are not
        if c0.endswith(("No", "No.", "No．")) or c0 == "略号":  # cjk-ok: data
            hi = i
            break
    if hi is None:
        for i, r in enumerate(rows[:12]):
            if r and "No" in clean(r[0]):
                hi = i
                break
    # Hokuriku's files before FY2023 (choryuYYYY.csv, juyouYYYY.csv) label the row "line number" and "substation
    # number" (_NUMBER_ROW, as escapes for the language rule). Tried only after the two passes above, so every
    # file those passes find keeps the row it had.
    if hi is None:
        for i, r in enumerate(rows[:12]):
            if r and clean(r[0]).endswith(_NUMBER_ROW):
                hi = i
                break
    if hi is None:
        return []
    # the header: from the number row to the row before the first data row (a timestamp)
    di = None
    for i in range(hi + 1, min(hi + 10, len(rows))):
        if rows[i] and ts_of(rows[i][0]) is not None:
            di = i
            break
    if di is None:
        return []
    hdr = {}
    for i in range(hi, di):
        lab = clean(rows[i][0])
        hdr[lab] = rows[i]

    def find(*keys):
        for k, v in hdr.items():
            if any(x in k for x in keys):
                return v
        return None

    r_no = rows[hi]
    r_kv = find("一次電圧") or find("電圧")  # cjk-ok: data
    r_kv2 = find("二次電圧")  # cjk-ok: data
    r_nm = find("送電線名", "変電所名", "設備名", "線路名")  # cjk-ok: data
    if r_nm is None:
        r_nm = find(_NAME_ROW)  # the files before FY2023 label their name row "name"
    r_dir = find("潮流正方向")  # cjk-ok: data
    r_fr, r_to = find("送電端"), find("受電端")  # cjk-ok: data
    # A transformer file is recognised by what it carries, not by how its No-row is worded:
    #   Kansai's 01_chouryu_Tr_2024_154more.csv labels that row "abbreviation" (not "substation No"), so the label
    #   test alone typed its 130 transformers as lines. A secondary-voltage row with values is
    #   something only a transformer file has.
    has_kv2 = r_kv2 is not None and any(kv_of(x) is not None for x in r_kv2[1:])
    is_tr = "変電所No" in clean(r_no[0]) or has_kv2  # cjk-ok: data
    is_tr = is_tr or clean(r_no[0]).endswith(
        _NUMBER_ROW[1]
    )  # "substation number": the files before FY2023
    data = rows[di:]
    out = []
    for c in range(1, len(r_no)):
        no = clean(r_no[c]) if c < len(r_no) else ""
        if not no:
            continue
        name = clean(r_nm[c]) if (r_nm is not None and c < len(r_nm)) else ""
        kv = kv_of(r_kv[c]) if (r_kv is not None and c < len(r_kv)) else None
        kv2 = kv_of(r_kv2[c]) if (r_kv2 is not None and c < len(r_kv2)) else None
        if r_dir is not None and c < len(r_dir):
            direction = clean(r_dir[c])
        elif r_fr is not None and r_to is not None and c < len(r_fr) and c < len(r_to):
            direction = f"{clean(r_fr[c])}→{clean(r_to[c])}"  # sending end -> receiving end is the positive direction
        else:
            direction = ""
        # equipment type: a substation-number file or a name containing "transformer" is a transformer, else a line
        etype = "transformer" if (is_tr or "変圧器" in name) else "line"  # cjk-ok: data
        series = []
        for r in data:
            if not r:
                continue
            t = ts_of(r[0])
            if t is None:
                continue
            series.append((t, val(r[c]) if c < len(r) else None))
        if etype != "transformer" and kv2 is not None:
            raise ValueError(
                f"{os.path.basename(fp)}: column {c} ({no}) has a secondary voltage {kv2} but is typed {etype!r}"
            )
        out.append((etype, c, no, name, kv, kv2, direction, series))
    return out


# OKINAWA's workbooks before FY2024, as escapes (the language rule). In English: _OK_DATE "date", _OK_DATETIME "date and
# time", _OK_LINE "transmission line", _OK_SUB "substation", _OK_ARROW the arrow between a flow's two ends.
_OK_DATE, _OK_DATETIME = "\u65e5\u4ed8", "\u65e5\u6642"
_OK_LINE, _OK_SUB, _OK_ARROW = "\u9001\u96fb\u7dda", "\u5909\u96fb\u6240", "\u2192"
_OK_NUMBER = re.compile(r"^(?:No\.?\s*)?(\(\d+\)|\d+(?:\s*-\s*\d+)?)\s*(.*)$")


def _ok_key(s):
    return re.sub(r"\s+", "", str(s or "")).replace("\u3000", "")


def parse_okinawa_xlsx(fp):
    """OKINAWA's workbooks before FY2024: tyoryujisseki_*.xlsx (the backbone, FY2019 to FY2023) and tyoryu_YYYY.xlsx (the
    local system, FY2022 and FY2023). Same output as parse_labeled: [(etype, col, no, name, kv, kv_sec, direction, series)].

    A data sheet is one whose header row starts with "date"; its name says lines or substations (the substations' flows
    are typed transformer, as the FY2024 files type them). Every column after the hour is a device, except a "date and
    time" column (FY2021 on). The device number is in the row above the header where there is one (tyoryu: "(20) -1"),
    otherwise in the header cell ("(1)<name>" in FY2019, "No.(1)" after). An hour is the date in column A and the time in
    column B; where column B holds a date and time instead (tyoryu), that value rounded to the nearest hour, because the
    publisher's values sit up to a second below it (22:59:59.9 for 23:00); a value a minute or more off stops the parse.
    The list sheets give kV, secondary kV, the flow's direction and, where the header has a number only, the name; a
    column takes them only when its number, and its name where the header gives one, match exactly one list row (tyoryu
    repeats a number across transformers)."""
    wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
    sheets = {sh: [list(r) for r in wb[sh].iter_rows(values_only=True)] for sh in wb.sheetnames}
    wb.close()
    listed = []  # (etype, number, name key, kv, kv_sec, direction, name)
    for _sh, rows in sheets.items():
        if any(r and isinstance(r[0], str) and r[0].strip() == _OK_DATE for r in rows[:10]):
            continue
        etype = None
        for r in rows:
            a = str(r[0]).strip() if r and r[0] is not None else ""
            if a.endswith("No."):
                etype = "line" if _OK_LINE in a else "transformer" if _OK_SUB in a else None
                continue
            if (
                etype is None
                or not a
                or a.startswith("\u203b")
                or len(r) < 4
                or not isinstance(r[3], str)
            ):
                continue
            if etype == "line":
                ends = [str(x).strip() for x in r[4:7] if x is not None]
                direction = (
                    "".join(ends)
                    if len(ends) == 3 and ends[1] == _OK_ARROW
                    else (ends[0] if ends else None)
                )
                listed.append((etype, a, _ok_key(r[3]), val(r[1]), None, direction, r[3].strip()))
            else:
                listed.append((etype, a, _ok_key(r[3]), val(r[1]), val(r[2]), None, r[3].strip()))
    out, types_seen = [], set()
    for sh, rows in sheets.items():
        h = next(
            (
                i
                for i, r in enumerate(rows[:10])
                if r and isinstance(r[0], str) and r[0].strip() == _OK_DATE
            ),
            None,
        )
        if h is None:
            continue
        etype = "line" if _OK_LINE in sh else "transformer" if _OK_SUB in sh else None
        if etype is None or etype in types_seen:
            raise ValueError(
                f"{os.path.basename(fp)} sheet {sh!r}: not one data sheet per equipment type"
            )
        types_seen.add(etype)
        hdr, above = rows[h], (rows[h - 1] if h > 0 else [])
        numbered_above = any(isinstance(x, str) and x.strip() for x in above[2:])
        stamps = []
        for r in rows[h + 1 :]:
            a, b = (r[0] if r else None), (r[1] if r and len(r) > 1 else None)
            if isinstance(a, datetime.datetime) and isinstance(b, datetime.time):
                stamps.append(datetime.datetime.combine(a.date(), b))
            elif isinstance(b, datetime.datetime):
                t = (b + datetime.timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
                if abs((b - t).total_seconds()) >= 60:
                    raise ValueError(
                        f"{os.path.basename(fp)} sheet {sh!r}: {b} is not within a minute of an hour"
                    )
                stamps.append(t)
            elif a is None and b is None:
                stamps.append(None)
            else:
                raise ValueError(
                    f"{os.path.basename(fp)} sheet {sh!r}: a row with {a!r}, {b!r} where a date and an hour belong"
                )
        for c in range(2, len(hdr)):
            cell = str(hdr[c]).strip() if hdr[c] is not None else ""
            if not cell or cell == _OK_DATETIME:
                continue
            if numbered_above:
                no, name = str(above[c]).strip(), cell
            else:
                m = _OK_NUMBER.match(cell)
                if not m:
                    raise ValueError(
                        f"{os.path.basename(fp)} sheet {sh!r} column {c}: no device number in {cell!r}"
                    )
                no, name = m.group(1), m.group(2).strip()
            hits = [
                x
                for x in listed
                if x[0] == etype and x[1] == no and (not name or x[2] == _ok_key(name))
            ]
            kv, kv_sec, direction = (
                (hits[0][3], hits[0][4], hits[0][5]) if len(hits) == 1 else (None, None, None)
            )
            name = name or (
                hits[0][6] if len(hits) == 1 else ""
            )  # a header with a number only: the list's name
            series = [
                (ts, val(r[c]) if c < len(r) else None)
                for ts, r in zip(stamps, rows[h + 1 :], strict=False)
                if ts is not None
            ]
            out.append(
                (
                    etype,
                    c,
                    no,
                    name,
                    int(kv) if kv else None,
                    int(kv_sec) if kv_sec else None,
                    direction or "",
                    series,
                )
            )
    return out


# HOKKAIDO's archives (tide_results_*.zip) each hold one folder with one csv per fiscal year, named as the FY2024 files
# are: jisseki_<scope>_<kind>_<fiscal year>_<token>.csv. Their FY2024 members are byte for byte the FY2024 files loaded
# (2026-10-30, all 26), so a member of another year takes the scope its name gives, as those files did.
_ZIP_MEMBER = re.compile(r"jisseki_[a-z]+\d+_(?:line|tr|linetr)_(\d{4})_\d{2}\.csv")


def zip_members(fp, fiscal_year):
    """[(member file name, bytes)] of the archive's members for one fiscal year, read in memory and never unpacked to disk.
    SystemExit when a member is not a yearly flow file of that form, or when the archive holds none of the year."""
    import zipfile

    out = []
    with zipfile.ZipFile(fp) as z:
        for info in z.infolist():
            name = os.path.basename(info.filename)
            if info.is_dir() or not name:
                continue
            m = _ZIP_MEMBER.fullmatch(name)
            if not m:
                raise SystemExit(
                    f"{os.path.basename(fp)}: member {name!r} is not a yearly flow file"
                )
            if int(m.group(1)) == fiscal_year:
                out.append((name, z.read(info)))
    if not out:
        raise SystemExit(f"{os.path.basename(fp)}: no member for FY{fiscal_year}")
    return out


def zip_member_rows(data, enc="cp932"):
    """A member's csv rows, decoded as io.open decodes a file on disk (the same newline handling and replacement)."""
    return list(
        csv.reader(
            io.TextIOWrapper(io.BytesIO(data), encoding=_encoding_of(data, enc), errors="replace")
        )
    )


def parsed_units(fp, fiscal_year):
    """[(name the scope is taken from, parse output)] for one declared file: a zip gives one unit per member of the year,
    a workbook or a csv one unit under its own name."""
    fn = os.path.basename(fp)
    if fp.endswith(".zip"):
        return [
            (name, parse_labeled(name, rows=zip_member_rows(data)))
            for name, data in zip_members(fp, fiscal_year)
        ]
    return [(fn, parse_okinawa_xlsx(fp) if fp.endswith(".xlsx") else parse_labeled(fp))]


def declared_page(util, fy):
    """The publisher page for (utility, fiscal year), read from data/flow_sources.yaml, the one declaration
    of the raw flow sources, so the URL recorded in metadata.source_catalog is derived from it, not
    typed a second time here. Only HOKURIKU is derived so far; the other four are still literals
    below and move to the declaration as their blocks are added."""
    import yaml

    with open(f"{ROOT}/data/flow_sources.yaml", encoding="utf-8") as fh:
        hits = [
            x
            for x in yaml.safe_load(fh)["sources"]
            if x["utility"] == util and x["fiscal_year"] == fy
        ]
    if len(hits) != 1:
        sys.exit(f"[rest] {util} FY{fy} is not declared exactly once in data/flow_sources.yaml")
    return hits[0]["official_page"]


REGIONS = {  # utility area: (glob pattern, publication_tag, provider, official_url)
    "TOHOKU": (
        "data/tohoku/raw/jisseki_*_2024_02.csv",
        "2024_02",
        "東北電力ネットワーク",  # cjk-ok: data
        "https://nw.tohoku-epco.co.jp/consignment/system/demand/",
    ),
    "KANSAI": (
        "data/kansai/raw/*.csv",
        "2024_06",
        "関西電力送配電",  # cjk-ok: data
        "https://www.kansai-td.co.jp/consignment/disclosure/distribution-equipment/index.html",
    ),
    "HOKKAIDO": (
        "data/hokkaido/raw/fy2024/jisseki_*_2024_01.csv",
        "2024_01",
        "北海道電力ネットワーク",  # cjk-ok: data
        "https://www.hepco.co.jp/network/con_service/public_document/bid_info.html",
    ),
    "HOKURIKU": (
        "data/hokuriku/raw/*.csv",
        "fy2024",
        "北陸電力送配電",  # cjk-ok: data
        declared_page("HOKURIKU", 2024),
    ),
    "OKINAWA": (
        "data/okinawa/raw/tyoryu_2024_*.csv",
        "2024",
        "沖縄電力",  # cjk-ok: data
        "https://www.okiden.co.jp/business-support/service/juyo-and-sohaiden/index.html",
    ),
}


def scope_of(fn):
    m = re.search(r"(kikan\d*|local\d*|tyoryu_?\d*)(?:_([a-z]+))?", fn)
    # The whole stem, never a prefix of it: equipment_id is scope + type + column position, so two
    # files whose names share their first 20 characters would have received the same scope and
    # silently shared ids at equal column positions (Kansai's 01_chouryu_Tr_2024.csv and
    # 01_chouryu_Tr_2024_154more.csv were kept apart only by one surviving character).
    # A tier with no number is followed by the name that tells the files apart, unless that is the kind
    # (Hokuriku's FY2023 jisseki_local_fukui_line_2023.csv, _ishikawa_ and _toyama_ all gave "local", so
    # 1,370,304 rows collided on (equipment_id, ts) and were dropped as duplicates). Kansai's
    # jisseki_local_line_2024_06.csv keeps "local": every FY2024 file keeps the scope it was loaded with.
    # Hokuriku's choryuYYYY.csv (lines) and juyouYYYY.csv (substations), FY2019 to FY2022, both tiers in one file:
    # the publisher's name without its year, so the scope carries no year (CLAUDE.md rule 6).
    old = re.fullmatch(r"(choryu|juyou)20\d\d\.csv", fn)
    if old:
        return old.group(1)
    # Okinawa's workbooks before FY2024 (parse_okinawa_xlsx): tyoryujisseki_*.xlsx (the backbone) and tyoryu_YYYY.xlsx (the
    # local system), named for the publisher's kind of workbook without the year or publication token
    book = re.fullmatch(r"(tyoryujisseki|tyoryu)_\d{4,6}\.xlsx", fn)
    if book:
        return f"{book.group(1)}_book"
    if not m:
        return os.path.splitext(fn)[0]
    return (
        m.group(1)
        if not m.group(2) or m.group(2) in ("line", "tr", "linetr")
        else f"{m.group(1)}_{m.group(2)}"
    )


def names_another_year(fn, fy):
    """True when a file name carries a four-digit year (20xx) other than the one being loaded. The FY2024
    globs (data/kansai/raw/*.csv, data/hokuriku/raw/*.csv) are not specific to a year, so a FY2025 file
    left in the same directory would otherwise be loaded as FY2024; only the manifest check stood in its way."""
    return any(y != str(fy) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", fn))


from dt.ingest import flow_declaration as _decl


def main():
    """The load: everything that reads sys.argv, runs git, takes the writer lock or touches the database. Importing the module does none of it (Zetrach-Solution/power-grid-dt-history#970)."""
    sys.stdout.reconfigure(encoding="utf-8")
    _MANIFEST = _fsh.load_manifest(ROOT)
    GIT = (
        subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True)
        .stdout.decode()
        .strip()
    )
    if not GIT:
        # raw_ingestion.git_commit says which code produced a batch; refuse to write one that cannot say (IWA-155).
        print("[ABORT] git rev-parse failed: refusing to write a batch with no git_commit recorded")
        sys.exit(1)
    _DIRTY = (
        subprocess.run(
            ["git", "-C", ROOT, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    if _DIRTY:
        # a commit recorded for a tree that differs from it is not the code that ran
        print(
            "[ABORT] tracked files differ from HEAD; run from a clean tree at the commit to be recorded:\n"
            + _DIRTY
        )
        sys.exit(1)
    # FY2024 from the loader's own directories; any other year from its declaration
    FY = _decl.fiscal_year_arg(sys.argv[1:])
    ARGS = _decl.strip_fiscal_year_arg(sys.argv[1:])
    # --stage: the rows go to the audit table (dt/ingest/flow_publish.py publishes them)
    STAGE = _decl.stage_arg(sys.argv[1:])
    from dt.db import lock as _dblock

    _dblock.acquire_for_process(
        "ingest_flow_measured_rest"
    )  # a reload excludes the gate and other writers (IWA-150)
    ONLY = [a.upper() for a in ARGS] if ARGS else None
    if ONLY and [n for n in ONLY if n not in REGIONS]:
        sys.exit(
            f"[rest] unknown utility {[n for n in ONLY if n not in REGIONS]}; this script loads {sorted(REGIONS)}"
        )
    for util, (pat, tag, prov, url) in REGIONS.items():
        if ONLY and util not in ONLY:
            continue
        files = sorted(glob.glob(f"{ROOT}/{pat}"))
        files = [f for f in files if not re.search(r"capa|sys_capa", os.path.basename(f))]
        files = [f for f in files if not names_another_year(os.path.basename(f), FY)]
        files, _block, _ddate = _decl.files_for(util, FY, files, stage=STAGE)
        local_dir = os.path.dirname(pat)
        if _block is not None:
            tag = _block.get("publication_tag") or f"FY{FY}"
            url = _block["official_page"]
            local_dir = f"data/{_block['fetch_dir']}"
        if not files:
            print(f"  [{util}] no raw files, skipped")
            continue
        # full sha256 from the bytes on disk, checked against data/MANIFEST.yaml; a file the manifest does not
        # vouch for stops the load before anything is written
        file_sha = {fp: _fsh.verified_sha256(fp, ROOT, _MANIFEST) for fp in files}
        ul = util.lower()
        sid = f"tso_flow_{ul}_fy{FY}"
        # the publisher's terms as declared (page, read time, sha256, clause), never a string of the loader's own
        lic = _decl.licence(_decl.load(), util)
        tot = sum(os.path.getsize(f) for f in files)
        psql(
            *source_catalog_statement(
                sid=sid,
                util=util,
                fy=FY,
                provider=prov,
                official_url=url,
                licence=lic,
                n_files=len(files),
                tag=tag,
                local_path=local_dir,
                n_bytes=tot,
                download_date=_ddate,
            )
        )
        # an archive's members read for this year are recorded with the batch; each row's source file is the archive itself,
        # whose sha256 the manifest vouches for
        _members = {
            os.path.basename(fp): [n for n, _ in zip_members(fp, FY)]
            for fp in files
            if fp.endswith(".zip")
        }
        spec = {
            "utility": util,
            "fiscal_year": FY,
            "publication_tag": tag,
            "n_files": len(files),
            "fidelity": "raw wide→long·label-driven·no estimation",
            "identity": "scope_type#colidx (avoids the old same-name collisions)",
        }
        if _members:
            spec["zip_members"] = _members
        # the declared date corrections, in full: a corrected row's publisher label is its timestamp less shift_years
        _corr = _decl.date_corrections(_block)
        if _corr:
            spec["date_corrections"] = [
                {k: e[k] for k in _decl.CORRECTION_FIELDS} for e in _corr.values()
            ]
        bid = re.search(
            r"\d+",
            psql(*raw_ingestion_statement(sid=sid, spec=spec, git=GIT, fy=FY)),
        ).group()
        flow_reload.track_batch(
            psql, bid
        )  # a batch that does not finish is marked 'failed' on the way out
        rows_out = []
        n_redated = 0
        for fp in files:
            fn = os.path.basename(fp)
            sha = file_sha[fp]
            for unit, parsed in parsed_units(fp, FY):
                # a correction is declared per file and counted per call; an archive's members are parsed one by one, so a
                # correction on an archive would be counted against each member. None is declared; refuse one until it is
                if unit != fn and fn in _corr:
                    sys.exit(f"[rest] {fn}: a date correction on an archive is not supported")
                parsed, n_moved = _decl.correct_dates(_block, fn, parsed)
                if n_moved:
                    print(f"    {fn}: {n_moved:,} rows re-dated by the declared correction")
                n_redated += n_moved
                sc = scope_of(unit)
                for etype, cidx, no, name, kv, kv2, direction, series in parsed:
                    eid = f"{sc}_{etype}#{cidx}"
                    for ts, v in series:
                        rows_out.append(
                            (
                                util,
                                fy_of(ts),
                                etype,
                                eid,
                                ts.strftime("%Y-%m-%d %H:%M:%S"),
                                "" if v is None else repr(v),
                                no,
                                name,
                                "" if kv is None else kv,
                                "" if kv2 is None else kv2,
                                direction,
                                sc,
                                fn,
                                tag,
                                sha,
                                bid,
                            )
                        )
        if _corr:
            print(f"    date corrections: {n_redated:,} rows re-dated in all")
        # one row per (equipment_id, ts); outside FY2024 a repeat is collapsed only when it is identical (flow_reload)
        ded, nd, dsha = flow_reload.collapse_duplicates(rows_out, FY)
        if nd:
            print(f"    collapsed {nd:,} repeated (equipment_id, ts) rows; sha256 {dsha}")
        # one transaction; only the leaves these rows belong to are replaced; the is_lt_truth set is carried
        # over and verified in both directions (dt/ingest/flow_reload.py); any difference rolls back
        years, n_flag = flow_reload.run_reload(
            _db,
            util,
            ded,
            FY,
            after_sql="" if STAGE else flow_reload.finish_sql(sid, bid, util),
            stage=STAGE,
        )
        flow_reload.batch_succeeded(bid)  # the reload committed the batch's success with the rows
        print(
            f"    reloaded FY{years}; {n_flag} flagged (fiscal_year, equipment_id) pairs carried and verified"
        )
        n = psql(N_ROWS_SQL, [util, FY])
        ne = psql(N_DEVICES_SQL, [util, FY])
        print(
            f"  [{util}] batch#{bid} devices={ne} x rows={int(n):,} ({len(files)} files){f' duplicates removed: {nd}' if nd else ''}"
        )

    print("\n===== flow_measured, all utilities =====")
    print(
        psql("""SET max_parallel_workers_per_gather=0;
  SELECT utility||' FY'||fiscal_year||': devices '||n_eq||' rows '||to_char(nr,'FM999,999,999')||' '||p1||'..'||p2 FROM (
    SELECT utility,fiscal_year,count(DISTINCT equipment_id) n_eq,count(*) nr,min(ts)::date p1,max(ts)::date p2
    FROM public_data.flow_measured GROUP BY 1,2) z ORDER BY utility,fiscal_year""")
    )


if __name__ == "__main__":
    main()
