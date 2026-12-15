"""Supply areas on the 1 km grid, the census covariates and the PV capacity of each substation.

No operator publishes the area served through each substation. Within each service area, every
cell of the national 1 km grid is assigned whole to the located substation of that area nearest to
it in latitude-longitude coordinates (Euclidean distance in degrees). Cells without residents or
businesses contribute nothing.

Over its cells a substation collects households (Population Census 2020), employees,
manufacturing employees and establishments (Economic Census 2021), and registered PV capacity in a
residential band (below 10 kW) and a commercial band (from 10 kW). Before PV capacity is used, it
is bounded by the substation's transformer capacity: a substation cannot host more PV than its
transformers can pass. The excess goes to the nearest substations of the same area that still have
room, the most over-allocated substation first, so no capacity is lost and every area keeps its
registered total.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

EARTH_RADIUS_KM = 6371.0088


def cell_centres(mesh_code: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and longitude of the centre of each 8-digit 1 km grid cell (JIS X 0410)."""
    c = np.asarray(mesh_code, dtype=np.int64)
    p, u = c // 1000000, (c // 10000) % 100
    q, v = (c // 1000) % 10, (c // 100) % 10
    r, w = (c // 10) % 10, c % 10
    lat = p / 1.5 + q * (5 / 60) + r * (30 / 3600) + 15 / 3600
    lon = u + 100 + v * (7.5 / 60) + w * (45 / 3600) + 22.5 / 3600
    return lat, lon


def assign_cells(cells: pd.DataFrame, owners: pd.DataFrame) -> pd.DataFrame:
    """Assign every cell of each area to the nearest owner of that area, in degrees.

    cells:  mesh_code, utility
    owners: utility, station_id, lat, lon (located substations)
    Returns mesh_code, utility, station_id. Owners at the same distance (substations listed at the
    same coordinates) are resolved in favour of the first station id in sorted order.
    """
    out = []
    for u, g in cells.groupby("utility", sort=True):
        o = owners[(owners.utility == u) & owners.lat.notna() & owners.lon.notna()]
        o = o.sort_values("station_id", kind="mergesort")
        lat, lon = cell_centres(g.mesh_code.to_numpy())
        k = min(4, len(o))
        d, j = cKDTree(np.column_stack([o.lat.to_numpy(), o.lon.to_numpy()])).query(
            np.column_stack([lat, lon]), k=k
        )
        d, j = d.reshape(len(lat), k), j.reshape(len(lat), k)
        i = np.where(d == d[:, :1], j, np.iinfo(np.int64).max).min(axis=1)
        out.append(
            pd.DataFrame(
                dict(
                    mesh_code=g.mesh_code.to_numpy(),
                    utility=u,
                    station_id=o.station_id.to_numpy()[i],
                )
            )
        )
    return pd.concat(out, ignore_index=True)


def owner_totals(
    assignment: pd.DataFrame,
    population: pd.DataFrame,
    economic: pd.DataFrame,
    pv_residential: pd.DataFrame,
    pv_commercial: pd.DataFrame,
) -> pd.DataFrame:
    """Sum the cell statistics over each owner's cells. Missing cells count as zero."""
    a = (
        assignment.merge(population, on="mesh_code", how="left")
        .merge(economic, on="mesh_code", how="left")
        .merge(pv_residential.rename(columns={"pv_kw": "pv_res_kw"}), on="mesh_code", how="left")
        .merge(pv_commercial.rename(columns={"pv_kw": "pv_com_kw"}), on="mesh_code", how="left")
    )
    cols = [
        "households",
        "employees",
        "manufacturing_employees",
        "establishments",
        "pv_res_kw",
        "pv_com_kw",
    ]
    a[cols] = a[cols].fillna(0.0)
    t = a.groupby(["utility", "station_id"], sort=True)[cols].sum().reset_index()
    t["tertiary_employees"] = t.employees - t.manufacturing_employees
    return t


def _xyz(lat, lon):
    la, lo = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float))
    return (
        np.column_stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)])
        * EARTH_RADIUS_KM
    )


def bound_pv(owners: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Bound each owner's PV capacity by its transformer capacity and pass on the excess.

    owners: utility, station_id, lat, lon, capacity_mw, pv_res_kw, pv_com_kw.
    The excess of an over-allocated owner moves, with that owner's residential/commercial split, to
    the owners of the same area nearest to it (great-circle distance) that still have room below
    their own capacity, each filled to its capacity before the next. Over-allocated owners are
    processed by descending excess, then by station id. An owner without capacity neither gives nor
    receives. Returns the bounded owners and a per-area summary.
    """
    out, summary = [], []
    for u, g in owners.groupby("utility", sort=True):
        g = g.sort_values("station_id", kind="mergesort").reset_index(drop=True)
        res = g.pv_res_kw.to_numpy(float).copy()
        com = g.pv_com_kw.to_numpy(float).copy()
        tot = res + com
        cap = g.capacity_mw.fillna(0.0).to_numpy(float) * 1000.0
        located = (g.lat.notna() & g.lon.notna()).to_numpy()
        pts = _xyz(g.lat.fillna(0.0), g.lon.fillna(0.0))
        over = np.where((tot > cap) & (cap > 0))[0]
        excess0 = float(np.sum(tot[over] - cap[over]))
        order = sorted(over, key=lambda i: (-(tot[i] - cap[i]), g.station_id.iloc[i]))
        stranded = 0.0
        cand = np.where(located)[0]
        for i in order:
            excess = tot[i] - cap[i]
            share_res = res[i] / max(tot[i], 1e-9)
            tot[i], res[i], com[i] = cap[i], cap[i] * share_res, cap[i] * (1.0 - share_res)
            if not located[i]:
                stranded += excess
                continue
            d = np.linalg.norm(pts[cand] - pts[i], axis=1)
            for j in cand[np.argsort(d, kind="stable")]:
                if excess <= 1e-6:
                    break
                if j == i or cap[j] <= 0:
                    continue
                room = cap[j] - tot[j]
                if room <= 1e-6:
                    continue
                take = min(room, excess)
                tot[j] += take
                res[j] += take * share_res
                com[j] += take * (1.0 - share_res)
                excess -= take
            if excess > 1e-6:
                stranded += excess
        before = float(g.pv_res_kw.sum() + g.pv_com_kw.sum())
        assert abs(float(tot.sum()) - before) < 1.0, f"{u}: PV capacity not conserved"
        summary.append(
            dict(
                utility=u,
                substations_over_capacity=len(over),
                excess_mw=excess0 / 1000.0,
                stranded_mw=stranded / 1000.0,
                total_mw=before / 1000.0,
            )
        )
        out.append(g.assign(pv_res_kw=res, pv_com_kw=com))
    return pd.concat(out, ignore_index=True), pd.DataFrame(summary)


def substation_totals(owners: pd.DataFrame, keyed_locations: pd.DataFrame) -> pd.DataFrame:
    """Sum owner totals to substation keys (a key whose name is listed twice owns both cell sets)."""
    k = keyed_locations[["utility", "station_id", "substation"]]
    t = owners.merge(k, on=["utility", "station_id"], how="inner")
    cols = [
        "households",
        "employees",
        "manufacturing_employees",
        "tertiary_employees",
        "establishments",
        "pv_res_kw",
        "pv_com_kw",
    ]
    s = t.groupby(["utility", "substation"], sort=True)[cols].sum().reset_index()
    s["pv_res_mw"] = s.pv_res_kw / 1000.0
    s["pv_com_mw"] = s.pv_com_kw / 1000.0
    s["pv_mw"] = s.pv_res_mw + s.pv_com_mw
    return s.drop(columns=["pv_res_kw", "pv_com_kw"])
