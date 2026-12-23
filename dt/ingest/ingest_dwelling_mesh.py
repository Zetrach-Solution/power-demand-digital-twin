#!/usr/bin/env python3
"""Population Census 2020, households by type of dwelling: households in detached houses, loaded by 1 km mesh
(2026-07-13, the professor's feedback: residential PV is apportioned by detached houses).

Evidence: e-Stat statistical GIS
  https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001198&code={first-order mesh}&downloadType=2
  statsId=T001198 was confirmed by probing: a 250 m mesh whose columns are households in detached houses, in
  row houses, in apartment buildings and so on.
  250 m cells (10 digits) are summed into 1 km cells (the first 8 digits); JIS meshes nest, so the sum is exact.
  A suppressed '*' counts as 0 (the sum comes out slightly low; at 1 km the effect is small).
First-order meshes: the distinct first 4 digits of canonical.mesh_grid (land only).
Loaded: public_data.census_dwelling_mesh_1km(mesh_1km PK, detached_hh = households in detached houses,
  total_hh = total households).
Acceptance: the national sum of detached households was to be checked against about 28.76 million detached
  households in the 2020 census (falling short only by the suppressed cells).
  (That 28.76 million is wrong: the table's total is 29,561,373, and the right check is that detached over all
  households, 52.95%, agrees with the national share of about 53%.)

SUPERSEDED (D28, IWA-154, 2026-10-08): this ingest searched for a total-households column that the files do not
  have and so wrote total_hh = NULL on every row. dt/grid/rebuild_mesh_1km.py fills it from the column of
  households living in dwellings and leaves detached_hh as it is.
  The two headers as the publisher writes them: 世帯総数 (searched for, absent), 住宅に住む一般世帯数 (used). cjk-ok: data
"""

import csv
import io
import sys
import time
import unicodedata
import zipfile
from collections import defaultdict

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


def iv(x):
    x = x.strip()
    return 0 if x in ("", "*", "-", "X") else int(float(x))


def insert_sql(rows):
    """One INSERT of up to 1,000 cells, each a VALUES tuple already bound by dt.db.bind."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.census_dwelling_mesh_1km(mesh_1km,detached_hh,total_hh) VALUES {rows} "
            "ON CONFLICT (mesh_1km) DO UPDATE SET detached_hh=EXCLUDED.detached_hh, total_hh=EXCLUDED.total_hh;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_dwelling_mesh.py','public_data.census_dwelling_mesh_1km',%s,
 'e-Stat statistical GIS T001198 (250 m to 1 km, columns confirmed by probing). Proxy for apportioning residential PV by detached houses. Feedback from the professor, 2026-07-13');"""


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    RAW = ROOT / "data/estat_dwelling_mesh"
    RAW.mkdir(parents=True, exist_ok=True)
    # cjk-ok-begin: data
    pexec("""CREATE TABLE IF NOT EXISTS public_data.census_dwelling_mesh_1km(
  mesh_1km text PRIMARY KEY, detached_hh int, total_hh int,
  source text DEFAULT 'e-Stat T001198 2020国勢調査 住宅の建て方(250m→1km集約)');
COMMENT ON TABLE public_data.census_dwelling_mesh_1km IS
 '2020 Population Census, households by type of dwelling, 1 km mesh. detached_hh = households in detached houses (the proxy for apportioning by detached houses). e-Stat statistical GIS T001198 (250 m) summed to 1 km by the first 8 digits. ingest_dwelling_mesh.py';""")
    # cjk-ok-end
    codes = sorted(
        {r[0][:4] for r in psql("SELECT DISTINCT left(mesh_1km,4) FROM canonical.mesh_grid")}
    )
    print(f"[0] first-order meshes: {len(codes)}")
    S = requests.Session()
    S.headers["User-Agent"] = USER_AGENT  # the project's one identity (dt/ingest/polite_http.py)
    n_dl = n_skip = n_nodata = 0
    total_1km = 0
    for k, code in enumerate(codes):
        fp = RAW / f"tblT001198_{code}.zip"
        if fp.with_suffix(".none").exists():
            n_nodata += 1
            continue
        if not fp.exists():
            try:
                r = S.get(
                    f"https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001198&code={code}&downloadType=2",
                    timeout=120,
                )
            except Exception as e:
                print(f"  [{code}] DL err {e}")
                continue
            if r.status_code != 200 or r.content[:2] != b"PK":
                n_nodata += 1
                fp.with_suffix(".none").write_bytes(b"")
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
        txt = raw.decode("cp932", "replace")
        if "世帯" not in txt[:3000]:  # cjk-ok: data
            txt = raw.decode("utf-8-sig", "replace")
        rd = list(csv.reader(io.StringIO(txt)))
        labels = [clean(x) for x in rd[1]]
        try:
            i_det = labels.index("一戸建世帯数")  # cjk-ok: data
        except ValueError:
            print(
                f"  [{code}] column name mismatch; dwelling-type candidates={[x for x in labels if '戸建' in x or '世帯' in x][:6]}"  # cjk-ok: data
            )
            sys.exit(1)
        i_tot = labels.index("世帯総数") if "世帯総数" in labels else None  # cjk-ok: data
        agg = defaultdict(lambda: [0, 0])  # mesh_1km -> [detached, total]
        for row in rd[2:]:
            if not row or not row[0].isdigit() or len(row[0]) != 10:
                continue
            m1 = row[0][:8]
            if len(row) <= i_det:
                continue
            agg[m1][0] += iv(row[i_det])
            if i_tot is not None and len(row) > i_tot:
                agg[m1][1] += iv(row[i_tot])
        vals = [
            _db.bind("(%s,%s,%s)", [m, d, t if i_tot is not None else None])
            for m, (d, t) in agg.items()
        ]
        for i in range(0, len(vals), 1000):
            pexec(insert_sql(vals[i : i + 1000]))
        total_1km += len(vals)
        if (k + 1) % 20 == 0:
            print(
                f"  progress {k + 1}/{len(codes)} (downloaded {n_dl} / present {n_skip} / no data {n_nodata}) 1 km cells so far {total_1km:,}"
            )
    tot = psql(
        "SELECT count(*), sum(detached_hh), sum(total_hh) FROM public_data.census_dwelling_mesh_1km"
    )[0]
    print(
        f"[done] 1 km cells {int(tot[0]):,} / detached households {int(tot[1]):,} (checked against about 28.76 million for 2020, short only by suppressed cells) / total households {int(tot[2] or 0):,}"
    )
    # agreement with all households (against census_mesh_1km)
    chk = psql("""SELECT round(100.0*sum(d.detached_hh)/nullif(sum(c.households),0),1)
  FROM public_data.census_dwelling_mesh_1km d JOIN public_data.census_mesh_1km c USING(mesh_1km)""")[
        0
    ]
    print(
        f"[acceptance] detached / all households = {chk[0]}% (should agree with the national detached share of about 53%)"
    )
    pexec(_db.bind(CORRECTION_SQL, [f"dwelling type (detached) 1 km mesh loaded, {tot[0]} cells"]))


if __name__ == "__main__":
    main()
