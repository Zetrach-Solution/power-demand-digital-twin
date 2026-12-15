#!/usr/bin/env python3
"""National FIT business-plan certifications, one row per facility: the base for method C, geocoding
business PV by street address (2026-07-10).

Source: fit-portal.go.jp/publicinfo (METI, on Salesforce Sites), one XLSX per prefecture, 47 in all,
fetched directly (a Referer header is required). Columns of the certified-facility sheet, as checked:
[1] facility ID, [6] generation type, [7] output kW, [8] representative address, [10] total PV module kW,
[11] first certification date.
Scope: solar rows only. The portal's list leaves out solar under 20 kW (its own words, checked
2026-10-25), so small rooftop systems are absent and the table is in practice business PV. This
docstring said under 10 kW until 2026-10-25, which was wrong.
Stored: data/fit_setsubi/{pref_seq}.xlsx (idempotent). Loaded: public_data.fit_setsubi_pv, with the
street address, geocoded in the next stage.

Importing this module does nothing: the work is in main() (IWA-91, 2026-09-11).
It used to run at module level, so importing it created the table, fetched
fit-portal.go.jp and loaded all 47 prefectures.
"""

import pathlib
import re
import sys
import time

import requests


def _repo_root(_p=__file__):
    _d = pathlib.Path(_p).resolve()
    while not (_d / "pyproject.toml").exists():
        if _d.parent == _d:  # at the filesystem root: fail, do not spin (IWA-66)
            raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
        _d = _d.parent
    return _d


sys.path.insert(0, str(_repo_root()))
import openpyxl

from dt import db as _db

ROOT = _repo_root()
RAW = ROOT / "data/fit_setsubi"


def pexec(sql, tag=""):
    r = _db.psql(
        ["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), strict=True, capture_output=True
    )
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print(f"[DB ERR {tag}]", e[:400])
        sys.exit(1)


def q(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], strict=True, capture_output=True)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


def cell(row, i):
    return row[i] if i < len(row) else None


def insert_sql(rows):
    """One INSERT of up to 1,000 facilities, each a VALUES tuple already bound by dt.db.bind."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.fit_setsubi_pv(setsubi_id,pref_seq,output_kw,pv_total_kw,address,nintei_date) VALUES {rows} "
            "ON CONFLICT (setsubi_id) DO NOTHING;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_fit_setsubi_national.py','public_data.fit_setsubi_pv',%s,
 'fit-portal.go.jp/publicinfo, 47 prefectures, street address and output kW. The base for method C, commercial PV geocoded by street address (2026-07-10)');"""


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    # cjk-ok-begin: data
    pexec("""CREATE TABLE IF NOT EXISTS public_data.fit_setsubi_pv(
  setsubi_id text PRIMARY KEY, pref_seq int, output_kw numeric, pv_total_kw numeric,
  address text, nintei_date text,
  source text DEFAULT 'fit-portal.go.jp/publicinfo 認定設備(太陽光)');
COMMENT ON TABLE public_data.fit_setsubi_pv IS
 'FIT business-plan certifications, one row per facility (solar). Street address and output kW. Method C: commercial PV geocoded by street address to the mesh. ingest_fit_setsubi_national.py';""")
    # cjk-ok-end

    S = requests.Session()
    S.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126 Safari/537.36"
    page = S.get("https://www.fit-portal.go.jp/publicinfo", timeout=60).text
    ids = re.findall(r"file=(00P[0-9A-Za-z]+)", page)
    print(f"[0] file ids: {len(ids)} (Hokkaido to Okinawa order)")

    n_pv_total = 0
    for seq, fid in enumerate(ids):
        fp = RAW / f"{seq:02d}.xlsx"
        if not fp.exists():
            url = (
                "https://www.fit-portal.go.jp/servlet/servlet.FileDownload?retURL=%2Fapex%2Fpublicinfo&file="
                + fid
            )
            d = S.get(
                url, timeout=300, headers={"Referer": "https://www.fit-portal.go.jp/publicinfo"}
            )
            if not d.content[:2] == b"PK":
                print(f"  [{seq:02d}] download failed {len(d.content)}B")
                continue
            fp.write_bytes(d.content)
            time.sleep(0.5)
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        ws = wb["認定設備"]  # cjk-ok: data
        # find the header row (the one holding the facility ID header); data follows, after one sub-header row
        vals = []
        started = False
        hdr_seen = False
        for row in ws.iter_rows(values_only=True):
            if not started:
                if any(c == "設備ID" for c in row if isinstance(c, str)):  # cjk-ok: data
                    hdr_seen = True
                    continue
                if hdr_seen:  # skip the one sub-header row (representative address / other parcels)
                    started = True
                    continue
            sid = cell(row, 1)
            kind = cell(row, 6)
            outp = cell(row, 7)
            addr = cell(row, 8)
            pvtot = cell(row, 10)
            nd = cell(row, 11)
            if not sid or kind != "太陽光":  # cjk-ok: data
                continue
            try:
                okw = float(str(outp).replace(",", "")) if outp not in (None, "", "-") else None
            except Exception:
                okw = None
            try:
                pkw = float(str(pvtot).replace(",", "")) if pvtot not in (None, "", "-") else None
            except Exception:
                pkw = None
            a = str(addr).strip() if addr else ""
            nds = str(nd).strip() if nd else ""
            if not a:
                continue
            vals.append(_db.bind("(%s,%s,%s,%s,%s,%s)", [str(sid).strip(), seq, okw, pkw, a, nds]))
        wb.close()
        for i in range(0, len(vals), 1000):
            pexec(insert_sql(vals[i : i + 1000]), "ins")
        n_pv_total += len(vals)
        print(f"  [{seq:02d}] solar {len(vals):,} rows ({n_pv_total:,} so far)")

    tot = q(
        "SELECT count(*), round(sum(output_kw)/1e3), count(*) FILTER (WHERE output_kw>=10), count(*) FILTER (WHERE output_kw<10) FROM public_data.fit_setsubi_pv"
    )[0]
    print(
        f"[done] {int(tot[0]):,} facilities, total output {int(float(tot[1])):,}MW / 10 kW and above {tot[2]} / under 10 kW {tot[3]}"
    )
    pexec(_db.bind(CORRECTION_SQL, [f"FIT facility rows (solar) loaded, {tot[0]} rows"]))
    print("OK")


if __name__ == "__main__":
    main()
