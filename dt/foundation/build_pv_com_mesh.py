#!/usr/bin/env python3
"""Commercial PV facility records -> street-address geocoding -> 1 km mesh (method C, 2026-07-10).

Input: public_data.fit_setsubi_pv (380,000 records: street address and output in kW) x public_data.isj_chomoku/isj_city
(the location reference).
Geocoding (stepped fallback, no API): L1 = exact town block / L2 = town block by prefix / L3 = the municipality's
  representative point (fallback).
  Address normalisation: NFKC (full width to half width), the prefecture and municipality stripped by longest prefix, the
  "oaza"/"aza" prefix removed, and the rest cut at the first ASCII digit = the oaza name.
Output: public_data.pv_com_mesh_1km(mesh_1km, pv_com_kw, n_sites). The capacity-weighted distribution of geocode_level is
reported.
"""

import pathlib as _pl
import sys as _sys

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
_sys.path.insert(0, str(_R))
import re
import sys
import unicodedata
from collections import defaultdict
from decimal import Decimal

from dt import db as _db


def pexec(sql, tag=""):
    r = _db.psql(["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print(f"[DB ERR {tag}]", e[:400])
        sys.exit(1)


def q(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], capture_output=True)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


# The input holds one partition per fiscal year (dt/ingest/ingest_fit_setsubi_national.py); this build reads the whole table and never picks
# a year, so it refuses, before it reads anything else, a table holding more than one (NULL, the rows stored before the table had a year, is one).
YEARS_SQL = (
    "SELECT DISTINCT coalesce(fiscal_year::text, 'NULL') FROM public_data.fit_setsubi_pv ORDER BY 1"
)
YEARS = [r[0] for r in q(YEARS_SQL)]
if len(YEARS) > 1:
    sys.exit(
        f"[refused] public_data.fit_setsubi_pv holds more than one fiscal_year ({', '.join(YEARS)}); this build reads one and never picks it"
    )

PREFS = [r[0] for r in q("SELECT DISTINCT pref FROM public_data.isj_city ORDER BY 1")]
print(f"[0] location reference: {len(PREFS)} prefectures")
# build the indexes
cho_exact = {}  # (pref,city,oaza_norm)->(lat,lon)
cho_by_city = defaultdict(list)  # (pref,city)->[(oaza_norm,lat,lon,n)]
city_pt = {}  # (pref,city)->(lat,lon)
cities_by_pref = defaultdict(list)  # pref->[city...] longest first


def norm(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).replace(" ", "").replace("　", "")
    return s


def oaza_key(s):
    """The oaza-name key: drop the "oaza"/"aza" prefix and cut at the first ASCII digit (dropping chome and lot numbers)."""
    s = norm(s)
    s = re.sub(r"^(大字|字)", "", s)  # cjk-ok: data
    m = re.search(r"\d", s)
    if m:
        s = s[: m.start()]
    return s


for pref, city, oaza, lat, lon, n in (
    (r + [""] * 6)[:6] for r in q("SELECT pref,city,oaza,lat,lon,n FROM public_data.isj_chomoku")
):
    try:
        la = float(lat)
        lo = float(lon)
        nn = int(n)
    except Exception:
        continue
    ok = oaza_key(oaza)
    cho_exact[(pref, city, ok)] = (la, lo)
    cho_by_city[(pref, city)].append((ok, la, lo, nn))
for pref, city, lat, lon, _n in (
    (r + [""] * 5)[:5] for r in q("SELECT pref,city,lat,lon,n FROM public_data.isj_city")
):
    try:
        city_pt[(pref, city)] = (float(lat), float(lon))
    except Exception:
        continue
    cities_by_pref[pref].append(city)
for p in cities_by_pref:
    cities_by_pref[p].sort(key=len, reverse=True)
print(f"[1] indexes: town blocks {len(cho_exact):,} / municipalities {len(city_pt):,}")


def mesh1km(lat, lon):
    ilat = int(lat * 120)
    ilon = int((lon - 100) * 80)
    return f"{ilat // 80:02d}{ilon // 80:02d}{(ilat % 80) // 10}{(ilon % 80) // 10}{ilat % 10}{ilon % 10}"


# the geocoding itself
rows = q("SELECT address, coalesce(output_kw,0) FROM public_data.fit_setsubi_pv WHERE address<>''")
print(f"[2] geocoding {len(rows):,} records...")
mesh_kw = defaultdict(float)
mesh_n = defaultdict(int)
lvl = defaultdict(int)
lvl_kw = defaultdict(float)
miss = 0
for addr, okw in ((r + ["", "0"])[:2] for r in rows):
    try:
        kw = float(okw)
    except Exception:
        kw = 0.0
    a = norm(addr)
    pref = next((p for p in PREFS if a.startswith(p)), None)
    if not pref:
        miss += 1
        continue
    rest = a[len(pref) :]
    city = next((c for c in cities_by_pref[pref] if rest.startswith(c)), None)
    if not city:
        # the municipality could not be stripped: counted as a miss, the prefecture centre is not used
        miss += 1
        continue
    rest2 = rest[len(city) :]
    ok = oaza_key(rest2)
    latlon = None
    level = None
    if ok and (pref, city, ok) in cho_exact:
        latlon = cho_exact[(pref, city, ok)]
        level = "L1_block"
    elif ok:
        # longest prefix match (the candidate oaza starts with ok, or ok starts with the candidate); the largest n wins
        best = None
        for oo, la, lo, nn in cho_by_city[(pref, city)]:
            if oo and (oo.startswith(ok) or ok.startswith(oo)):
                if best is None or nn > best[3]:
                    best = (la, lo, oo, nn)
        if best:
            latlon = (best[0], best[1])
            level = "L2_prefix"
    if latlon is None:
        if (pref, city) in city_pt:
            latlon = city_pt[(pref, city)]
            level = "L3_municipality"
        else:
            miss += 1
            continue
    m = mesh1km(latlon[0], latlon[1])
    mesh_kw[m] += kw
    mesh_n[m] += 1
    lvl[level] += 1
    lvl_kw[level] += kw

print(f"[3] geocode result (records / capacity MW):")
for L in ("L1_block", "L2_prefix", "L3_municipality"):
    print(f"    {L}: {lvl[L]:,} records / {lvl_kw[L] / 1e3:,.0f}MW")
print(f"    miss (municipality not stripped): {miss:,} records")
totkw = sum(lvl_kw.values())
tochome = lvl_kw["L1_block"] + lvl_kw["L2_prefix"]
print(f"    → town-block level or better, capacity-weighted: {100 * tochome / max(1, totkw):.1f}%")

# cjk-ok-begin: data   (the column default and the table comment are stored in the database as written)
pexec("""DROP TABLE IF EXISTS public_data.pv_com_mesh_1km;
CREATE TABLE public_data.pv_com_mesh_1km(mesh_1km text PRIMARY KEY, pv_com_kw numeric, n_sites int,
  source text DEFAULT 'FIT個票太陽光(10kW以上)を番地geocoding→1kmメッシュ集計');
COMMENT ON TABLE public_data.pv_com_mesh_1km IS
 '事業用PV(FIT個票10kW以上)の1kmメッシュ集計。番地→位置参照geocoding(L1町丁目/L3市区町村fallback)。手法C。build_pv_com_mesh.py';""")
# cjk-ok-end
# The multi-row INSERT: {} takes the rows, each (mesh code, kW to one decimal, sites) bound (dt.db.bind).
MESH_SQL = "INSERT INTO public_data.pv_com_mesh_1km(mesh_1km,pv_com_kw,n_sites) VALUES {} ON CONFLICT DO NOTHING;"
MESH_ROW = "(%s,%s,%s)"
vals = [(m, Decimal(f"{kw:.1f}"), mesh_n[m]) for m, kw in mesh_kw.items()]
for i in range(0, len(vals), 2000):
    batch = vals[i : i + 2000]
    rows = _db.sql.SQL(",").join([_db.sql.SQL(MESH_ROW)] * len(batch))
    pexec(_db.bind(_db.sql.SQL(MESH_SQL).format(rows), [v for b in batch for v in b]), "ins")
r = q("SELECT count(*), round(sum(pv_com_kw)/1e3) FROM public_data.pv_com_mesh_1km")[0]
print(f"[done] {int(r[0]):,} mesh cells / Σ{int(float(r[1])):,}MW")
# cjk-ok-begin: data   (the action and reason are stored in canonical.correction_log as written)
pexec(
    _db.bind(
        """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('build_pv_com_mesh.py','public_data.pv_com_mesh_1km',%s,
 %s);""",
        [
            f"事業用PV番地geocoding→mesh {r[0]}セル",
            f"手法C: FIT個票38万件を位置参照でgeocode(町丁目級容量加重{100 * tochome / max(1, totkw):.0f}%)。事業用PVの真位置mesh(2026-07-10)",
        ],
    )
)
# cjk-ok-end
print("OK")
