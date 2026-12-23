#!/usr/bin/env python3
"""Load the 2020 Population Census 1 km mesh population and households, nationally (approved by the
professor, 2026-07-09).

Evidence chain: e-Stat statistical GIS, boundary and statistical data download
  https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001140&code={first-level mesh}&downloadType=2
  statsId=T001140 was confirmed by probing (header = KEY_CODE + total population ... total households, S = the
  1 km third-level mesh).
  Year check: after the load the national sum is compared with the final 2020 figure of 126,146,099 people (it is
  correct for it to fall slightly short, by the suppressed cells).
First-level meshes covered: the distinct first four digits of canonical.mesh_grid (land only, about 170).
Stored: data/estat_mesh_pop/national/tblT001140_{code}.zip (a restart skips what is held).
Loaded: public_data.census_mesh_1km(mesh_1km PK, population, households). A suppressed '*' becomes NULL.
"""

import csv
import io
import pathlib
import sys
import time
import unicodedata
import zipfile

import requests


def _repo_root(_p=__file__):
    _d = pathlib.Path(_p).resolve()
    while not (_d / "pyproject.toml").exists():
        if _d.parent == _d:  # at the filesystem root: fail, do not spin (IWA-66)
            raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
        _d = _d.parent
    return _d


sys.path.insert(0, str(_repo_root()))
from dt import db as _db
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


def iv(x):
    """A count to bind: the published value as an int, or None (NULL) where it is blank or suppressed."""
    x = x.strip()
    return None if x in ("", "*", "-") else int(float(x))


def row_sql(mesh, population, households):
    """One cell's VALUES tuple, bound."""
    return _db.bind("(%s,%s,%s)", [mesh, iv(population), iv(households)])


def insert_sql(rows):
    """One INSERT of up to 1,000 cells, each already bound by row_sql."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.census_mesh_1km(mesh_1km,population,households) VALUES {rows} "
            "ON CONFLICT (mesh_1km) DO NOTHING;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_census_mesh_national.py','public_data.census_mesh_1km',%s,
 %s);"""


def clean(s):
    return unicodedata.normalize("NFKC", s).replace(" ", "").strip()


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    RAW = ROOT / "data/estat_mesh_pop/national"
    RAW.mkdir(parents=True, exist_ok=True)
    # cjk-ok-begin: data
    pexec("""CREATE TABLE IF NOT EXISTS public_data.census_mesh_1km(
  mesh_1km text PRIMARY KEY, population int, households int,
  source text DEFAULT 'e-Stat T001140 2020国勢調査1kmメッシュ');
COMMENT ON TABLE public_data.census_mesh_1km IS
 '2020 Population Census, 1 km (third-level) mesh: total population and total households (national). e-Stat statistical GIS T001140. Suppressed * = NULL. ingest_census_mesh_national.py';""")
    # cjk-ok-end
    codes = sorted(
        {r[0][:4] for r in psql("SELECT DISTINCT left(mesh_1km,4) FROM canonical.mesh_grid")}
    )
    print(f"[0] {len(codes)} first-level meshes to cover")
    S = requests.Session()
    S.headers["User-Agent"] = USER_AGENT  # the project's one identity (dt/ingest/polite_http.py)
    n_dl = 0
    n_skip = 0
    n_nodata = 0
    total_rows = 0
    for k, code in enumerate(codes):
        fp = RAW / f"tblT001140_{code}.zip"
        if not fp.exists():
            try:
                r = S.get(
                    f"https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001140&code={code}&downloadType=2",
                    timeout=90,
                )
            except Exception as e:
                print(f"  [{code}] DL err {e}")
                continue
            if r.status_code != 200 or r.content[:2] != b"PK":
                n_nodata += 1
                # an unpopulated zone and the like: no data (skipped on a restart)
                fp.with_suffix(".none").write_bytes(b"")
                time.sleep(0.3)
                continue
            fp.write_bytes(r.content)
            n_dl += 1
            time.sleep(0.4)
        else:
            n_skip += 1
        # parse, then load (e-Stat mixes cp932 and UTF-8 by zone, so take the decoding whose header shows the
        # population label)
        try:
            z = zipfile.ZipFile(fp)
            raw = z.read(z.namelist()[0])
        except Exception as e:
            print(f"  [{code}] zip err {e}")
            continue
        txt = raw.decode("cp932", "replace")
        if "人口" not in txt[:2000]:  # cjk-ok: data
            txt = raw.decode("utf-8-sig", "replace")
        rd = list(csv.reader(io.StringIO(txt)))
        labels = [clean(x) for x in rd[1]]
        try:
            i_pop = labels.index("人口(総数)")  # cjk-ok: data
            i_hh = labels.index("世帯総数")  # cjk-ok: data
        except ValueError:
            print(
                # cjk-ok-begin: data
                f"  [{code}] column names do not match: {labels[:6]} ... household candidates={[x for x in labels if '世帯' in x][:3]}"
                # cjk-ok-end
            )
            sys.exit(1)
        vals = []
        for row in rd[2:]:
            if len(row) <= max(i_pop, i_hh) or len(row[0]) != 8:
                continue

            vals.append(row_sql(row[0], row[i_pop], row[i_hh]))
        for i in range(0, len(vals), 1000):
            pexec(insert_sql(vals[i : i + 1000]))
        total_rows += len(vals)
        if (k + 1) % 20 == 0:
            print(
                f"  progress {k + 1}/{len(codes)} (downloaded {n_dl} / held {n_skip} / no data {n_nodata}) {total_rows:,} rows so far"
            )
    # acceptance: the national total against the final 2020 figure
    tot = psql(
        "SELECT count(*), sum(population), sum(households) FROM public_data.census_mesh_1km"
    )[0]
    print(
        f"[done] cells {int(tot[0]):,} / population sum {int(tot[1]):,} (final 2020 figure 126,146,099; falling short by the suppressed cells is correct) / household sum {int(tot[2]):,}"
    )
    pexec(
        _db.bind(
            CORRECTION_SQL,
            [
                f"national 2020 Population Census 1 km mesh load, {tot[0]} cells",
                f"e-Stat statistical GIS T001140 (header confirmed by probing). Population sum={tot[1]} compared with "
                "the final 2020 figure. Input for the national map modes (2026-07-09)",
            ],
        )
    )


if __name__ == "__main__":
    main()
