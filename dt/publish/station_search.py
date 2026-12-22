"""The build's check for the station search's one derived field: the primary voltage.

`pub.station.primary_kv` is filled from the canonical roster (`canonical.haihen_roster.pri_kv`), never from `substation_master.voltage_kv`: for 2,060 stations
the register column holds 6 or 7 where the roster's primary is 22 kV or more (the Validator's comparison on Zetrach-Solution/power-grid-dt-history#821). dbt's target pub sets it
(dbt/models/pub_build/: the stage stg_pub__station_primary_kv loads this file by path, and the error-severity tests of dbt/tests/pub_build/ carry
`primary_kv_problems`'s checks); any problem stops the build before the column is written.
"""


def primary_kv_problems(loaded, roster, register_keys):
    """`loaded` maps a register key to the primary kV about to be written (an int or None); `roster` maps the same keys to the roster's pri_kv; `register_keys`
    is every key the build publishes. Returns a list of plain sentences, empty when the load is sound."""
    problems = []
    missing = sorted(set(register_keys) - set(loaded))
    if missing:
        problems.append(
            f"{len(missing)} published stations have no primary_kv entry, first {missing[0]!r}"
        )
    extra = sorted(set(loaded) - set(register_keys))
    if extra:
        problems.append(
            f"{len(extra)} primary_kv entries are for keys that are not published, first {extra[0]!r}"
        )
    differs = sorted(k for k in set(loaded) & set(roster) if loaded[k] != roster[k])
    if differs:
        problems.append(
            f"{len(differs)} stations carry a primary_kv that is not the roster's pri_kv, first {differs[0]!r} ({loaded[differs[0]]!r} against {roster[differs[0]]!r})"
        )
    bad = sorted(
        k
        for k, v in loaded.items()
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v <= 0)
    )
    if bad:
        problems.append(
            f"{len(bad)} stations carry a primary_kv that is not a positive integer, first {bad[0]!r}"
        )
    return problems


def parse_primary_kv(text):
    """The roster's `pri_kv` is text, not a number: "66kV", but also compounds ("110kV/66kV", "66kV/22kV", "154kV/6kV") and non-values (the roster's own
    words for unknown or to-be-checked). Rule (the Validator's, on Zetrach-Solution/power-grid-dt-history#821): a single whole number of kV, written NNkV, is that integer; a compound, a decimal or
    anything else is None. Never the first token of a compound: a station fed from two levels has no one primary voltage to name. How many stations
    come out None is a count of the run's pub.station."""
    import re

    found = re.fullmatch(r"\s*([0-9]+)\s*[kK][vV]\s*", str(text or "").replace("\u3000", " "))
    value = int(found.group(1)) if found else None
    return value if value else None
