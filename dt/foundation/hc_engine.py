#!/usr/bin/env python3
"""The national hosting capacity engine (hosting_capacity_v1).
Built on the same idea as the demand estimate (unified_residual_v1), one engine with an area config and method tiers, it writes
all ten areas to canonical.hosting_capacity in one pass. There is no per-area build: consistency first.

One formula for every area: a distribution substation can take PV until its reverse flow reaches the thermal capacity.
  Against the lowest daytime net load ml (measured; positive = still drawing power, negative = already in reverse flow),
  new PV dPV gives a reverse flow of dPV - ml.
  The thermal limit reverse flow <= opcap x k_reverse gives dPV <= opcap x k_reverse + ml.
  So HC_thermal = max(0, opcap x PF x k_reverse + ml). Existing PV is already inside ml.

Method tiers (the quality of the data, made visible):
  published      = the utility's own published available capacity (the best). Kyushu = kyuden_grid_capacity.  confidence=high
  thermal_screen = the formula above, on opcap (operating capacity).                                          confidence=med
  loadproxy      = areas without opcap: the peak load stands in for capacity. Promoted when P1 recovers opcap. confidence=low
Note: this is a screening indicator, not a network analysis (voltage rise, feeder flow). LT_true is not used."""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import io

import pandas as pd

from dt import db as _db

# ── Shared parameters (the same in every area; adjustable) ──────────────────────────────
K_REVERSE = 0.90  # allowed thermal loading for reverse flow (screening)
PF = 1.00  # MVA to MW approximation (screening)
DAY_LO, DAY_HI = 9, 15  # daytime hours (the PV generation window)
# Calibration: the median ratio of Kyushu's published HC (ground truth) to the opcap thermal screen is 0.27. Thermal capacity
# alone ignores the upstream network and existing connections and comes out about 3.7 times too high, so the screen's level is
# calibrated on the one area with real data.
# How well this screen ranks stations against Kyushu's official HC was noted before the
# migration and never stored. Not yet recomputed.
CALIB_DERATE = 0.27
# A sanity cap on opcap (the physical upper limit in MVA by voltage). Values read too high from the available-capacity PDFs
# (2056 MVA at 66 kV and the like: every line of the secondary voltage summed, or duplicated) are cut to a plausible range for a
# distribution substation, so HC has no outliers from them.
OPCAP_CAP = {6: 60, 7: 60, 11: 80, 22: 120, 33: 120, 66: 200, 77: 220, 110: 500, 154: 600, 187: 800}


def cap_opcap(opcap, kv):
    if opcap is None or pd.isna(opcap):
        return opcap
    lim = OPCAP_CAP.get(int(kv), 300) if (kv is not None and pd.notna(kv)) else 300
    return min(opcap, lim)


# ── Area config: only areas with a published source are listed. Others: opcap present -> thermal, absent -> loadproxy ──
HC_REGION_CONFIG = {
    "KYUSHU": dict(published="kyuden_grid_capacity", xcol="sub_norm", strip=True),
}
REGIONS = [
    "TEPCO",
    "CHUBU",
    "KANSAI",
    "KYUSHU",
    "TOHOKU",
    "HOKKAIDO",
    "HOKURIKU",
    "CHUGOKU",
    "SHIKOKU",
    "OKINAWA",
]


def fetch(sql):
    p = _db.psql(["-tA", "-F", "\t", "-c", sql], capture_output=True)
    return p.stdout.decode("utf-8", "replace")


def run(sql, stdin=None):
    args = [] + (["-c", sql] if stdin is None else ["-c", sql])
    p = _db.psql(args, input=stdin.encode("utf-8") if stdin else None, capture_output=True)
    return (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")).strip()


def df(sql, names):
    return pd.read_csv(io.StringIO(fetch(sql)), sep="\t", header=None, names=names, dtype=str)


def strip_nm(s):
    return str(s).replace("変電所", "").replace("変", "")  # cjk-ok: data


def _r(x):
    return None if x is None or pd.isna(x) else round(float(x), 3)


# ── 1) Every area: lowest daytime net load ml and the peak ───────────────────────────────
# ★2026-07-20: switched from scanning canonical.demand (a representative week, 168 h) on every run to canonical.station_features
#   (materialised from FY2024's full year of 8,760 h; 5,964 stations). (1) The daytime minimum and the peak are exact on a full-year
#   basis. (2) The scan of 55 million rows is gone. (3) The decision layer (DP1/DP3) shares the same features, so no definition
#   is held twice. product='v5_blind' = the blind estimate (HC does not use the reconciled one, so it stays verifiable).
load = df(
    """SELECT node_id, min_day_load_mw, peak_mw
  FROM canonical.station_features
  WHERE product='v5_blind' AND fiscal_year=2024""",
    ["node_id", "ml", "peak"],
)
load["ml"] = pd.to_numeric(load["ml"], errors="coerce")
load["peak"] = pd.to_numeric(load["peak"], errors="coerce")
L = load.set_index("node_id")

# ── 2) Every area: opcap (operating capacity) ─────────────────────────────────────
opc = df(
    "SELECT utility||':'||station_id, opcap_mva, voltage_kv FROM lab_data.substation_master WHERE opcap_mva>0",
    ["node_id", "opcap", "kv"],
)
opc["opcap"] = pd.to_numeric(opc["opcap"], errors="coerce")
opc["kv"] = pd.to_numeric(opc["kv"], errors="coerce")
OP = opc.set_index("node_id")[["opcap", "kv"]].to_dict("index")  # node_id -> {opcap,kv}

# ── 3) published: the national grid_capacity_norm (published available capacity), read for every utility ──────
# Each utility's station_norm is matched to node_id through the master's sub_norm (stripped). A new utility becomes published
# automatically.
pub = {}  # node_id -> dict(local,upstream,constraint,curtail)
gc = df(
    """SELECT utility, station_norm, available_local_mw, available_upstream_mw, cap_constraint, curtailment
           FROM public_data.grid_capacity_norm WHERE station_norm IS NOT NULL""",
    ["u", "k", "loc", "up", "cons", "cur"],
)
for c in ("loc", "up"):
    gc[c] = pd.to_numeric(gc[c], errors="coerce")
for U in gc["u"].unique():
    mk = df(
        _db.bind(
            "SELECT station_id, sub_norm FROM lab_data.substation_master WHERE utility=%s AND sub_norm IS NOT NULL",
            [U],
        ),
        ["sid", "sub"],
    )
    mk["k"] = mk["sub"].map(strip_nm)
    m2sid = mk.drop_duplicates("k").set_index("k")["sid"].to_dict()
    for _, r in gc[gc["u"] == U].iterrows():
        sid = m2sid.get(strip_nm(r["k"]))
        if sid:
            pub[f"{U}:{sid}"] = dict(loc=r["loc"], up=r["up"], cons=r["cons"], cur=r["cur"])

# ── 4) Every distribution substation node, evaluated in one pass ───────────────────────────────────────
nodes = df(
    """SELECT node_id, utility FROM canonical.node
              WHERE role IN ('leaf','transit','der','isolated','cascade','generation_mixed')""",
    ["node_id", "utility"],
)
rows = []
for _, n in nodes.iterrows():
    nid, u = n["node_id"], n["utility"]
    ml = L["ml"].get(nid)
    peak = L["peak"].get(nid)
    o = OP.get(nid)
    opcap = cap_opcap(o["opcap"], o["kv"]) if o else None  # sanity cap applied
    existing_pv = round(-ml, 3) if (ml is not None and pd.notna(ml) and ml < 0) else 0.0
    if nid in pub:  # ── published (Kyushu) ──
        p = pub[nid]
        loc = p["loc"]
        up = p["up"]
        hc = min([x for x in (loc, up) if pd.notna(x)], default=None)
        rows.append(
            (
                nid,
                u,
                _r(hc),
                _r(loc),
                _r(up),
                "published",
                (p["cons"] or "公式"),  # cjk-ok: data
                _r(opcap),
                _r(ml),
                existing_pv,
                "published_net",
                (p["cur"] or ""),
                "high",
            )
        )
    elif (
        opcap is not None and pd.notna(opcap) and ml is not None and pd.notna(ml)
    ):  # ── thermal_screen ──
        hc = max(0.0, (opcap * PF * K_REVERSE + ml) * CALIB_DERATE)  # Kyushu calibration (x0.27)
        rows.append(
            (
                nid,
                u,
                _r(hc),
                _r(hc),
                None,
                "thermal_screen",
                "熱容量・九州較正(指標)",  # cjk-ok: data
                _r(opcap),
                _r(ml),
                existing_pv,
                "reverse_flow",
                "",
                "med",
            )
        )
    elif ml is not None and pd.notna(ml) and peak is not None and pd.notna(peak):  # ── loadproxy ──
        hc = max(
            0.0, (peak * PF * K_REVERSE + ml) * CALIB_DERATE
        )  # stand-in capacity = peak load x calibration (promoted by P1's opcap)
        rows.append(
            (
                nid,
                u,
                _r(hc),
                _r(hc),
                None,
                "loadproxy",
                "負荷代理・九州較正(opcap欠落・P1で昇格)",  # cjk-ok: data
                None,
                _r(ml),
                existing_pv,
                "reverse_flow",
                "",
                "low",
            )
        )
    # a node with no load data either is left out (skip)

print(f"nodes evaluated={len(rows)}")
# ── 5) canonical.hosting_capacity replaced in full ──────────────────────────────
run("TRUNCATE canonical.hosting_capacity;")
cols = "node_id,utility,hc_mw,hc_local_mw,hc_upstream_mw,hc_method,constraint_type,opcap_mva,min_day_load_mw,existing_pv_mw,pv_source,curtailment,confidence"


def cell(v):
    return r"\N" if v is None else str(v).replace("\t", " ").replace("\n", " ")


data = "\n".join("\t".join(cell(v) for v in row) for row in rows)
out = run(
    f"COPY canonical.hosting_capacity ({cols}) FROM STDIN WITH (FORMAT text, NULL '\\N');",
    stdin=data + "\n",
)
print("COPY:", out[:80])
