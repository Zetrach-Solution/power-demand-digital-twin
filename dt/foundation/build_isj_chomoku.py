#!/usr/bin/env python3
"""Location reference information (block level, 24.0a) -> chome and municipality representative points (2026-07-10; the geocoder of method C).

Source: nlftp.mlit.go.jp/isj/dls/data/24.0a/{pref}000-24.0a.zip (the edition identified as Reiwa 6 by inspection).
  CSV (cp932) columns: 0 prefecture, 1 municipality, 2 oaza/chome ... 8 latitude, 9 longitude.
Builds: public_data.isj_chomoku(pref,city,oaza,lat,lon = mean of the block points within the chome)
        public_data.isj_city(pref,city,lat,lon = mean of the chome points = the municipality's representative point, a fallback)
"""

import pathlib as _pl
import sys as _sys

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
_sys.path.insert(0, str(_R))
import csv
import io
import pathlib
import sys
import time
import zipfile
from decimal import Decimal

import requests

from dt import db as _db


def _repo_root(_p=__file__):
    _d = pathlib.Path(_p).resolve()
    while not (_d / "pyproject.toml").exists():
        _d = _d.parent
    return _d


from collections import defaultdict

ROOT = _repo_root()
RAW = ROOT / "data/isj"
RAW.mkdir(parents=True, exist_ok=True)


def pexec(sql, tag=""):
    r = _db.psql(["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print(f"[DB ERR {tag}]", e[:400])
        sys.exit(1)


def q(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], capture_output=True)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


# The two multi-row INSERTs: {} takes the rows, each row's values bound (dt.db.bind).
CHOMOKU_SQL = "INSERT INTO public_data.isj_chomoku(pref,city,oaza,lat,lon,n) VALUES {} ON CONFLICT DO NOTHING;"
CHOMOKU_ROW = "(%s,%s,%s,%s,%s,%s)"
CITY_SQL = "INSERT INTO public_data.isj_city(pref,city,lat,lon,n) VALUES {} ON CONFLICT DO NOTHING;"
CITY_ROW = "(%s,%s,%s,%s,%s)"


def _point(v):
    """The mean point and its count: (lat, lon, n), the coordinates rounded to six decimals as the stored text has them."""
    return Decimal(f"{v[0] / v[2]:.6f}"), Decimal(f"{v[1] / v[2]:.6f}"), v[2]


def _insert(template, row, rows):
    sql = _db.sql
    values = sql.SQL(",").join([sql.SQL(row)] * len(rows))
    return _db.bind(sql.SQL(template).format(values), [v for r in rows for v in r])


# cjk-ok-begin: data   (the table comment below is a value stored in the database; kept byte-identical)
pexec("""DROP TABLE IF EXISTS public_data.isj_chomoku; DROP TABLE IF EXISTS public_data.isj_city;
CREATE TABLE public_data.isj_chomoku(pref text, city text, oaza text, lat double precision, lon double precision, n int, PRIMARY KEY(pref,city,oaza));
CREATE TABLE public_data.isj_city(pref text, city text, lat double precision, lon double precision, n int, PRIMARY KEY(pref,city));
COMMENT ON TABLE public_data.isj_chomoku IS '位置参照情報24.0a 町丁目代表点(番地平均)。手法C geocoder。build_isj_chomoku.py';""")
# cjk-ok-end

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (research)"
VER = "24.0a"
tot_cho = 0
for p in range(1, 48):
    fp = RAW / f"{p:02d}000-{VER}.zip"
    if not fp.exists():
        url = f"https://nlftp.mlit.go.jp/isj/dls/data/{VER}/{p:02d}000-{VER}.zip"
        r = S.get(url, timeout=180)
        if r.content[:2] != b"PK":
            print(f"  [{p:02d}] download failed {r.status_code}")
            continue
        fp.write_bytes(r.content)
        time.sleep(0.4)
    z = zipfile.ZipFile(fp)
    cn = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
    txt = z.read(cn).decode("cp932", "replace")
    agg = defaultdict(lambda: [0.0, 0.0, 0])  # (pref,city,oaza)->[sumlat,sumlon,n]
    cagg = defaultdict(lambda: [0.0, 0.0, 0])
    rd = csv.reader(io.StringIO(txt))
    next(rd, None)
    for row in rd:
        if len(row) < 10:
            continue
        pref, city, oaza = row[0], row[1], row[2]
        try:
            lat = float(row[8])
            lon = float(row[9])
        except Exception:
            continue
        if not (20 < lat < 46 and 122 < lon < 154):
            continue
        a = agg[(pref, city, oaza)]
        a[0] += lat
        a[1] += lon
        a[2] += 1
        c = cagg[(pref, city)]
        c[0] += lat
        c[1] += lon
        c[2] += 1
    vals = [(*k, *_point(v)) for k, v in agg.items() if v[2] > 0]
    for i in range(0, len(vals), 2000):
        pexec(_insert(CHOMOKU_SQL, CHOMOKU_ROW, vals[i : i + 2000]), "cho")
    cvals = [(*k, *_point(v)) for k, v in cagg.items() if v[2] > 0]
    if cvals:
        pexec(_insert(CITY_SQL, CITY_ROW, cvals), "city")
    tot_cho += len(vals)
    print(f"  [{p:02d}] chome {len(vals):,} (running total {tot_cho:,})")

r = q(
    "SELECT (SELECT count(*) FROM public_data.isj_chomoku), (SELECT count(*) FROM public_data.isj_city)"
)[0]
print(f"[done] chome points {int(r[0]):,} / municipality points {int(r[1]):,}")
