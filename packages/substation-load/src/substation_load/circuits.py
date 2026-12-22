"""Measured circuit levels, Eq. (circuit).

The Tokyo operator's system records show which distribution substations each 66 kV circuit
supplies, and the hourly flow of the circuit is published. Where a circuit supplies only
distribution substations, its annual mean flow is divided among them by their transformer capacity
(capacity over the summed capacity of the substations on the circuit), and that share replaces the
modelled level if it is consistent with it:

    L_i = F_i   if   0.6 <= F_i / (C_i lambda_i) <= 1.4   and  C_i lambda_i > 0.5 MW.

A circuit is used only if the records grade its reading as confirmed and show it supplying
substations, it carries no directly supplied customers and no generators, and a published series
exists for it at its busbar. A circuit published at both of its ends is valued from both ends (see
the [implementation] constants). Where two circuits claim one substation, the first in busbar then
circuit order is kept.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .names import circuit_key


def _circuit_series(lines: pd.DataFrame, duplicates: set[str], c: dict, grid: pd.DatetimeIndex):
    d = lines[lines.scope.astype(str).str.split("/").str[0] == c["circuit_voltage_scope"]]
    d = d[~d.equipment_id.isin(duplicates)]
    W = d.pivot(index="hour", columns="equipment_id", values="flow_mw").reindex(grid)
    W = W.reindex(columns=sorted(W.columns))
    meta = d.drop_duplicates("equipment_id").set_index("equipment_id")
    meta["circuit"] = meta.equipment_no.map(circuit_key)
    return W, meta


def circuit_values(
    lines: pd.DataFrame,
    members: pd.DataFrame,
    grades: pd.DataFrame,
    connections: pd.DataFrame,
    duplicates: set[str],
    c: dict,
    grid: pd.DatetimeIndex,
) -> pd.DataFrame:
    """One row per circuit read in the records: its annual mean flow and whether it is usable."""
    W, meta = _circuit_series(lines, duplicates, c, grid)
    grade = {(r.busbar, r.circuit): (r.kind, r.grade) for r in grades.itertuples()}

    def counted(col):
        out = {}
        for (b, f), g in connections.groupby(["busbar", "circuit"], sort=True):
            v = sorted(set(g[col].dropna()))
            if len(v) > 1:
                raise ValueError(f"{b} / {f}: conflicting counts of {col}: {v}")
            if v:
                out[(b, f)] = v[-1]
        return out

    customers, generators = counted("direct_customers"), counted("generators")

    by_circuit: dict = {}
    for e in W.columns:
        by_circuit.setdefault(meta.at[e, "circuit"], {}).setdefault(
            meta.at[e, "equipment_name"], []
        ).append(e)

    rows = []
    for (bus, f), g in members.groupby(["busbar", "circuit"], sort=True):
        kind, gr = grade.get((bus, f), ("", ""))
        ids = by_circuit.get(circuit_key(f), {}).get(bus, [])
        value = (
            float(np.nanmean(np.abs(np.nansum(W[ids].to_numpy(float), axis=1)))) if ids else np.nan
        )
        # both ends published: value the load tapped on the circuit
        stations = by_circuit.get(circuit_key(f), {})
        far = [v for k_, v in stations.items() if k_ != bus]
        if ids and len(stations) == 2 and far:
            A = np.nansum(W[ids].to_numpy(float), axis=1)
            B = np.nansum(W[far[0]].to_numpy(float), axis=1)
            live = (np.abs(A) > c["two_end_live_mw"]) & (np.abs(B) > c["two_end_live_mw"])
            agree = (
                live.sum() >= c["two_end_min_live_hours"]
                and float((np.sign(A[live]) == np.sign(B[live])).mean()) > 0.5
            )
            value = float(np.mean(np.abs(A - B))) if agree else float(np.mean(np.abs(A + B)))
        cu, ge = customers.get((bus, f)), generators.get((bus, f))
        usable = (
            bool(ids)
            and kind == "to_substations"
            and gr == "confirmed"
            and cu is not None
            and cu == 0
            and not (ge is not None and ge > 0)
        )
        rows.append(
            dict(
                busbar=bus,
                circuit=f,
                kind=kind,
                grade=gr,
                n_series=len(ids),
                direct_customers=cu,
                generators=ge,
                value_mw=value,
                usable=usable,
                substations=" ".join(sorted(set(g.substation.dropna()))),
            )
        )
    return pd.DataFrame(rows)


def measured_levels(circuits: pd.DataFrame, levels: pd.DataFrame, c: dict) -> pd.DataFrame:
    """Accepted circuit levels for the substations of the estimate.

    levels: substation, capacity_mw, level_mw (the modelled level), for one area.
    Returns substation, level_mw, ratio, busbar, circuit.
    """
    lev = levels.set_index("substation")
    lo, hi = c["circuit_ratio"]
    out = {}
    for r in (
        circuits[circuits.usable].sort_values(["busbar", "circuit"], kind="stable").itertuples()
    ):
        targets = [
            k for k in r.substations.split() if k in lev.index and lev.at[k, "capacity_mw"] > 0
        ]
        if not targets:
            continue
        cap = lev.loc[targets, "capacity_mw"].to_numpy(float)
        for k, share in zip(targets, cap / cap.sum(), strict=True):
            if k in out:
                continue
            model = float(lev.at[k, "level_mw"])
            if not np.isfinite(model) or model <= c["circuit_min_model_level_mw"]:
                continue
            ratio = r.value_mw * share / model
            if lo <= ratio <= hi:
                out[k] = (r.value_mw * share, ratio, r.busbar, r.circuit)
    return pd.DataFrame(
        [
            dict(substation=k, level_mw=v[0], ratio=v[1], busbar=v[2], circuit=v[3])
            for k, v in sorted(out.items())
        ],
        columns=["substation", "level_mw", "ratio", "busbar", "circuit"],
    )
