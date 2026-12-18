#!/usr/bin/env python3
"""pv1 per distribution substation: PV capacity and mean output, FY2024.

Provenance: the method and its calibration belong to the PV-estimation researcher; this
platform reproduces them unchanged (project lead's ruling, 2026-09-13, IWA-112).

The professor's allocation (step 02a), for the whole country. Each municipality's FIT
table B capacity is shared among the distribution substations whose territory covers it,
in proportion to mesh count, which stands in for area:
    ratio(municipality, station) = the station's allocation weight summed over the
    municipality's meshes / all weights summed over the municipality's meshes,
from canonical.mesh_substation_allocation (Voronoi territories on the 1 km mesh) and
canonical.mesh_city_map (mesh to municipality).
- AC per station and band = sum over municipalities of table B capacity x ratio. The
  extra-high-voltage band (2 MW and above) is left out; it does not connect to
  distribution.
- DC = AC x the area's DC/AC overload ratio for the band (fit_device_regional_2024.csv);
  1.08 for <10 kW and 1.28 otherwise where the area has none.
- pv_avg_mw = the area's mean low- and high-voltage output (lab_data.pv1_totalgen_regional)
  x the station's share of the area's DC. Every station in an area has the same hourly
  shape.

Ported from the archive's analysis/pv1_port/pv1_haihen_alloc.py (IWA-119 row 7b). Two
inputs moved:
- the municipal capacity, which the archive read from a session scratchpad that no
  longer exists, is read from lab_data.pv1_fit_muni_capacity, where the archive's
  persist_pv1_inputs.py loaded the same file;
- the device records are read from artifacts/fit.
The archive also dropped and reloaded the table and wrote run records. This port writes
only its CSV, to artifacts/fit/out/ (not committed), and never writes the database.

The table of record, lab_data.pv1_haihen_capacity, is the archive's run of 2026-07-16.
HOKURIKU's rows are frozen. p4_hokuriku_repair.py rebuilt HOKURIKU's allocation in place
on 2026-07-17, the day after, and the weights the table was built on do not survive.
Rebuilt on today's allocation, 156 of HOKURIKU's 174 stations differ, by up to 55%, while
the area totals stay the same. Regenerating them would move a value the map shows, so it
is a challenger after the method freeze, not a provenance fix.

--check: rebuild into a scratch directory under the temp directory, then
- for the other nine areas, compare with the table key by key, every value within 1e-12
  relative. The values are floating-point sums, and their last digits depend on the
  order of summation;
- for HOKURIKU, the stored rows must hash to HOKURIKU_PIN, and the rebuilt area totals
  must equal the stored ones within 1e-12 relative.
Writes nothing, and exits non-zero on any difference.
"""

import pathlib as _pl
import sys as _sys

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
_sys.path.insert(0, str(_R))
import csv
import hashlib
import io
import re
import sys
import unicodedata

import pandas as pd

from dt import db as _db
from dt.training import regen_check as _check

sys.stdout.reconfigure(encoding="utf-8")
CHECK = "--check" in sys.argv
ROOT = _R
HAIHEN = ROOT / "artifacts" / "fit" / "out" / "pv1_haihen_capacity_fy2024.csv"
OUT = _check.output_paths(CHECK, "pv1_haihen_check_", [HAIHEN])
TIERS_LH = ["lt10", "t10_50", "t50_2000"]  # low and high voltage only
COLK = {"lt10": "ac_lt10_kw", "t10_50": "ac_10_50_kw", "t50_2000": "ac_50_2000_kw"}
VALUE_COLS = (
    "ac_lt10_mw",
    "ac_10_50_mw",
    "ac_50_2000_mw",
    "dc_lowhi_mw",
    "ac_lowhi_mw",
    "pv_avg_mw",
)
FROZEN = "HOKURIKU"
# HOKURIKU's 174 stored rows, as `_frozen_rows()` reads them: sha256 of the CSV text with
# LF line ends. Read from lab_data.pv1_haihen_capacity on 2026-09-13.
HOKURIKU_PIN = {
    "rows": 174,
    "sha256": "9af05a2dc6bdd67d45aad7e392749144a653f5ed4e06bdf53f95e366b4e57b23",
}


def q(sql):
    p = _db.psql(["-tAc", sql], capture_output=True)
    if p.returncode:
        sys.exit("pv1_haihen: query failed: " + p.stderr.decode("utf-8", "replace")[:400])
    return p.stdout.decode("utf-8", "replace")


def norm_nogun(s):
    """A municipality name without spaces and without its district (gun) prefix, so the
    two sources' spellings meet."""
    s = unicodedata.normalize("NFKC", str(s)).replace(" ", "").replace("　", "")
    m = re.match(r"(北海道|東京都|京都府|大阪府|.{2,3}県)(.*)", s)  # cjk-ok: data
    return (m.group(1) + re.sub(r"^.{1,6}?郡", "", m.group(2))) if m else s  # cjk-ok: data


# ── 1. Municipality-to-station ratios, from the mesh allocation, within each area ──
r = pd.read_csv(
    io.StringIO(
        q(
            "COPY (SELECT c.city_key, a.utility, a.station_id, sum(a.weight) w "
            "FROM canonical.mesh_substation_allocation a JOIN canonical.mesh_city_map c ON a.mesh_code=c.mesh_1km "
            "GROUP BY 1,2,3) TO STDOUT WITH CSV"
        )
    ),
    names=["city_key", "utility", "station_id", "w"],
    dtype={"station_id": str},
)
r["city_n"] = r["city_key"].map(norm_nogun)
r["ratio"] = r["w"] / r.groupby(["city_n", "utility"])["w"].transform("sum")
print(
    f"[ratio] municipality x station pairs {len(r):,}; municipalities {r['city_n'].nunique():,}; "
    f"stations {r['station_id'].nunique():,}"
)

# ── 2. Table B municipal capacity x ratio: AC per station and band ──
cap = pd.read_csv(
    io.StringIO(
        q(
            "COPY (SELECT muni, utility, ac_lt10_kw, ac_10_50_kw, ac_50_2000_kw "
            "FROM lab_data.pv1_fit_muni_capacity) TO STDOUT WITH CSV HEADER"
        )
    )
)
cap["city_n"] = cap["muni"].map(norm_nogun)
m = r.merge(cap[["city_n", "utility"] + list(COLK.values())], on=["city_n", "utility"], how="inner")
matched_cap = cap[cap["city_n"].isin(set(r["city_n"]))][list(COLK.values())].sum().sum()
all_cap = cap[list(COLK.values())].sum().sum()
print(
    f"[match] share of municipal capacity with a station to go to: {100 * matched_cap / all_cap:.1f}% (low and high voltage)"
)
for t in TIERS_LH:
    m[t] = m[COLK[t]] * m["ratio"] / 1000.0  # kW to MW
alloc = m.groupby(["utility", "station_id"])[TIERS_LH].sum().reset_index()

# DC from the area's DC/AC overload ratio per band
dev = pd.read_csv(ROOT / "artifacts" / "fit" / "fit_device_regional_2024.csv", encoding="utf-8-sig")
dcac = {
    (x["utility"], x["tier"]): x["dc_kw"] / x["ac_kw"] for _, x in dev.iterrows() if x["ac_kw"] > 0
}
for t in TIERS_LH:
    alloc[f"dc_{t}"] = alloc.apply(
        lambda x: x[t] * (dcac.get((x["utility"], t), 1.08 if t == "lt10" else 1.28)),  # noqa: B023  (the closure runs in this iteration)
        axis=1,
    )
alloc["ac_lowhi_mw"] = alloc[TIERS_LH].sum(axis=1)
alloc["dc_lowhi_mw"] = alloc[[f"dc_{t}" for t in TIERS_LH]].sum(axis=1)

# ── 3. Mean output: the area's mean, shared by DC ──
tg = pd.read_csv(
    io.StringIO(
        q(
            "COPY (SELECT utility, avg(totalgen_lowhi_mw) FROM lab_data.pv1_totalgen_regional "
            "GROUP BY 1) TO STDOUT WITH CSV"
        )
    ),
    names=["utility", "tg_avg"],
)
tgm = tg.set_index("utility")["tg_avg"]
dsum = alloc.groupby("utility")["dc_lowhi_mw"].transform("sum")
alloc["pv_avg_mw"] = alloc["dc_lowhi_mw"] / dsum * alloc["utility"].map(tgm)

# ── 4. Conservation: stations' AC against the area's table B (low and high voltage) ──
chk = alloc.groupby("utility")["ac_lowhi_mw"].sum()
bt = cap.groupby("utility")[list(COLK.values())].sum().sum(axis=1) / 1000.0
print("\n===== conservation: sum over stations (low and high voltage AC) vs table B =====")
for u in sorted(chk.index):
    print(f"  {u:9} stations={chk[u]:8.1f} MW  table B={bt[u]:8.1f} MW  ratio={chk[u] / bt[u]:.4f}")
print(
    f"  national stations={chk.sum():.0f} MW / table B={bt.sum():.0f} MW = {chk.sum() / bt.sum():.4f}"
)

out = alloc[
    [
        "utility",
        "station_id",
        "lt10",
        "t10_50",
        "t50_2000",
        "dc_lowhi_mw",
        "ac_lowhi_mw",
        "pv_avg_mw",
    ]
].copy()
out.columns = (
    ["utility", "station_id"] + list(VALUE_COLS[:3]) + ["dc_lowhi_mw", "ac_lowhi_mw", "pv_avg_mw"]
)
if not CHECK:
    HAIHEN.parent.mkdir(parents=True, exist_ok=True)
out.to_csv(OUT[HAIHEN], index=False, encoding="utf-8-sig")
print(f"\n[stations] {len(out):,} nationally")

if not CHECK:
    print(f"[output] {HAIHEN}")
    sys.exit(0)


# ── Check mode ──
COLS = ("utility", "station_id") + VALUE_COLS
TOTAL_COLS = ("utility",) + VALUE_COLS
_sql = _db.sql
# The columns read, composed by psycopg.sql: each of VALUE_COLS an identifier, as text.
SELECT = _sql.SQL(", ").join(
    [_sql.SQL("utility, station_id")]
    + [_sql.SQL("{}::text").format(_sql.Identifier(c)) for c in VALUE_COLS]
)
TOTALS = _sql.SQL(", ").join(
    _sql.SQL("sum({})::text").format(_sql.Identifier(c)) for c in VALUE_COLS
)


def _rebuilt(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{c: row[c] for c in COLS} for row in csv.DictReader(f)]


def _rows(query, params, cols):
    """The rows of `query`, its `params` bound (dt.db.bind), as dicts of text."""
    copy = _sql.SQL("COPY ({}) TO STDOUT WITH CSV").format(query)
    return [
        dict(zip(cols, row, strict=False))
        for row in csv.reader(io.StringIO(q(_db.bind(copy, params))))
    ]


def _frozen_rows():
    """HOKURIKU's stored rows as CSV text with LF line ends, in byte order of station_id."""
    text = q(
        _db.bind(
            _sql.SQL(
                "COPY (SELECT {} FROM lab_data.pv1_haihen_capacity WHERE utility = %s "
                "AND fy = 'FY2024' ORDER BY station_id COLLATE \"C\") TO STDOUT WITH CSV"
            ).format(SELECT),
            [FROZEN],
        )
    )
    return text.replace("\r\n", "\n")


def pin_problems(text, pin):
    """[(where, what differs)] between the frozen rows' text and their pin."""
    rows, sha = text.count("\n"), hashlib.sha256(text.encode("utf-8")).hexdigest()
    if (rows, sha) == (pin["rows"], pin["sha256"]):
        return []
    return [
        (
            f"lab_data.pv1_haihen_capacity[{FROZEN}]",
            f"frozen rows changed: {rows} rows, sha256 {sha[:12]}…; pinned {pin['rows']} rows, "
            f"sha256 {pin['sha256'][:12]}…",
        )
    ]


rebuilt = _rebuilt(OUT[HAIHEN])
problems = _check.compare_rows(
    "lab_data.pv1_haihen_capacity",
    [x for x in rebuilt if x["utility"] != FROZEN],
    _rows(
        _sql.SQL(
            "SELECT {} FROM lab_data.pv1_haihen_capacity WHERE fy = 'FY2024' AND utility <> %s "
            'ORDER BY utility COLLATE "C", station_id COLLATE "C"'
        ).format(SELECT),
        [FROZEN],
        COLS,
    ),
    keys=("utility", "station_id"),
    rel_tol={c: 1e-12 for c in VALUE_COLS},
)
problems += pin_problems(_frozen_rows(), HOKURIKU_PIN)
mine = [x for x in rebuilt if x["utility"] == FROZEN]
totals = (
    [{"utility": FROZEN, **{c: repr(sum(float(x[c]) for x in mine)) for c in VALUE_COLS}}]
    if mine
    else []
)
problems += _check.compare_rows(
    f"lab_data.pv1_haihen_capacity[{FROZEN} totals]",
    totals,
    _rows(
        _sql.SQL(
            "SELECT utility, {} FROM lab_data.pv1_haihen_capacity WHERE fy = 'FY2024' AND utility = %s GROUP BY 1"
        ).format(TOTALS),
        [FROZEN],
        TOTAL_COLS,
    ),
    keys=("utility",),
    rel_tol={c: 1e-12 for c in VALUE_COLS},
)
sys.exit(
    _check.report(
        problems,
        "pv1 per-station capacity and mean output",
        against=f"lab_data.pv1_haihen_capacity: nine areas row by row, {FROZEN} by its pin and "
        "its area totals",
    )
)
