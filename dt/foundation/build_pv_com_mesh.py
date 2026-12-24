"""Commercial PV per 1 km mesh for one fiscal year: FIT per-facility records geocoded by street address (method C, 2026-07-10; #1963).

Input: public_data.fit_setsubi_pv, the year's rows (street address and output in kW), x public_data.isj_chomoku/isj_city (the location
reference).
Geocoding (stepped fallback, no API): L1 = exact town block / L2 = town block by prefix / L3 = the municipality's
  representative point (fallback).
  Address normalisation: NFKC (full width to half width), the prefecture and municipality stripped by longest prefix, the
  "oaza"/"aza" prefix removed, and the rest cut at the first ASCII digit = the oaza name.
Output: year N's leaf of public_data.pv_capacity_commercial_cells (fiscal_year, mesh_1km, pv_com_kw, n_sites), partitioned by fiscal year;
FY2024's leaf is public_data.pv_com_mesh_1km (db/migrate_202612241800). The capacity-weighted distribution of geocode_level is reported.

**One fiscal year per run** (#1522's rule for a derived year). Airflow runs it as the fit_facilities family's `pv_com_mesh` task after
`fit_setsubi` (orchestration/pgdt_loaders.py), with the year the run names; no year is defaulted.

    main(["--fiscal-year", "N"])             check (the default): build, compare with the stored year, write nothing
    main(["--fiscal-year", "N", "--apply"])  (ALLOW_DB_WRITE=1) write the year when none is stored

A year with no facility rows is refused, naming it. A stored year equal to the build is left as it is (exit 0); one that differs fails,
naming the cell count and the kW of each side, and nothing is written: replacing a stored year is a decision for a person.
Nothing runs at import.
"""

import argparse
import os
import re
import sys
import tempfile
import unicodedata
from collections import defaultdict
from decimal import Decimal

from dt import db as _db

TABLE = "public_data.pv_capacity_commercial_cells"
COLUMNS = ("fiscal_year", "mesh_1km", "pv_com_kw", "n_sites")
FACILITIES_SQL = "SELECT address, coalesce(output_kw,0) FROM public_data.fit_setsubi_pv WHERE address<>'' AND fiscal_year = %s"
CHOMOKU_SQL = "SELECT pref,city,oaza,lat,lon,n FROM public_data.isj_chomoku"
CITY_SQL = "SELECT pref,city,lat,lon,n FROM public_data.isj_city"
STORED_SQL = (
    "SELECT mesh_1km, round(pv_com_kw, 1)::text, n_sites FROM public_data.pv_capacity_commercial_cells "
    "WHERE fiscal_year = %s ORDER BY mesh_1km"
)
LEVELS = ("L1_block", "L2_prefix", "L3_municipality")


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


def mesh1km(lat, lon):
    ilat = int(lat * 120)
    ilon = int((lon - 100) * 80)
    return f"{ilat // 80:02d}{ilon // 80:02d}{(ilat % 80) // 10}{(ilon % 80) // 10}{ilat % 10}{ilon % 10}"


def cells(facilities, chomoku, cities):
    """The year's cells [(mesh_1km, kW to one decimal, sites)] in the order first placed, and the geocoding report.

    `facilities` are (address, output kW) rows, `chomoku` (pref, city, oaza, lat, lon, n) and `cities` (pref, city, lat, lon, n), every value as
    the server's text. Pure: reads and writes nothing. No prefecture's name begins another's, so their order does not change a match."""
    cho_exact = {}  # (pref,city,oaza_norm)->(lat,lon)
    cho_by_city = defaultdict(list)  # (pref,city)->[(oaza_norm,lat,lon,n)]
    city_pt = {}  # (pref,city)->(lat,lon)
    cities_by_pref = defaultdict(list)  # pref->[city...] longest first
    cities = [(list(r) + [""] * 5)[:5] for r in cities]
    prefs = sorted({r[0] for r in cities})
    for pref, city, oaza, lat, lon, n in ((list(r) + [""] * 6)[:6] for r in chomoku):
        try:
            la = float(lat)
            lo = float(lon)
            nn = int(n)
        except Exception:
            continue
        ok = oaza_key(oaza)
        cho_exact[(pref, city, ok)] = (la, lo)
        cho_by_city[(pref, city)].append((ok, la, lo, nn))
    for pref, city, lat, lon, _n in cities:
        try:
            city_pt[(pref, city)] = (float(lat), float(lon))
        except Exception:
            continue
        cities_by_pref[pref].append(city)
    for p in cities_by_pref:
        cities_by_pref[p].sort(key=len, reverse=True)

    mesh_kw = defaultdict(float)
    mesh_n = defaultdict(int)
    lvl = defaultdict(int)
    lvl_kw = defaultdict(float)
    miss = 0
    for addr, okw in ((list(r) + ["", "0"])[:2] for r in facilities):
        try:
            kw = float(okw)
        except Exception:
            kw = 0.0
        a = norm(addr)
        pref = next((p for p in prefs if a.startswith(p)), None)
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
    out = [(m, Decimal(f"{kw:.1f}"), mesh_n[m]) for m, kw in mesh_kw.items()]
    total = sum(lvl_kw.values())
    report = {
        "towns": len(cho_exact),
        "municipalities": len(city_pt),
        "levels": {L: (lvl[L], lvl_kw[L]) for L in LEVELS},
        "miss": miss,
        "block_share": 100 * (lvl_kw["L1_block"] + lvl_kw["L2_prefix"]) / max(1, total),
    }
    return out, report


def _text_rows(df):
    """A frame of dt.db's text columns as tuples, NULL as the empty text psql printed."""
    return list(df.fillna("").itertuples(index=False, name=None))


def build(fiscal_year, read=None, log=print):
    """The year's cells and the geocoding report; a year with no facility rows is refused, naming it."""
    read = read or _db.frame
    facilities = _text_rows(read(FACILITIES_SQL, ["address", "kw"], params=[fiscal_year]))
    if not facilities:
        sys.exit(
            f"[pv_com_mesh] FY{fiscal_year} refused: public_data.fit_setsubi_pv holds no facility rows of fiscal year {fiscal_year}"
        )
    chomoku = _text_rows(read(CHOMOKU_SQL, ["pref", "city", "oaza", "lat", "lon", "n"]))
    cities = _text_rows(read(CITY_SQL, ["pref", "city", "lat", "lon", "n"]))
    out, r = cells(facilities, chomoku, cities)
    log(f"[1] indexes: town blocks {r['towns']:,} / municipalities {r['municipalities']:,}")
    log(f"[2] geocoded {len(facilities):,} records of FY{fiscal_year} (records / capacity MW):")
    for L, (n, kw) in r["levels"].items():
        log(f"    {L}: {n:,} records / {kw / 1e3:,.0f}MW")
    log(f"    miss (municipality not stripped): {r['miss']:,} records")
    log(f"    -> town-block level or better, capacity-weighted: {r['block_share']:.1f}%")
    return out, r


def canonical(rows):
    """mesh_1km,kW,sites lines ordered by mesh: the form both sides are compared in."""
    return "".join(f"{m},{kw:.1f},{n}\n" for m, kw, n in sorted(rows, key=lambda r: str(r[0])))


def stored(fiscal_year, read=None):
    """The stored year as [(mesh_1km, kW, sites)], empty when it has no rows."""
    df = (read or _db.frame)(STORED_SQL, ["mesh_1km", "kw", "n"], params=[fiscal_year])
    return [(m, Decimal(kw), int(n)) for m, kw, n in _text_rows(df)]


def _side(rows):
    return f"{len(rows):,} cells, {sum((r[1] for r in rows), Decimal(0)):,} kW"


def write(fiscal_year, rows, report):
    """Add the year's cells and their correction-log row. Only for a year with no rows (main checks that)."""
    from dt.db import lock as _dblock  # a live write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("pv_com_mesh")
    target = _db.sql.SQL("{} ({})").format(
        _db.sql.Identifier(*TABLE.split(".")),
        _db.sql.SQL(", ").join(map(_db.sql.Identifier, COLUMNS)),
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "pv_com_cells.csv")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("".join(f"{fiscal_year},{m},{kw:.1f},{n}\n" for m, kw, n in rows))
        _db.copy_from_csv(target, path)
    _db.execute(
        "INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES (%s, %s, %s, %s)",
        params=[
            "dt.foundation.build_pv_com_mesh",
            TABLE,
            f"built {len(rows)} cells (FY{fiscal_year})",
            "method C: FIT per-facility records geocoded by street address against the location reference; "
            f"town-block level or better, capacity-weighted, {report['block_share']:.0f}% (#1963)",
        ],
    )
    print(f"[apply] {TABLE}: {len(rows):,} cells written (FY{fiscal_year})")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--fiscal-year",
        type=int,
        required=True,
        help="the fiscal year N whose facility list is geocoded",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help=f"write the year to {TABLE} when it has no rows (needs ALLOW_DB_WRITE=1)",
    )
    a = ap.parse_args(argv)
    if a.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit(
            f"[pv_com_mesh] --apply writes {TABLE}; set ALLOW_DB_WRITE=1 to do that on purpose"
        )
    fy = f"FY{a.fiscal_year}"
    rows, report = build(a.fiscal_year, log=lambda s: print(s, flush=True))
    theirs = stored(a.fiscal_year)
    if canonical(rows) == canonical(theirs):
        print(f"PASS: the build equals {TABLE} ({fy}); nothing written")
        return 0
    if theirs:
        sys.exit(
            f"FAIL: {TABLE} holds {fy} and it differs from the build (stored {_side(theirs)}; built {_side(rows)}); nothing written"
        )
    if not a.apply:
        print(f"[check] {TABLE} holds no {fy} rows; nothing written")
        return 1
    write(a.fiscal_year, rows, report)
    return 0 if canonical(rows) == canonical(stored(a.fiscal_year)) else 1
