"""A fixed database for the nine estimation scripts of slice 6a (#345): a fake `dt.db` that records every statement and serves fixed rows.

Used by tests/unit/test_foundation_binds.py. Each script is driven on it (through runpy for the scripts that query when they run), and what
the script produces is hashed: frames, COPY bodies, written files and statements, and p0's calibration output. The rows are made up and
small; they are built from integer arithmetic only (no np.sin), so a value does not depend on a CPU's last bit. No database."""

import csv
import hashlib
import importlib
import io
import re
import subprocess

import numpy as np
import pandas as pd

from dt.db import bind

UTILITIES = [
    "HOKKAIDO",
    "TOHOKU",
    "TEPCO",
    "CHUBU",
    "HOKURIKU",
    "KANSAI",
    "CHUGOKU",
    "SHIKOKU",
    "KYUSHU",
    "OKINAWA",
]
IDX = pd.date_range("2024-04-01", periods=8760, freq="h")
TS = IDX.strftime("%Y-%m-%d %H:00")
MONTHS = [
    f"{y}-{m:02d}" for y, m in [(2024, m) for m in range(4, 13)] + [(2025, m) for m in range(1, 4)]
]
HOURS_IN = {ym: int((IDX.strftime("%Y-%m") == ym).sum()) for ym in MONTHS}


def sha(data):
    """sha256 of text or bytes."""
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def frame_sha(df):
    """sha256 of a frame as CSV: equal digests are equal frames, value for value and label for label."""
    return sha(df.to_csv(lineterminator="\n"))


def file_sha(path):
    return sha(open(path, "rb").read())


def _utility(text, alias=""):
    m = re.search(rf"{re.escape(alias)}utility='(\w+)'", text)
    return m.group(1) if m else None


class FakeDB:
    """Stands in for dt.db's frame and psql. `serve(text)` gives a frame's rows (a list of tuples) or psql's stdout (a str)."""

    def __init__(self, serve):
        self.serve = serve
        self.sent = []  # every statement, as the server would receive it
        self.inputs = []  # what psql was given on stdin

    def frame(self, sql, names, num=(), options=None, *, params=None):
        text = bind(sql, params)
        self.sent.append(text)
        rows = self.serve(text) or []
        if not rows:
            return pd.DataFrame(columns=list(names), dtype=str)
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(rows)
        df = pd.read_csv(io.StringIO(buf.getvalue()), names=list(names), dtype=str)
        for c in num:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df

    def psql(self, args, options=None, strict=False, **run):
        args = list(args)
        sql = next(
            (args[i + 1] for i, a in enumerate(args) if re.fullmatch(r"-[A-Za-z]*c", a)), None
        )
        data = run.get("input")
        if sql is not None:
            self.sent.append(sql)
        if data is not None:
            self.inputs.append(data.decode("utf-8") if isinstance(data, bytes) else data)
        out = self.serve(sql) if sql is not None else ""
        return subprocess.CompletedProcess(
            args, 0, (out if isinstance(out, str) else "").encode("utf-8"), b""
        )

    def install(self, monkeypatch):
        """Replace frame and psql on dt.db and dt.db.client as a script will import them now (another test may have re-imported them)."""
        for name in ("dt.db", "dt.db.client"):
            mod = importlib.import_module(name)
            monkeypatch.setattr(mod, "frame", self.frame)
            monkeypatch.setattr(mod, "psql", self.psql)
        return self


def tsv(rows, sep="\t"):
    return "".join(sep.join("" if v is None else str(v) for v in r) + "\n" for r in rows)


def csv_text(rows, header=None):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    if header:
        w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


# ── dt/calib/dd_monthly_factor.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
REGN = {
    1: "HOKKAIDO",
    2: "TOHOKU",
    4: "CHUBU",
    5: "HOKURIKU",
    6: "KANSAI",
    7: "CHUGOKU",
    8: "SHIKOKU",
    9: "KYUSHU",
    10: "OKINAWA",
}
T_MONTH = {
    4: 15.0,
    5: 19.0,
    6: 23.0,
    7: 28.0,
    8: 30.0,
    9: 26.0,
    10: 20.0,
    11: 13.0,
    12: 8.0,
    1: 5.0,
    2: 6.0,
    3: 10.0,
}
T_AREA = {
    "HOKKAIDO": -6.0,
    "TOHOKU": -3.0,
    "TEPCO": 0.0,
    "CHUBU": 0.5,
    "HOKURIKU": -1.0,
    "KANSAI": 1.0,
    "CHUGOKU": 0.5,
    "SHIKOKU": 1.5,
    "KYUSHU": 2.0,
    "OKINAWA": 7.0,
}
DD_JUDGED = ["TOHOKU", "KANSAI", "CHUGOKU", "HOKURIKU", "SHIKOKU", "OKINAWA", "HOKKAIDO"]
DD_STATIONS = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"]


def _cites():
    out = {"TEPCO": [100, 101]}
    for code, u in REGN.items():
        out[u] = [code * 10000 + 1, code * 10000 + 2]
    return out


def dd_temperature_csv():
    """cite,d,tc: the daily mean temperature of each cite, constant within a month."""
    days = pd.date_range("2024-04-01", "2025-03-31", freq="D")
    rows = []
    for u, cites in _cites().items():
        for j, cite in enumerate(cites):
            for d in days:
                rows.append((cite, d.strftime("%Y-%m-%d"), T_MONTH[d.month] + T_AREA[u] + 0.5 * j))
    return csv_text(rows)


def dd_shape(u):
    """1 + 0.01 HDD + 0.02 CDD per month: the truth's monthly shape, linear in the degree days the script computes."""
    out = []
    for ym in MONTHS:
        t = [T_MONTH[int(ym[5:])] + T_AREA[u] + 0.5 * j for j in range(2)]
        h = np.mean([max(18.0 - x, 0.0) for x in t])
        c = np.mean([max(x - 22.0, 0.0) for x in t])
        out.append(1 + 0.01 * h + 0.02 * c)
    return dict(zip(MONTHS, out, strict=True))


def _hourly(base, shape):
    ym = IDX.strftime("%Y-%m")
    return np.array(
        [
            round(base * shape[m] + 0.01 * (h % 24), 6)
            for m, h in zip(ym, range(len(IDX)), strict=True)
        ]
    )


def dd_serve(text):
    if "to_char(v.ts,'YYYY-MM')" in text:
        return [(ym, 100 * dd_shape("TEPCO")[ym]) for ym in MONTHS]
    if "tepco_bank_fy2024_full" in text:
        sh = dd_shape("TEPCO")
        return [
            (nm, ym, round(b * sh[ym] * HOURS_IN[ym], 6), HOURS_IN[ym])
            for nm, b in (("T1", 10.0), ("T2", 20.0), ("T3", 5.0))
            for ym in MONTHS
        ]
    if "SELECT DISTINCT station_id" in text:
        return [("T1",), ("T2",)]
    if "src='z2'" in text:
        return [(ym, 100.0 + 2.0 * (i % 3)) for i, ym in enumerate(MONTHS)]
    if "validation.flow_lt_truth" in text:
        u = _utility(text)
        sh = dd_shape(u)
        rows = []
        for k, nm in enumerate(DD_STATIONS):
            v = _hourly(5.0 + k, sh)
            rows += [(nm, ts, x) for ts, x in zip(TS, v, strict=True)]
        return rows
    if "station_id, src, to_char" in text:
        flat = dict.fromkeys(MONTHS, 1.0)
        rows = []
        for k, nm in enumerate(DD_STATIONS[:-1]):  # Foxtrot has truth and no estimate
            v = _hourly(4.5 + k, flat)
            src = "z1" if k == 1 else "z2"
            rows += [(nm, src, ts, x) for ts, x in zip(TS, v, strict=True)]
        return rows
    return []


# ── dt/calib/p0_phantom_lf.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
# (name, cap, units, sec, pri, truth or None): loaded and phantom stations mixed over the features, so the classifier does not separate them.
P0_TEPCO = [
    ("Aoba", 40.0, 2, "6.6kV", "154kV", 15.0),
    ("Bando", 30.0, 3, "6.6kV", "66kV", None),
    ("Chuo", 60.0, 3, "6.6kV", "154kV", 25.0),
    ("Daini", 20.0, 1, "6.6kV", "66kV", 6.0),
    ("Ebara", 45.0, 2, "6.6kV", "", None),
    ("Fuchu", 80.0, 4, "6.6kV", "154kV", 30.0),
    ("Gotanda", 25.0, 2, "6.6kV", "66kV", None),
    ("Hino", 35.0, 2, "6.6kV", "66kV", 12.0),
    ("Ikebe", 15.0, 1, "6.6kV", "", 0.3),
    ("Jingu", 70.0, 3, "6.6kV", "154kV", None),
    ("Kamata", 55.0, 3, "6.6kV", "66kV", 21.0),
    ("O'Hara", 28.0, 2, "6.6kV", "66kV", 9.0),
    ("Mita", 50.0, 2, "66kV", "154kV", 40.0),  # an upper-voltage secondary: dropped
    ("Nerima", 33.0, 2, "22kV", "66kV", None),  # 22 kV without distribution: dropped
]
P0_HH = {
    "Aoba": 9000,
    "Bando": 2000,
    "Chuo": 15000,
    "Daini": 4000,
    "Ebara": 7000,
    "Fuchu": 12000,
    "Gotanda": 3000,
    "Hino": 8000,
    "Ikebe": 1000,
    "Jingu": 11000,
    "Kamata": 10000,
    "OHara": 6000,
    "Mita": 5000,
    "Nerima": 2500,
}


def _p0_roster(u):
    if u == "TEPCO":
        return [r[:5] for r in P0_TEPCO]
    i = UTILITIES.index(u)
    return [
        (f"{u.title()}{k}", 10.0 + 7 * k + i, 1 + k % 3, "6.6kV", "66kV" if k % 2 else "154kV")
        for k in range(6)
    ]


def _p0_cov(u):
    if u == "TEPCO":
        return [(nm, hh, hh // 3, hh // 7) for nm, hh in sorted(P0_HH.items())]
    return [
        (nm, 3000 + 500 * k, 1000 + 100 * k, 400 + 10 * k)
        for k, (nm, *_rest) in enumerate(_p0_roster(u))
    ]


def p0_serve(text):
    if "WITH ros AS" in text:
        return [r[:5] + (r[5],) for r in P0_TEPCO]
    if "SELECT k.key, avg(x.mw)" in text:
        return sorted((nm.replace("'", ""), t) for nm, *_r, t in P0_TEPCO if t is not None)
    if "mesh_substation_allocation" in text:
        return _p0_cov(_utility(text, "a."))
    if "area_demand_by_voltage" in text:
        return [(u, 100.0 + 10 * i) for i, u in enumerate(sorted(UTILITIES))]
    if "FROM canonical.haihen_roster" in text:
        return _p0_roster(_utility(text))
    return []


# ── dt/foundation/hc_engine.py ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _hc_nodes():
    return [(f"{u}:{u[:2]}{k}", u) for u in UTILITIES for k in range(3)]


def hc_serve(text):
    if text is None or text.startswith(("TRUNCATE", "COPY")):
        return ""
    if "station_features" in text:
        return tsv(
            (nid, -2.5 + i if i % 4 else "", 10 + i) for i, (nid, _u) in enumerate(_hc_nodes())
        )
    if "opcap_mva>0" in text:
        return tsv(
            (nid, 20 + 7 * i, (66, 22, 154)[i % 3])
            for i, (nid, _u) in enumerate(_hc_nodes())
            if i % 3
        )
    if "grid_capacity_norm" in text:
        return tsv(
            (u, f"{u[:2]}{k}", 3.5 + k, 2.0 + k if k else "", "thermal", "")
            for u in UTILITIES
            for k in range(2)
        )
    if "sub_norm IS NOT NULL" in text:
        u = _utility(text)
        return tsv((f"{u[:2]}{k}", f"{u[:2]}{k}") for k in range(3))
    if "canonical.node" in text:
        return tsv(_hc_nodes())
    return ""


# ── dt/foundation/keitozu_integrate.py ────────────────────────────────────────────────────────────────────────────────────────────────────────
KEITOZU_EDGES = csv_text(
    [
        ("LA1L", "Minami", "kita", False, True),
        ("LB1L", "Kita", "Higashi", True, True),
        ("LC1L", "Nishi", "", False, True),
        ("TR1", "Kita", "", False, False),
    ],
    header=("dev", "meas", "far", "far_hit", "is_line"),
)
KEITOZU_PROPOSALS = csv_text(
    [
        ("kita", "Kita", "proposal", True, 3),
        ("nishi", "Nishi", "proposal", False, 3),
        ("higashi", "Higashi", "noise", True, 5),
    ],
    header=("fbase", "far2", "cls", "geo_ok", "votes"),
)
KEITOZU_STATIONS = ["Kita", "Higashi", "Nishi", "Minami"]


def keitozu_region(region, blend=True):
    """compute_region's answer on the fixture: Kita and Higashi change layer."""
    h = np.arange(len(IDX)) % 24
    net = [np.round(10.0 + k + 0.2 * h, 6) for k in range(len(KEITOZU_STATIONS))]
    return {"stations": list(KEITOZU_STATIONS), "src": ["z1", "z1", "z2", "z2"], "net": net}


def keitozu_serve(text):
    if "tepco_yosochoryu_line" in text:
        return [("LA2L", "Minami", "Kita"), ("LB2L", "Kita", "Ueno")]
    if "GROUP BY 1,2" in text:
        return [(k, s) for k, s in zip(KEITOZU_STATIONS, ["z2", "z2", "z2", "z2"], strict=True)]
    if "tepco_bank_fy2024_full" in text:
        h = np.arange(len(IDX)) % 24
        return [
            (nm, ts, x)
            for k, nm in enumerate(("Kita", "Higashi"))
            for ts, x in zip(TS, np.round(9.0 + k + 0.25 * h, 6), strict=True)
        ]
    if "demand_net_mw" in text:
        h = np.arange(len(IDX)) % 24
        return [
            (nm, ts, x)
            for k, nm in enumerate(("Kita", "Higashi"))
            for ts, x in zip(TS, np.round(8.0 + k + 0.1 * h, 6), strict=True)
        ]
    return []


# ── dt/foundation/build_v5r_reconciled.py ─────────────────────────────────────────────────────────────────────────────────────────────────────
GIT_COMMIT = "abc1234"


def v5r_serve(text):
    if "area_demand_by_voltage" in text:
        i = UTILITIES.index(_utility(text))
        return tsv(((ym, 1000.0 + 10 * i + 5 * (k % 4)) for k, ym in enumerate(MONTHS)), sep="|")
    if "estimated_demand_fy2024 WHERE" in text:
        i = UTILITIES.index(_utility(text))
        return tsv(((ym, 950.0 + 7 * i + 3 * (k % 5)) for k, ym in enumerate(MONTHS)), sep="|")
    if text.startswith("SELECT count(*)"):
        return "12\n"
    return ""


def fake_git(real_run):
    def run(args, *a, **k):
        if list(args[:2]) == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(args, 0, (GIT_COMMIT + "\n").encode(), b"")
        return real_run(args, *a, **k)

    return run


def without_timestamp(text):
    """The statements with build_v5r's wall-clock timestamp (TS, taken at run time) written as <TS>."""
    return re.sub(r"'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d'", "'<TS>'", text)


# ── dt/foundation/compute_pv_regional_fy2024.py ───────────────────────────────────────────────────────────────────────────────────────────────
PV_MUNIS = [
    ("Akita-shi", "TOHOKU", 39.7, 140.1),
    ("Sendai-shi", "TOHOKU", 38.3, 140.9),
    ("Kofu-shi", "TEPCO", 35.7, 138.6),
    ("Chiba-shi", "TEPCO", 35.6, 140.1),
]
PV_SITES = [
    (1101, 39.6, 140.0, "msm"),
    (1102, 38.2, 140.8, "msm"),
    (101, 35.6, 138.5, "zip_haihen"),
    (102, 35.5, 140.0, "zip_haihen"),
]


def pv_serve(text):
    if "pv1_fit_muni_capacity" in text:
        return csv_text(
            (m, u, 100.0 + 10 * k, 50.0 + k, 200.0, 0.0 if k % 2 else 900.0)
            for k, (m, u, _a, _b) in enumerate(PV_MUNIS)
        )
    if "public_data.msm_site" in text:
        order = sorted(PV_SITES, key=lambda s: (0 if s[3] == "zip_haihen" else 1, s[0]))
        return csv_text((c, la, lo) for c, la, lo, _s in order)
    if "admin_city_simplified" in text:
        return csv_text((m, la, lo) for m, _u, la, lo in PV_MUNIS)
    if "public_data.msm_weather" in text:
        y, m = map(int, re.search(r"datetime>='(\d{4})-(\d\d)-01'", text).groups())
        hours = pd.date_range(
            f"{y}-{m:02d}-01", periods=pd.Timestamp(f"{y}-{m:02d}-01").days_in_month * 24, freq="h"
        )
        rows = []
        for cite, *_r in sorted(PV_SITES):
            for t in hours:
                sun = max(0, 6 - abs(t.hour - 12))
                rows.append(
                    (cite, t.strftime("%Y-%m-%d %H:%M:%S"), 280 + m + (cite % 7), 120.0 * sun)
                )
        return csv_text(rows)
    if "pv_regional_gen" in text:
        return "TEPCO,2024-04-01 00:00:00,0.0\n"
    return ""


# ── dt/foundation/pv1_haihen_alloc.py ─────────────────────────────────────────────────────────────────────────────────────────────────────────
PV1_AREAS = ["HOKURIKU", "KANSAI", "TOHOKU"]


def pv1_serve(text):
    if "mesh_substation_allocation" in text:
        return csv_text(
            (f"City{k % 3}", u, f"{u[:2]}{k:02d}", 1.0 + k) for u in PV1_AREAS for k in range(4)
        )
    if "pv1_fit_muni_capacity" in text:
        return csv_text(
            ((f"City{k}", u, 1000.0 * (k + 1), 500.0, 250.0) for u in PV1_AREAS for k in range(3)),
            header=("muni", "utility", "ac_lt10_kw", "ac_10_50_kw", "ac_50_2000_kw"),
        )
    if "pv1_totalgen_regional" in text:
        return csv_text((u, 12.5 + i) for i, u in enumerate(PV1_AREAS))
    if "GROUP BY 1) TO STDOUT" in text:  # the frozen area's totals
        return csv_text([("HOKURIKU", "1.0", "2.0", "3.0", "4.0", "5.0", "6.0")])
    if "pv1_haihen_capacity" in text and "<>" in text:
        return csv_text(
            (u, f"{u[:2]}{k:02d}", "0.5", "0.25", "0.125", "1.0", "0.875", "0.3")
            for u in PV1_AREAS[1:]
            for k in range(4)
        )
    if "pv1_haihen_capacity" in text:
        return "HOKURIKU,HO00,0.1,0.2,0.3,0.4,0.5,0.6\n"
    return ""


# ── dt/foundation/build_canonical_roster.py ───────────────────────────────────────────────────────────────────────────────────────────────────
def roster_master_serve(text):
    u = _utility(text)
    return tsv(
        (
            f"{u[:2]}{k:02d}",
            ("O'Hara", "Kita", "Kita", "Minami")[k],
            f"{130 + k}.5",
            f"{33 + k}.25",
            k % 2,
        )
        for k in range(4)
    )


# ── dt/foundation/p4_hokuriku_repair.py ───────────────────────────────────────────────────────────────────────────────────────────────────────
def p4_serve(text):
    if "substation_master" in text:
        return [("RK001", "Kanazawa"), ("RK002", "Toyama")]
    if "haihen_roster" in text:
        return [
            ("Kanazawa", 36.56, 136.65),
            ("Kita-Kanazawa", 36.6, 136.66),
            ("O'Hara", 36.7, 136.7),
            ("Nanto", None, None),
            ("Kita-Kanazawa", 36.61, 136.67),
        ]
    return []
