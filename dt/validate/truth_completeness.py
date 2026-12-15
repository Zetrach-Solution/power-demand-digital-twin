#!/usr/bin/env python3
"""Rebuild `validation.truth_completeness` in memory and check it against the live table.

IWA-134 (Foundation milestone IWA-119, ledger row 1). The live table had no generator
in this repository. It was made by the pre-migration workspace's
`archive/legacy_b8era/analysis/unified/stage2_accuracy_report.py`, section 2 (lines 57-77;
the statement itself is lines 59-74). The full archive path is in the pull request for
IWA-134; an absolute path may not appear here (the pre-commit hook no-host-path). This module restates that
rule and reads the same three inputs. It changes nothing: it reads, rebuilds
in memory, and compares. It has no write path, and none should be added here. Only
`dt.ingest` may write the `validation` schema (`governance/policies/layering.yaml`), and
rewriting this table is reserved to the project lead (decision 0008, section 2).

The rule, as the archive ran it:

- **Banks.** For each area and truth-side key, `n_bank` is the number of distinct
  `equipment_id` values in `validation.flow_lt_truth` for fiscal year 2024. The rows are
  joined to `validation.station_key_map` on (utility, `kind='truth'`,
  `src_name = equipment_name`), so several equipment names that share a key count
  together.
- **Units.** Each bank key is left-joined to `canonical.haihen_roster` on the same area,
  where the roster name with every suffix of ROSTER_SUFFIX (substation, switching station,
  distribution tower) removed equals the key.
  `units` is the roster's `units` column, raw. A key with no roster match gets NULL.
  A key matching several roster rows gets one output row per match (Kansai, today).
  The archive also defined a CTE that coalesced `units` to 0, but never used it. The
  join reads the roster directly, so a NULL stays NULL.
- **Complete.** `n_bank >= units AND units > 0`, in SQL's three-valued logic: NULL when
  `units` is NULL, false when `units` is 0.
- **TEPCO.** The archive then appended one row per `station_key_map` row with
  `utility='TEPCO'` and `kind='truth'`: `('TEPCO', key, 99, 1, true)`, because TEPCO's
  published truth covers every station. TEPCO rows that also come out of the bank rule
  stay, so a TEPCO key appears twice.

The table has no primary key and its natural key (utility, key) is not unique. The check
therefore compares the multiset of rows under each (utility, key), on every column,
exactly. It fails on any missing, extra or different row, on a column list or type that
differs from the one below, and on an empty rebuild or an empty live table.

Keys are truth-side norm2 keys, not a rung of the station-count ladder. The bridge to
the register (`station_key_map`, `kind='master'`) is not used here.

Usage:
    DT_DB_CONTAINER=<container> python dt/validate/truth_completeness.py --check
    DT_DB_CONTAINER=<container> python dt/validate/truth_completeness.py   (summary only)
"""

import argparse
import collections
import json
import pathlib
import re
import sys

import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent

TABLE = "validation.truth_completeness"
COLUMNS = ["utility", "key", "n_bank", "units", "complete"]
# Column name and PostgreSQL type, in table order, as the archive's statement produced them.
SCHEMA = [
    ("utility", "text"),
    ("key", "text"),
    ("n_bank", "bigint"),
    ("units", "integer"),
    ("complete", "boolean"),
]
ROSTER_SUFFIX = re.compile("変電所|開閉所|配電塔")  # cjk-ok: data
FISCAL_YEAR = 2024
TEPCO_ROW = (99, 1, True)  # n_bank, units, complete for every TEPCO truth key
# The live table's rows, in one fixed order (the table is TABLE).
LIVE_SQL = """
        SELECT coalesce(json_agg(json_build_array(utility, key, n_bank, units, complete)
                                 ORDER BY utility, key, n_bank, units, complete), '[]')
        FROM validation.truth_completeness"""


# ── the rule ─────────────────────────────────────────────────────────────────


def roster_key(name):
    """The roster name as the archive matched it: the three facility suffixes removed."""
    return ROSTER_SUFFIX.sub("", name)


def is_complete(n_bank, units):
    """`n_bank >= units AND units > 0` in SQL's logic: None when units is NULL."""
    if units is None or pd.isna(units):
        return None
    return bool(n_bank >= units and units > 0)


def rebuild(banks, keymap, roster):
    """The table, in memory.

    banks   DataFrame [utility, equipment_name, equipment_id]: FY2024 rows of
            validation.flow_lt_truth (duplicates are harmless; ids are counted distinct)
    keymap  DataFrame [utility, src_name, key]: validation.station_key_map, kind='truth'
    roster  DataFrame [utility, name, units]: canonical.haihen_roster
    """
    b = banks[["utility", "equipment_name", "equipment_id"]]
    k = keymap[["utility", "src_name", "key"]]
    # SQL equality never matches NULL; pandas would match NaN to NaN, so drop them first.
    b = b[b.utility.notna() & b.equipment_name.notna()]
    k_join = k[k.utility.notna() & k.src_name.notna()]
    j = b.merge(
        k_join, left_on=["utility", "equipment_name"], right_on=["utility", "src_name"], how="inner"
    )
    j = j.sort_values(["utility", "key", "equipment_id"], na_position="last", kind="mergesort")
    nb = (
        j.groupby(["utility", "key"], dropna=False, sort=True)["equipment_id"]
        .nunique(dropna=True)
        .rename("n_bank")
        .reset_index()
    )

    r = roster[["utility", "name", "units"]].copy()
    r = r[r.utility.notna() & r.name.notna()]
    r["rkey"] = r.name.map(roster_key)
    r = r.sort_values(["utility", "rkey", "units"], na_position="last", kind="mergesort")
    nb_match = nb[nb.key.notna()]
    nb_null = nb[nb.key.isna()]  # a NULL key matches no roster row
    m = nb_match.merge(
        r[["utility", "rkey", "units"]],
        left_on=["utility", "key"],
        right_on=["utility", "rkey"],
        how="left",
    ).drop(columns="rkey")
    m = pd.concat([m, nb_null.assign(units=pd.NA)], ignore_index=True)
    m["complete"] = [is_complete(n, u) for n, u in zip(m.n_bank, m.units, strict=True)]

    tepco = k[k.utility == "TEPCO"][["utility", "key"]].copy()
    tepco["n_bank"], tepco["units"], tepco["complete"] = TEPCO_ROW

    out = pd.concat([m[COLUMNS], tepco[COLUMNS]], ignore_index=True)
    return normalise(out)


def normalise(df):
    """Fixed dtypes and a deterministic order, so two frames compare by value alone."""
    out = pd.DataFrame(
        {
            "utility": df["utility"].astype(object).where(df["utility"].notna(), None),
            "key": df["key"].astype(object).where(df["key"].notna(), None),
            "n_bank": pd.array(df["n_bank"], dtype="Int64"),
            "units": pd.array(df["units"], dtype="Int64"),
            "complete": pd.array(df["complete"], dtype="boolean"),
        }
    )
    return out.sort_values(COLUMNS, na_position="last", kind="mergesort").reset_index(drop=True)


# ── the comparison ───────────────────────────────────────────────────────────


def _rows_by_key(df):
    """{(utility, key): Counter of (n_bank, units, complete)}, with NULL as None."""
    out = collections.defaultdict(collections.Counter)
    for u, k, n, un, c in df[COLUMNS].itertuples(index=False, name=None):
        norm = tuple(None if pd.isna(v) else v for v in (n, un, c))
        norm = (
            None if norm[0] is None else int(norm[0]),
            None if norm[1] is None else int(norm[1]),
            None if norm[2] is None else bool(norm[2]),
        )
        out[(u, k)][norm] += 1
    return out


def compare(rebuilt, live, live_schema=None):
    """Differences between the rebuild and the live table. `identical` is the verdict.

    missing    keys (with their rows) in the live table and not in the rebuild
    extra      keys in the rebuild and not in the live table
    different  keys in both whose rows differ: live-only and rebuild-only rows listed
    """
    res = {
        "rebuilt_rows": len(rebuilt),
        "live_rows": len(live),
        "missing": [],
        "extra": [],
        "different": [],
        "problems": [],
    }
    if len(rebuilt) == 0:
        res["problems"].append("the rebuild is empty")
    if len(live) == 0:
        res["problems"].append("the live table is empty")
    if live_schema is not None and list(map(tuple, live_schema)) != SCHEMA:
        res["problems"].append(f"live columns {live_schema} differ from {SCHEMA}")
    a, b = _rows_by_key(rebuilt), _rows_by_key(live)
    for key in sorted(set(a) | set(b), key=lambda t: (str(t[0]), str(t[1]))):
        if key not in a:
            res["missing"].append((key, sorted(b[key].elements(), key=str)))
        elif key not in b:
            res["extra"].append((key, sorted(a[key].elements(), key=str)))
        elif a[key] != b[key]:
            res["different"].append(
                (
                    key,
                    sorted((b[key] - a[key]).elements(), key=str),
                    sorted((a[key] - b[key]).elements(), key=str),
                )
            )
    res["identical"] = not (res["missing"] or res["extra"] or res["different"] or res["problems"])
    return res


# ── reading the inputs (SELECT only, through dt.db) ─────────────────────────


def _json_rows(sql, params=None):
    """Rows of a json_agg query. JSON keeps NULL apart from '' and keeps each type."""
    from dt import db

    return json.loads(db.text(sql, params=params) or "[]")


def load_inputs():
    banks = _json_rows(
        """
        SELECT coalesce(json_agg(json_build_array(utility, equipment_name, equipment_id)
                                 ORDER BY utility, equipment_name, equipment_id), '[]')
        FROM (SELECT DISTINCT utility, equipment_name, equipment_id
              FROM validation.flow_lt_truth WHERE fiscal_year = %s) d""",
        [FISCAL_YEAR],
    )
    keymap = _json_rows("""
        SELECT coalesce(json_agg(json_build_array(utility, src_name, key)
                                 ORDER BY utility, src_name), '[]')
        FROM validation.station_key_map WHERE kind = 'truth'""")
    roster = _json_rows("""
        SELECT coalesce(json_agg(json_build_array(utility, name, units)
                                 ORDER BY utility, official_code), '[]')
        FROM canonical.haihen_roster""")
    return (
        pd.DataFrame(banks, columns=["utility", "equipment_name", "equipment_id"]),
        pd.DataFrame(keymap, columns=["utility", "src_name", "key"]),
        pd.DataFrame(roster, columns=["utility", "name", "units"]),
    )


def load_live():
    rows = _json_rows(LIVE_SQL)
    schema = _json_rows("""
        SELECT coalesce(json_agg(json_build_array(column_name, data_type)
                                 ORDER BY ordinal_position), '[]')
        FROM information_schema.columns
        WHERE table_schema = 'validation' AND table_name = 'truth_completeness'""")
    return normalise(pd.DataFrame(rows, columns=COLUMNS)), [tuple(s) for s in schema]


# ── reporting ────────────────────────────────────────────────────────────────


def summary(df):
    """Rows, distinct keys and the complete flag, per area."""
    g = df.groupby("utility", sort=True)
    return pd.DataFrame(
        {
            "rows": g.size(),
            "keys": g["key"].nunique(),
            "complete_true": g["complete"].apply(lambda s: int((s == True).sum())),  # noqa: E712
            "complete_false": g["complete"].apply(lambda s: int((s == False).sum())),  # noqa: E712
            "complete_null": g["complete"].apply(lambda s: int(s.isna().sum())),
        }
    )


def report(res, limit=20):
    lines = [
        f"rebuilt rows {res['rebuilt_rows']}, live rows {res['live_rows']}",
        f"keys missing from the rebuild {len(res['missing'])}, "
        f"extra in the rebuild {len(res['extra'])}, differing {len(res['different'])}",
    ]
    lines += [f"PROBLEM: {p}" for p in res["problems"]]
    for key, rows in res["missing"][:limit]:
        lines.append(f"  missing  {key}: live {rows}")
    for key, rows in res["extra"][:limit]:
        lines.append(f"  extra    {key}: rebuilt {rows}")
    for key, live_only, reb_only in res["different"][:limit]:
        lines.append(f"  differs  {key}: live-only {live_only}  rebuilt-only {reb_only}")
    lines.append("IDENTICAL" if res["identical"] else "NOT IDENTICAL")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--check",
        action="store_true",
        help="compare the rebuild with the live table; exit 1 on any difference",
    )
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    rebuilt = rebuild(*load_inputs())
    print(f"rebuild of {TABLE} (keyed on truth-side norm2 keys, not a ladder rung)")
    print(summary(rebuilt).to_string() if len(rebuilt) else "(empty)")
    if not args.check:
        return 0
    live, schema = load_live()
    res = compare(rebuilt, live, schema)
    print(report(res))
    return 0 if res["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
