"""From published line flows to nodal residuals.

Each published line series is attached to the substation where it is metered and, where possible,
to the substation at its far end. For substation i the nodal residual is

    R_i(t) = sum of s_l f_l(t) over lines metered at i
             - sum of s_l f_l(t) over lines metered elsewhere whose far end is i,

the part of the measured inflow that the measured outflows do not account for. Lines to generating
plants, interconnections, ties and directly supplied customers are excluded by name. Only line
series are read; transformer series never are.

Where the far end comes from:
  * nine areas: the direction label published with each series, "A→B" (B gains the flow);
  * Tokyo: the line endpoints decoded from the labels of the operator's system-record workbooks,
    which name the metering substation and the line.

A residual whose annual mean is below -0.5 MW is read as a reversed metering convention and its
sign is flipped; a residual whose annual mean is not above 0.5 MW is not a substation.
An hour without a published value counts as zero flow.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from .names import substation_key

_LINE_NAME_END = re.compile(r"\u7dda(No\.?\d*)?$")  # a trailing "line", or "line No. n"


def flow_matrix(lines: pd.DataFrame, grid: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hours of the grid x line series (MW, missing = 0) and the per-series labels."""
    meta = lines[["equipment_id", "equipment_name", "flow_positive_dir"]].drop_duplicates()
    if meta.equipment_id.duplicated().any():
        raise ValueError("a line series carries more than one name or direction")
    if lines.duplicated(["equipment_id", "hour"]).any():
        raise ValueError("a line series has the same hour twice")
    wide = lines.pivot(index="hour", columns="equipment_id", values="flow_mw")
    wide = wide.reindex(index=grid).fillna(0.0)
    wide = wide.reindex(columns=sorted(wide.columns))
    return wide, meta.set_index("equipment_id")


def _assemble(wide: pd.DataFrame, into: dict, out_of: dict, c: dict) -> pd.DataFrame:
    nodes = sorted(set(into) | set(out_of))
    R = pd.DataFrame(0.0, index=wide.index, columns=nodes)
    for n in nodes:
        for e in into.get(n, []):
            R[n] += wide[e]
        for e in out_of.get(n, []):
            R[n] -= wide[e]
    mean = R.mean()
    flip = mean < c["sign_flip_mean_residual_mw"]
    R.loc[:, flip] = -R.loc[:, flip]
    return R.loc[:, R.mean() > c["min_mean_residual_mw"]]


def residuals_from_direction_labels(
    lines: pd.DataFrame, c: dict, grid: pd.DatetimeIndex
) -> pd.DataFrame:
    """Nodal residuals of an area whose series carry a direction label 'A→B'."""
    wide, meta = flow_matrix(lines, grid)
    gen, tie = re.compile(c["generator_pattern"]), re.compile(c["tie_pattern"])
    into: dict[str, list[str]] = {}
    out_of: dict[str, list[str]] = {}
    for e in wide.columns:
        d = meta.at[e, "flow_positive_dir"]
        if pd.isna(d) or "→" not in str(d) or tie.search(str(d)):
            continue
        a, b = str(d).split("→")[0], str(d).split("→")[-1]
        if _LINE_NAME_END.search(b.strip()):  # the far end names a line, not a node
            continue
        ka, kb = substation_key(a), substation_key(b)
        if ka and not gen.search(a):
            out_of.setdefault(ka, []).append(e)
        if kb and not gen.search(b):
            into.setdefault(kb, []).append(e)
    return _assemble(wide, into, out_of, c)


def residuals_from_endpoint_table(
    lines: pd.DataFrame, endpoints: pd.DataFrame, c: dict, grid: pd.DatetimeIndex
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Tokyo: nodal residuals from the decoded line endpoints, and the own-line sums.

    Returns (R, own): R is the nodal residual; own is, for each substation, the sum of the line
    series metered at it (by the series name), without the far-end subtraction.
    """
    wide, meta = flow_matrix(lines, grid)
    gen, tie = re.compile(c["generator_pattern"]), re.compile(c["tie_pattern"])
    into: dict[str, list[str]] = {}
    out_of: dict[str, list[str]] = {}
    ed = endpoints[endpoints.is_line].sort_values("equipment_id", kind="mergesort")
    cols = set(wide.columns)
    for r in ed.itertuples(index=False):
        if r.equipment_id not in cols:
            continue
        if gen.search(str(r.header)) or tie.search(str(r.header)):
            continue
        k = substation_key(r.metering_station)
        if k:
            into.setdefault(k, []).append(r.equipment_id)
        if r.far_end_resolved and isinstance(r.far_end, str) and r.far_end and r.far_end != k:
            out_of.setdefault(r.far_end, []).append(r.equipment_id)
    R = _assemble(wide, into, out_of, c)
    own: dict[str, list[str]] = {}
    for e in wide.columns:
        nm = str(meta.at[e, "equipment_name"]) if pd.notna(meta.at[e, "equipment_name"]) else ""
        if gen.search(nm) or tie.search(nm):
            continue
        k = substation_key(nm)
        if k:
            own.setdefault(k, []).append(e)
    O = pd.DataFrame({n: sum(wide[e] for e in es) for n, es in sorted(own.items())})
    O = O.loc[:, O.mean() > c["min_mean_residual_mw"]]
    return R, O


def covered_hours(R: pd.DataFrame, balance_substations: list[str], c: dict) -> np.ndarray:
    """Hours in which the area's balances are measured: more than half of its balance substations
    carry a residual above 0.1 MW in magnitude."""
    if not balance_substations:
        return np.zeros(len(R), dtype=bool)
    live = (R[balance_substations].abs() > c["covered_hour_min_abs_residual_mw"]).mean(axis=1)
    return (live > c["covered_hour_min_share"]).to_numpy()
