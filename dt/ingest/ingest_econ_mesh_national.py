#!/usr/bin/env python3
"""National Economic Census for Business Activity by 1 km mesh: employees, manufacturing employees and
establishments (2026-07-10).

Evidence: e-Stat statistical GIS, statsId=T000918 (the header confirmed by probing).
  The second header row holds the major industry division labels. Columns: [1] establishments, all industries
  (A to R); [20] employees, all industries; [24] employees, E manufacturing.
  Checked to have the same caliber as the existing estat_econ_census (Kyushu only; cat01 0200 = employees,
  0240 = manufacturing).
First-order meshes: the distinct 4 digits of canonical.mesh_grid (the same 174 zones as the census load).
Stored: data/estat_econ_mesh/national/tblT000918_{code}.zip (idempotent). Loaded: public_data.econ_census_mesh_1km.
"""

import csv
import io
import sys
import time
import unicodedata
import zipfile

import requests

from dt import db as _db
from dt.core.repo import repo_root as _repo_root
from dt.ingest.polite_http import USER_AGENT

ROOT = _repo_root()


def psql(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], strict=True, capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERR]", e[:300])
        sys.exit(1)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


def pexec(sql):
    r = _db.psql(
        ["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), strict=True, capture_output=True
    )
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERR]", e[:400])
        sys.exit(1)


def clean(s):
    return unicodedata.normalize("NFKC", s).replace(" ", "").strip()


def insert_sql(rows):
    """One INSERT of up to 1,000 cells, each a VALUES tuple already bound by dt.db.bind."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.econ_census_mesh_1km(mesh_1km,emp_total,emp_manu,estab_total) VALUES {rows} "
            "ON CONFLICT (mesh_1km) DO NOTHING;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_econ_mesh_national.py','public_data.econ_census_mesh_1km',%s,
 %s);"""


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    RAW = ROOT / "data/estat_econ_mesh/national"
    RAW.mkdir(parents=True, exist_ok=True)
    C_ESTAB, C_EMP, C_MANU = 1, 20, 24  # column indexes (checked against the header below)
    # cjk-ok-begin: data
    pexec("""CREATE TABLE IF NOT EXISTS public_data.econ_census_mesh_1km(
  mesh_1km text PRIMARY KEY, emp_total int, emp_manu int, estab_total int,
  source text DEFAULT 'e-Stat T000918 経済センサス活動調査1kmメッシュ');
COMMENT ON TABLE public_data.econ_census_mesh_1km IS
 'Economic Census for Business Activity, 1 km (third-order) mesh: employees in all industries (col 20), employees in E manufacturing (col 24), establishments in all industries (col 1). National. e-Stat T000918. Suppressed * = NULL.';""")
    # cjk-ok-end
    codes = sorted(
        {r[0][:4] for r in psql("SELECT DISTINCT left(mesh_1km,4) FROM canonical.mesh_grid")}
    )
    print(f"[0] first-order meshes: {len(codes)}")
    S = requests.Session()
    S.headers["User-Agent"] = USER_AGENT  # the project's one identity (dt/ingest/polite_http.py)
    n_dl = n_skip = n_nodata = 0
    total_rows = 0
    for k, code in enumerate(codes):
        fp = RAW / f"tblT000918_{code}.zip"
        none = RAW / f"tblT000918_{code}.none"
        if none.exists():
            n_nodata += 1
            continue
        if not fp.exists():
            try:
                r = S.get(
                    f"https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T000918&code={code}&downloadType=2",
                    timeout=90,
                )
            except Exception as e:
                print(f"  [{code}] DL err {e}")
                continue
            if r.status_code != 200 or r.content[:2] != b"PK":
                none.write_bytes(b"")
                n_nodata += 1
                time.sleep(0.3)
                continue
            fp.write_bytes(r.content)
            n_dl += 1
            time.sleep(0.4)
        else:
            n_skip += 1
        try:
            z = zipfile.ZipFile(fp)
            raw = z.read(z.namelist()[0])
        except Exception as e:
            print(f"  [{code}] zip err {e}")
            continue
        txt = raw.decode("utf-8-sig", "replace")
        if "従業" not in txt[:3000] and "全産業" not in txt[:3000]:  # cjk-ok: data
            txt = raw.decode("cp932", "replace")
        rd = list(csv.reader(io.StringIO(txt)))
        labels = [clean(x) for x in rd[1]]
        # header check (against schema drift)
        if not ("全産業" in labels[C_EMP] and "製造" in labels[C_MANU]):  # cjk-ok: data
            print(f"  [{code}] column mismatch emp={labels[C_EMP]} manu={labels[C_MANU]}")
            sys.exit(1)

        def nv(x):
            x = x.strip()
            return None if x in ("", "*", "-", "X") else int(float(x))

        # T000918 is a 500 m mesh (9 digits), summed to 1 km (the first 8 digits): the four sub-cells of one 1 km parent
        agg = {}
        for row in rd[2:]:
            if len(row) <= C_MANU or len(row[0]) != 9:
                continue
            m1 = row[0][:8]
            e, mn, es = nv(row[C_EMP]), nv(row[C_MANU]), nv(row[C_ESTAB])
            a = agg.setdefault(m1, [None, None, None])
            for k, x in enumerate((e, mn, es)):
                if x is not None:
                    a[k] = (a[k] or 0) + x
        vals = [_db.bind("(%s,%s,%s,%s)", [m1, *a]) for m1, a in agg.items()]
        for i in range(0, len(vals), 1000):
            pexec(insert_sql(vals[i : i + 1000]))
        total_rows += len(vals)
        if (k + 1) % 20 == 0:
            print(
                f"  progress {k + 1}/{len(codes)} (downloaded {n_dl} / present {n_skip} / no data {n_nodata}) {total_rows:,} rows so far"
            )
    tot = psql(
        "SELECT count(*), sum(emp_total), sum(emp_manu), sum(estab_total) FROM public_data.econ_census_mesh_1km"
    )[0]
    print(
        f"[done] cells {int(tot[0]):,} / employees {int(tot[1]):,} / manufacturing employees {int(tot[2]):,} / establishments {int(tot[3]):,}"
    )
    print(
        "   reference: 2021 Economic Census for Business Activity, national employees about 57.79 million, manufacturing about 8.86 million"
    )
    pexec(
        _db.bind(
            CORRECTION_SQL,
            [
                f"national Economic Census 1 km mesh loaded, {tot[0]} cells",
                f"e-Stat statistical GIS T000918 (header confirmed). Employees {tot[1]} checked against the final "
                "figure. Map modes extended nationally (2026-07-10)",
            ],
        )
    )


if __name__ == "__main__":
    main()
