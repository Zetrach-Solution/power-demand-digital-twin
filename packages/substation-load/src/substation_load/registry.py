"""The substation list: which published substations are distribution substations, and their capacity.

The operators' capacity tables list every substation of an area with its secondary voltage and
transformer capacity. A listed row is not a distribution substation if

  * it is an upstream substation: a secondary voltage of 66 kV or higher, or a capacity above
    150 MW;
  * it is a supply point for extra-high-voltage customers: its secondary voltages are 22 or 33 kV
    only;
  * it is a switching or intermediate station, by name.

The remaining rows are keyed by substation name. The estimate covers the distribution substations
that also appear in the located substation list, which ties them to a supply area.
"""
from __future__ import annotations

import re

import pandas as pd

from .names import substation_key


def _is_distribution(row, c: dict) -> bool:
    sec = row.sec_kv
    if any(v in sec for v in c["upstream_secondary_kv"]):
        return False
    if row.capacity_mw > c["upstream_capacity_mw"]:
        return False
    if re.search(c["excluded_name_pattern"], str(row["name"])):
        return False
    if re.search(c["ehv_supply_secondary_kv_pattern"], sec) and not re.search(
            c["distribution_voltage_pattern"], sec):
        return False
    return True


def distribution_substations(capacity_tables: pd.DataFrame, c: dict) -> pd.DataFrame:
    """One row per (utility, substation key): the distribution substations of the capacity tables.

    Capacity is the listed equipment capacity, or the operating capacity where no equipment capacity
    is listed. Rows without either are not substations. A key listed twice keeps the row that sorts
    first by name and then by descending capacity.
    """
    r = capacity_tables.copy()
    r["equip_mw"] = r.equip_mw.fillna(0.0)
    r["opcap_mw"] = r.opcap_mw.fillna(0.0)
    r = r[(r.equip_mw > 0) | (r.opcap_mw > 0)].copy()
    r["capacity_mw"] = r.equip_mw.where(r.equip_mw > 0, r.opcap_mw)
    r["sec_kv"] = r.sec_kv.fillna("").astype(str)
    r = r[r.apply(_is_distribution, axis=1, c=c)].copy()
    r["substation"] = r["name"].map(substation_key)
    r = r[r.substation != ""]
    r = r.sort_values(["utility", "name", "capacity_mw"], ascending=[True, True, False],
                      kind="mergesort")
    r = r.drop_duplicates(["utility", "substation"], keep="first")
    return r[["utility", "substation", "name", "capacity_mw"]].reset_index(drop=True)


def located_keys(locations: pd.DataFrame) -> pd.DataFrame:
    """The located substation list keyed by name: (utility, station_id, substation, lat, lon, ...)."""
    m = locations.copy()
    m["substation"] = m.station_name.fillna(m.station_id).astype(str).map(substation_key)
    return m


def substation_list(capacity_tables: pd.DataFrame, locations: pd.DataFrame,
                    c: dict) -> pd.DataFrame:
    """The substations the estimate covers: distribution substations of the capacity tables that
    appear in the substation list with a location. Sorted by utility and key."""
    d = distribution_substations(capacity_tables, c)
    m = located_keys(locations)
    listed = m[m.lat.notna() & m.lon.notna()][["utility", "substation"]].drop_duplicates()
    out = d.merge(listed, on=["utility", "substation"], how="inner")
    return out.sort_values(["utility", "substation"], kind="mergesort").reset_index(drop=True)
