#!/usr/bin/env python3
"""Load seven utilities' published available-capacity lists into public_data.<area>_syscapa (IWA-95).

These tables are the "L1" layer that dt/foundation/build_canonical_roster.py builds
the substation register from (sections P3c-P3i). Until 2026-09-12 their only loaders
were the archive's legacy ingest_<area>_official_roster.py scripts (b8 era), so the
base of the station-count ladder could not be rebuilt from this repository.

What is ported, and what is not. Each legacy script did three things: (1) parse the
published files into its syscapa table; (2) compare that table with the register and
write a roster diff; (3) edit lab_data.substation_master directly (UPDATE, INSERT) and,
in several areas, DELETE canonical.edge, flow and topology rows. Only (1) is here,
with its parsing unchanged. (2) and (3) are superseded: the register is now built
from these tables by build_canonical_roster.py, and bringing (3) back would bring back
direct, destructive writes to the register.

The default is a check, and it writes nothing: rebuild every table from the published
files, compare the rebuild with the live table row for row (a multiset, and a sha256
of the sorted rows), and with the fingerprint recorded in
dt/ingest/official_syscapa_fingerprint.json. It refuses to call anything identical
when an input file is missing or a rebuild has no rows: 0 rows against 0 rows is not
a proof. NULL and '' are told apart, and the live column list is compared with COLS.

Inputs. Each area's published files are counted, exactly EXPECTED_FILES and no more
(an extra file would be parsed too, and its rows written twice), and each is hashed
against data/MANIFEST.yaml. A file that is missing, extra, or not the one the manifest
recorded makes the rebuild untrustworthy: check mode says so, and --apply refuses.

Writing (--apply, with ALLOW_DB_WRITE=1):
  - is refused in code until IWA-109 lands, unless --ack-iwa-109 is given (see Row
    order below). Remove the guard and the flag once Zetrach-Solution/power-grid-dt-history#51 has merged;
  - checks every requested area before writing any, and refuses them all if one has a
    problem: missing, extra or changed inputs, an empty rebuild, or a rebuild that is not
    the recorded fingerprint (--new-fingerprint writes a changed one deliberately; then
    record it with --fingerprint);
  - shows the difference against the live table first, then writes every area in one
    explicit transaction (BEGIN; DELETE; COPY; ...; COMMIT). Each table is kept and its
    rows replaced, unlike the legacy scripts' DROP, so grants survive. A missing table
    stops the run at the read before the write, so nothing here creates one;
  - needs a role that may write these tables. migrate_018 gives pgdt_platform no write
    on any of them, so --apply is the project lead's to run, or a grant to decide.

Row order. "Same rows" is not "same result": every syscapa reader in
build_canonical_roster.py keeps the first row it sees with no ORDER BY, and DELETE
then COPY need not keep the physical order. So until IWA-109 is fixed, rewriting a live
table can change the register, and --apply refuses without --ack-iwa-109.

The published files are under <repository>/data (not in git; hashed in
data/MANIFEST.yaml). A worktree has only the tracked part of data/, not these files;
DT_DATA_DIR points at a checkout that has them.

    python -m dt.ingest.ingest_official_syscapa                    check all seven
    python -m dt.ingest.ingest_official_syscapa --area tohoku      check one
    ALLOW_DB_WRITE=1 python -m dt.ingest.ingest_official_syscapa --apply --ack-iwa-109 --area tohoku
"""

import argparse
import collections
import csv
import functools
import glob
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import unicodedata
import zipfile

from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
FINGERPRINT = pathlib.Path(__file__).with_name("official_syscapa_fingerprint.json")
COLS = [
    "area_no",
    "station_no",
    "station_name",
    "v_pri_kv",
    "v_sec_kv",
    "n_banks",
    "equip_cap_mw",
    "op_cap_mw",
    "yoso_mw",
    "aki_mw",
    "aki_upper_mw",
]
MANIFEST = ROOT / "data" / "MANIFEST.yaml"  # tracked; hashes every file under data/
ROW_ORDER_GUARD = "IWA-109"  # remove, with --ack-iwa-109, once Zetrach-Solution/power-grid-dt-history#51 has merged
NULL = "<NULL>"  # how a NULL is rendered for comparison, so that NULL and '' differ

# Every write spelled out per table, so contract C23 can see it.
WRITES = {
    "chubu": (
        "DELETE FROM public_data.chubu_syscapa",
        "COPY public_data.chubu_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "hokkaido": (
        "DELETE FROM public_data.hokkaido_syscapa",
        "COPY public_data.hokkaido_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "hokuriku": (
        "DELETE FROM public_data.hokuriku_syscapa",
        "COPY public_data.hokuriku_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "kyushu": (
        "DELETE FROM public_data.kyushu_syscapa",
        "COPY public_data.kyushu_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "okinawa": (
        "DELETE FROM public_data.okinawa_syscapa",
        "COPY public_data.okinawa_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "shikoku": (
        "DELETE FROM public_data.shikoku_syscapa",
        "COPY public_data.shikoku_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
    "tohoku": (
        "DELETE FROM public_data.tohoku_syscapa",
        "COPY public_data.tohoku_syscapa FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')",
    ),
}
AREAS = tuple(WRITES)

# The published files each area reads, as hashed in data/MANIFEST.yaml on 2026-09-12.
_CHUBU = ("nagoya", "okazaki", "shizuoka", "mie", "gifu", "nagano")
_OKINAWA = (
    ("con_res_map01_03", "M1", True),
    ("con_res_map02_02", "M2T", True),
    ("con_res_map02_03", "M2D", True),
    ("con_res_map03_02", "M3", True),
    ("con_res_map03_03", "M3T", True),
    ("con_res_map01_02", "M1V", False),
)
EXPECTED_FILES = {
    "chubu": 6,
    "hokkaido": 24,
    "hokuriku": 3,
    "kyushu": 1,
    "okinawa": 6,
    "shikoku": 4,
    "tohoku": 7,
}


def data_dir():
    return pathlib.Path(os.environ.get("DT_DATA_DIR") or ROOT / "data")


def input_files(area, data):
    """The published files `area` reads that exist under `data`."""
    if area == "chubu":
        paths = [data / f"chubu/published_official/{a}_ichiran.zip" for a in _CHUBU]
    elif area == "kyushu":
        paths = [data / "kyushu/published/kyuden_henatsuki_csv.zip"]
    elif area == "okinawa":
        paths = [data / f"okinawa/published/{fn}.csv" for fn, _, _ in _OKINAWA]
    else:
        tr = "Tr" if area == "hokkaido" else "tr"
        return sorted(
            pathlib.Path(p)
            for p in glob.glob(str(data / f"{area}/published/sys_capa_local*_{tr}_*.csv"))
        )
    return [p for p in paths if p.exists()]


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@functools.lru_cache(maxsize=1)
def manifest_files():
    """{path under data/: sha256} from data/MANIFEST.yaml, or {} when it is absent."""
    import yaml

    if not MANIFEST.exists():
        return {}
    files = (yaml.safe_load(MANIFEST.read_text(encoding="utf-8")) or {}).get("files") or {}
    return {p: v[1] for p, v in files.items()}


def _count_problem(area, n):
    e = EXPECTED_FILES[area]
    if n < e:
        return f"{n} of {e} published files found"
    if n > e:
        return f"{n} published files found, {e} expected: the extra ones would be parsed and written too"
    return None


def file_problems(area, data):
    """Why `area`'s published files cannot be trusted: a wrong count, or a file that is not
    in data/MANIFEST.yaml or differs from its recorded sha256. [] when they are the recorded ones."""
    files = input_files(area, data)
    out = []
    c = _count_problem(area, len(files))
    if c:
        out.append(f"{c} under {data}")
    man = manifest_files()
    for p in files:
        rel = pathlib.Path(p).relative_to(data).as_posix()
        if rel not in man:
            out.append(f"{rel} is not in data/MANIFEST.yaml (a new file?)")
        elif _sha256_file(p) != man[rel]:
            out.append(f"{rel} differs from its sha256 in data/MANIFEST.yaml")
    return out


def input_problems(area, data, rows):
    """Why a rebuild of `area` cannot be trusted, or [] when its inputs are the recorded ones
    and the rebuild has rows."""
    return file_problems(area, data) + ([] if rows else ["the rebuild has no rows"])


def rebuild(area, data):
    """(rows, problems). Unless exactly the expected number of files is there, nothing is parsed.

    Counting first matters for the areas with fixed file names (chubu, kyushu, okinawa),
    whose parsers would otherwise stop at the first missing file, and for the globbed
    ones, which would parse an extra file too. A file that differs from the manifest is
    still parsed, so check mode can show what changed; --apply refuses it.
    """
    if _count_problem(area, len(input_files(area, data))):
        return [], input_problems(area, data, [])
    rows = PARSERS[area](data)
    return rows, input_problems(area, data, rows)


# ── parsing: step 1 of each legacy loader, unchanged ───────────────────────────


def numv(s):
    s = (
        unicodedata.normalize("NFKC", str(s))
        .replace(",", "")
        .replace("―", "")
        .replace("－", "")
        .replace("-", "")
        .strip()
    )
    try:
        return float(s)
    except Exception:
        return None


def rawnum(s):
    s = (
        unicodedata.normalize("NFKC", str(s))
        .replace(",", "")
        .replace("―", "")
        .replace("－", "")
        .strip()
    )
    try:
        return float(s)
    except Exception:
        return None


def _header_row(lines):
    return next(i for i, l in enumerate(lines) if l and "変電所" in l[0])  # cjk-ok: data


def chubu(data):
    ACODE = {
        "nagoya": "NG",
        "okazaki": "OK",
        "shizuoka": "SZ",
        "mie": "ME",
        "gifu": "GF",
        "nagano": "NN",
    }
    rows = []
    for area in _CHUBU:
        zf = zipfile.ZipFile(data / f"chubu/published_official/{area}_ichiran.zip")
        for info in zf.infolist():
            name = info.filename.encode("cp437").decode("cp932", errors="replace")
            if "変電所" not in name:  # cjk-ok: data
                continue
            lines = list(csv.reader(io.StringIO(zf.read(info).decode("cp932", errors="replace"))))
            for l in lines[_header_row(lines) + 1 :]:
                if len(l) < 10 or not l[1].strip():
                    continue
                no = l[0].strip()
                nm = l[1].strip()
                nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
                v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
                yoso, aki = rawnum(l[8]), numv(l[9])
                if v1 is None:
                    continue
                rows.append((ACODE[area], no, nm, v1, v2, nb, eq, op, yoso, aki, None))
    return rows


def hokkaido(data):
    rows = []
    for f in input_files("hokkaido", data):
        area = re.search(r"local(\d+)_Tr", str(f)).group(1)
        lines = list(csv.reader(open(f, encoding="cp932", errors="replace")))
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 11 or not l[1].strip():
                continue
            no, nm = l[0].strip(), l[1].strip()
            nm = re.sub(r"(変電所|配電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
            yoso, aki, akiu = rawnum(l[8]), numv(l[9]), numv(l[10])
            if v1 is None:
                continue
            rows.append((f"L{area}", no, nm, v1, v2, nb, eq, op, yoso, aki, akiu))
    return rows


def hokuriku(data):
    rows = []
    for f in input_files("hokuriku", data):
        area = re.search(r"local(\d+)_tr", str(f)).group(1)
        lines = list(csv.reader(open(f, encoding="cp932", errors="replace")))
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 11:
                continue
            no = l[0].strip().lstrip("'").strip()
            nm = l[1].strip().lstrip("'").strip()
            if not nm:
                continue
            nm = re.sub(
                r"[\s\u3000]*\d+(?:\.\d+)?/\d+(?:\.\d+)?kV.*$", "", nm
            )  # a voltage pair (77/6kV) in the name
            nm = re.sub(r"[\s\u3000]*直配$", "", nm)  # cjk-ok: data
            nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
            yoso, aki, akiu = (
                rawnum(l[8]),
                numv(l[9]),
                None,
            )  # Hokuriku publishes one available-capacity column
            if v1 is None:
                continue
            rows.append((f"L{area}", no, nm, v1, v2, nb, eq, op, yoso, aki, akiu))
    return rows


def kyushu(data):
    zf = zipfile.ZipFile(data / "kyushu/published/kyuden_henatsuki_csv.zip")
    rows = []
    for name in zf.namelist():
        if not name.endswith(".csv"):
            continue
        base = unicodedata.normalize("NFKC", name.split("/")[-1])
        m = re.match(r"★\s*([0-9]+)", base)
        # cjk-ok-begin: data
        area = m.group(1) if m else ("離島" if "離島" in base else base.replace("_変圧器.csv", ""))
        # cjk-ok-end
        lines = list(csv.reader(io.StringIO(zf.read(name).decode("cp932", errors="replace"))))
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 11 or not l[1].strip():
                continue
            no = l[0].strip()
            nm = l[1].strip()
            nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
            yoso, aki, akiu = rawnum(l[8]), numv(l[9]), numv(l[10])
            if v1 is None:
                continue
            rows.append((area, no, nm, v1, v2, nb, eq, op, yoso, aki, akiu))
    return rows


def okinawa(data):
    rows = []
    for fn, area, has_cap in _OKINAWA:
        lines = list(
            csv.reader(
                open(data / f"okinawa/published/{fn}.csv", encoding="cp932", errors="replace")
            )
        )
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 4 or not l[1].strip():
                continue
            no = re.sub(r"\s+", "", l[0].strip())
            nm = l[1].strip()
            nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2 = numv(l[2]), numv(l[3])
            if v1 is None:
                continue
            if has_cap:
                nb, eq, op, aki = numv(l[4]), numv(l[5]), numv(l[6]), numv(l[8])
            else:
                nb = eq = op = aki = (
                    None  # map01_02 (intermediate stations) has no capacity columns
                )
            rows.append((area, no, nm, v1, v2, nb, eq, op, None, aki, None))
    return rows


def shikoku(data):
    rows = []
    for f in input_files("shikoku", data):
        area = re.search(r"local(\d+)_tr", str(f)).group(1)
        lines = list(csv.reader(open(f, encoding="cp932", errors="replace")))
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 11 or not l[1].strip():
                continue
            no, nm = l[0].strip(), l[1].strip()
            nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
            yoso, aki, akiu = rawnum(l[8]), numv(l[9]), numv(l[10])
            if v1 is None:
                continue
            rows.append((f"L{area}", no, nm, v1, v2, nb, eq, op, yoso, aki, akiu))
    return rows


def tohoku(data):
    rows = []
    for f in input_files("tohoku", data):
        area = re.search(r"local(\d+)_tr", str(f)).group(1)
        lines = list(csv.reader(open(f, encoding="cp932", errors="replace")))
        for l in lines[_header_row(lines) + 1 :]:
            if len(l) < 11:
                continue
            no = l[0].strip().lstrip("'").strip()
            nm = l[1].strip().lstrip("'").strip()
            if not nm:
                continue
            nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
            v1, v2, nb, eq, op = numv(l[2]), numv(l[3]), numv(l[4]), numv(l[5]), numv(l[6])
            yoso, aki, akiu = rawnum(l[8]), numv(l[9]), numv(l[10])
            if v1 is None:
                continue
            rows.append((f"L{area}", no, nm, v1, v2, nb, eq, op, yoso, aki, akiu))
    return rows


PARSERS = {
    "chubu": chubu,
    "hokkaido": hokkaido,
    "hokuriku": hokuriku,
    "kyushu": kyushu,
    "okinawa": okinawa,
    "shikoku": shikoku,
    "tohoku": tohoku,
}


# ── the rows as COPY stores them, and the check ────────────────────────────────


def tsv(rows):
    """The COPY payload: csv.writer with a tab, None as '' (which COPY ... NULL '' stores as NULL)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue()


def rendered(rows):
    """Each row as the table holds it after that COPY: fields joined by tabs, NULL as NULL."""
    return [
        "\t".join(NULL if f == "" else f for f in rec)
        for rec in csv.reader(io.StringIO(tsv(rows)), delimiter="\t")
    ]


def _q(sql):
    from dt import db as _db

    p = _db.psql(["-tA", "-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)
    return [
        l for l in p.stdout.decode("utf-8").splitlines() if l != ""
    ]  # psql on Windows ends lines \r\n


def table_rows_sql(area):
    """Every row of the area's table as text, NULL as NULL; the columns from COLS, the table checked as a plain name."""
    from dt.db import bind, sql
    from dt.ingest.flow_reload import plain_name

    sel = sql.SQL(" || E'\\t' || ").join(
        sql.SQL("coalesce({}::text, %(null)s)").format(sql.SQL(c)) for c in COLS
    )
    query = sql.SQL("SELECT {sel} FROM {table}").format(
        sel=sel, table=plain_name(f"public_data.{area}_syscapa")
    )
    return bind(query, {"null": NULL})


TABLE_COLUMNS_SQL = """SELECT column_name FROM information_schema.columns
                  WHERE table_schema = 'public_data' AND table_name = %s ORDER BY ordinal_position"""


def table_rows(area):
    return _q(table_rows_sql(area))


def table_columns(area):
    from dt.db import bind

    return _q(bind(TABLE_COLUMNS_SQL, [f"{area}_syscapa"]))


def sha(lines):
    return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()


def fingerprint():
    """{area: {"rows": n, "sha256": ...}} as recorded, or {} if the file is absent."""
    return json.loads(FINGERPRINT.read_text(encoding="utf-8")) if FINGERPRINT.exists() else {}


def verdict(mine, live, columns, problems, recorded=None):
    """(identical, reasons). Identical needs complete inputs, a non-empty rebuild, the same
    columns, the same rows, and, when a fingerprint is recorded, the recorded rows and sha."""
    reasons = list(problems)
    if columns != COLS:
        reasons.append(f"the live columns are {columns}, not {COLS}")
    cm, cl = collections.Counter(mine), collections.Counter(live)
    if not mine:
        reasons.append("0 rows rebuilt: nothing to compare")
    elif cm != cl:
        reasons.append(
            f"{sum((cm - cl).values())} row(s) only in the rebuild, {sum((cl - cm).values())} only in the table"
        )
    if recorded and (recorded.get("rows") != len(mine) or recorded.get("sha256") != sha(mine)):
        reasons.append(
            f"the rebuild ({len(mine)} rows, {sha(mine)[:12]}) is not the recorded fingerprint "
            f"({recorded.get('rows')} rows, {str(recorded.get('sha256'))[:12]}): the published files changed?"
        )
    return not reasons, reasons


def check(area, rows=None, data=None):
    """(identical, reasons, rebuilt rows, table rows, rebuild sha, table sha)."""
    data = data or data_dir()
    if rows is None:
        rows, _ = rebuild(area, data)
    mine, live = rendered(rows), table_rows(area)
    same, reasons = verdict(
        mine, live, table_columns(area), input_problems(area, data, rows), fingerprint().get(area)
    )
    return same, reasons, len(mine), len(live), sha(mine), sha(live)


def write_script(areas_rows):
    """One explicit transaction for every area: delete and copy each, then commit."""
    body = "".join(
        f"{WRITES[a][0]};\n{WRITES[a][1]};\n" + tsv(rows) + "\\.\n"
        for a, rows in areas_rows.items()
    )
    return "BEGIN;\n" + body + "COMMIT;\n"


def apply_refusals(areas_rows, data, new_fingerprint=False):
    """Every reason not to write, over all the requested areas; [] when all of them may be written."""
    fp, out = fingerprint(), []
    for area, rows in areas_rows.items():
        probs = input_problems(area, data, rows)
        rec = fp.get(area)
        if (
            rows
            and not new_fingerprint
            and (
                not rec or rec.get("rows") != len(rows) or rec.get("sha256") != sha(rendered(rows))
            )
        ):
            probs.append(
                "the rebuild is not the recorded fingerprint; pass --new-fingerprint to write it "
                "deliberately, then record it with --fingerprint"
            )
        out += [f"{area}: {p}" for p in probs]
    return out


def apply(areas_rows, data=None, ack_row_order=False, new_fingerprint=False):
    """Replace the rows of every given table in one transaction, or write nothing at all.

    Needs ALLOW_DB_WRITE=1, the IWA-109 acknowledgement, and for every area inputs that
    are the recorded ones, a non-empty rebuild and (unless new_fingerprint) the recorded
    fingerprint. Every area is checked before any is written.
    """
    if os.environ.get("ALLOW_DB_WRITE") != "1":
        raise SystemExit("[syscapa] writing needs ALLOW_DB_WRITE=1")
    if not ack_row_order:
        raise SystemExit(
            f"[syscapa] --apply is refused until {ROW_ORDER_GUARD} lands: build_canonical_roster.py "
            "keeps the first syscapa row it reads, with no ORDER BY, and DELETE then COPY need not "
            "keep the physical order, so rewriting a live table can change the register. "
            "--ack-iwa-109 overrides this, for a scratch database or once #51 has merged."
        )
    refusals = apply_refusals(areas_rows, data or data_dir(), new_fingerprint)
    if refusals:
        raise SystemExit(
            "[syscapa] refusing to write anything: "
            + "; ".join(refusals)
            + ". Every area is checked before any is written."
        )
    from dt import db as _db
    from dt.db import lock as _dblock  # a live write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("ingest_official_syscapa")
    _db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"],
        input=write_script(areas_rows).encode("utf-8"),
        strict=True,
        capture_output=True,
    )


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(
        description="Check, or with --apply load, the official syscapa tables."
    )
    ap.add_argument("--area", action="append", choices=AREAS, help="repeatable; default: all seven")
    ap.add_argument(
        "--apply", action="store_true", help="replace the table's rows (needs ALLOW_DB_WRITE=1)"
    )
    ap.add_argument(
        "--fingerprint",
        action="store_true",
        help="print the rebuilds' row counts and sha256 as JSON, to record; writes nothing",
    )
    ap.add_argument(
        "--ack-iwa-109",
        action="store_true",
        help="with --apply: IWA-109 (the roster's row order) has not landed; for a scratch database, "
        "or once #51 has merged",
    )
    ap.add_argument(
        "--new-fingerprint",
        action="store_true",
        help="with --apply: write a rebuild that is not the recorded fingerprint, deliberately",
    )
    a = ap.parse_args()
    if a.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        ap.error("--apply writes the database; set ALLOW_DB_WRITE=1 to mean it")
    if a.apply and not a.ack_iwa_109:
        ap.error(
            f"--apply is refused until {ROW_ORDER_GUARD} lands (the roster keeps the first syscapa row it "
            f"reads, with no ORDER BY); --ack-iwa-109 overrides it, for a scratch database or once #51 has merged"
        )
    data = data_dir()
    if a.fingerprint:
        out = {}
        for area in a.area or AREAS:
            rows, probs = rebuild(area, data)
            if probs:
                raise SystemExit(f"[syscapa] {area}: " + "; ".join(probs))
            out[area] = {"rows": len(rows), "sha256": sha(rendered(rows))}
        print(json.dumps(out, indent=1, sort_keys=True))
        return 0
    print(f"[syscapa] published files under {data}")
    bad, rebuilt = 0, {}
    for area in a.area or AREAS:
        rows, _ = rebuild(area, data)
        rebuilt[area] = rows
        same, reasons, n_mine, n_live, s_mine, s_live = check(area, rows, data)
        print(
            f"  {area:9} rebuilt {n_mine:5} rows  table {n_live:5} rows  {'IDENTICAL' if same else 'DIFFERENT'}  "
            f"sha256 {s_mine[:12]} / {s_live[:12]}"
        )
        for r in reasons:
            print(f"            {r}")
        bad += not same
    if a.apply:
        apply(
            rebuilt, data, a.ack_iwa_109, a.new_fingerprint
        )  # checks every area first; one transaction
        bad = 0
        for area, rows in rebuilt.items():
            same, reasons, n_mine, n_live, s_mine, s_live = check(area, rows, data)
            print(
                f"  {area:9} written; the table now has {n_live} rows, "
                f"{'identical to the rebuild' if same else 'NOT identical: ' + '; '.join(reasons)}"
            )
            bad += not same
    print(
        f"\n{'all identical' if not bad else f'{bad} table(s) not identical'}; "
        f"{'written' if a.apply else 'nothing written'}"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
