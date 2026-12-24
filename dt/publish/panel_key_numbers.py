"""The accuracy panel as key numbers: docs/key_numbers.json `validation_panel`, from the Validator's artifacts/validation/accuracy_panel/accuracy_panel.json.

Nothing is computed here. The panel's figures are copied into the shape pub.key_number can hold: only numbers and booleans, no text and no null, and no list (the flattening of
db/pub/restore_check.py skips lists). So:

  * a figure the panel does not have (a median below the threshold, an area with no whole-station comparison) is left out, never written as null; its count `n` is always there, so a
    reader tells "no comparison" (n = 0) from "too few for a median" (0 < n < the threshold);
  * the station figures of an area below the threshold are NOT in the published part: a member sees each station's tier, so one station's score in an area with a single comparison is
    identifiable even without its key (the Reviewer's ruling on Zetrach-Solution/power-grid-dt-history#1172). They go under `station_values.<block>.<AREA>.<position>.{r, cv_rmse}`, numbered from 1, and that prefix is held
    back in dt/core/disclosure_rules.py;
  * `calibration_area` and `station_level_truth` are booleans for every area, so a page that quotes a median can see that the calibration area's comparison with measurements is not
    independent of the calibration (the TEPCO median is never the headline) and that an area has no station-level truth at all.

cv_rmse is in percent of the mean. That sentence and the panel's basis words are text, held back in dt/core/disclosure_rules.py (`validation_panel.units`, `.basis`) and
carried here so the file says what its figures are.
"""

import json
import pathlib

PANEL = pathlib.Path("artifacts") / "validation" / "accuracy_panel" / "accuracy_panel.json"
UNITS = "cv_rmse is the root-mean-square error in percent of the mean"
# Below this many comparisons a member's page marks the count as small. A presentation convention, not a derived quantity, so it is declared here beside the panel's own
# `min_for_median` and published as `validation_panel.small_count_below`: the page reads it from the key and draws nothing without it. The value is the Validator's ruling on
# Zetrach-Solution/power-grid-dt-history#1249 (the small-count threshold of the accuracy panel, 2026-11-10); it must stay above `min_for_median`, or the mark would never show where a median is still drawn.
SMALL_COUNT_BELOW = 20


def _block(b):
    if b is None:
        return None
    out = {"n": b["n"]}
    for src, dst in (("r_median", "r_median"), ("cv_rmse_median", "cv_rmse_median")):
        if b.get(src) is not None:
            out[dst] = b[src]
    return out


def _station_values(b):
    return (
        {str(i): {"r": v["r"], "cv_rmse": v["cv_rmse"]} for i, v in enumerate(b["values"], 1)}
        if b and b.get("values")
        else None
    )


def key_numbers(panel):
    """The `validation_panel` section from the panel's parsed JSON."""
    areas = panel["areas"]
    out = {
        "whole_station": {},
        "partial": {},
        "monthly_ratio": {},
        "calibration_area": {},
        "station_level_truth": {},
    }
    held = {"whole_station": {}, "partial": {}}
    for area in sorted(areas):
        a = areas[area]
        out["calibration_area"][area] = bool(a["calibration_area"])
        out["station_level_truth"][area] = bool(a["station_level_truth"])
        for name in ("whole_station", "partial"):
            block = _block(a[name])
            if block is not None:
                out[name][area] = block
            sv = _station_values(a[name])
            if sv:
                held[name][area] = sv
        m = a["monthly_ratio"]
        if m is not None:
            out["monthly_ratio"][area] = {k: m[k] for k in ("median", "min", "max", "n_months")}
    out["station_values"] = held  # held back, never published
    out["units"] = UNITS
    out["min_for_median"] = panel["basis"][
        "min_for_median"
    ]  # an area with fewer comparisons than this has no median
    if SMALL_COUNT_BELOW <= out["min_for_median"]:
        raise SystemExit(
            f"stop: small_count_below ({SMALL_COUNT_BELOW}) must be above min_for_median ({out['min_for_median']})"
        )
    out["small_count_below"] = (
        SMALL_COUNT_BELOW  # an n below this is marked as a small count on the page (the Validator's ruling on Zetrach-Solution/power-grid-dt-history#1249)
    )
    out["basis"] = {
        k: panel["basis"][k] for k in ("monthly_ratio", "partial", "whole_station")
    }  # text, held back
    return out


def load(root):
    path = pathlib.Path(root) / PANEL
    if not path.is_file():
        raise SystemExit(
            f"stop: {PANEL} is missing: the accuracy panel is the Validator's artifact (dt/validate/accuracy_panel.py)"
        )
    return key_numbers(json.loads(path.read_text(encoding="utf-8")))


# ── the private data root ──
# The panel and the H0 scorer's micro_accuracy.csv (validation_entries counts its rows) live in the private data root, outside Git (the public
# repository plan, pull request 2; PRIVATE in governance/data_files.py). gen_key_numbers --check on a checkout without them compares every
# other figure and names, on its last line, the ones it did not compare, so that the PASS of the generator's `--check` (shown as that line) never hides
# the skip; generating key_numbers.json without them still stops.
MICRO_ACCURACY = pathlib.Path("artifacts") / "validation" / "h0" / "micro_accuracy.csv"
# The fiscal year both files describe, as their producers write it: dt/validate/h0_rescore.py scores the runs its RUN_PREFIX names, and dt/validate/accuracy_panel.py
# writes the year into the panel. Neither file's rows carry a year, so the figures of any other year leave both keys out (tests/unit/test_panel_key_numbers.py holds
# this equal to both producers).
FISCAL_YEAR = 2024


def private_figures(root, check):
    """(validation_entries, validation_panel, {key: path not compared}) from the two files of the private data root. With `check`, a missing
    file gives None and an entry in the third; without it, a missing file stops the run, naming its generator."""
    root = pathlib.Path(root)
    not_compared = {}
    mic = root / MICRO_ACCURACY
    if mic.is_file():
        with mic.open(encoding="utf-8") as f:
            n_validation = sum(1 for _ in f) - 1
    elif check:
        n_validation, not_compared["validation_entries"] = None, MICRO_ACCURACY.as_posix()
    else:
        raise SystemExit(
            f"[gen_key_numbers] {MICRO_ACCURACY.as_posix()} is missing; regenerate it with dt/validate/h0_rescore.py"
        )
    if check and not (root / PANEL).is_file():
        panel, not_compared["validation_panel"] = None, PANEL.as_posix()
    else:
        panel = load(root)
    return n_validation, panel, not_compared


def compare(cur, data, keys, not_compared):
    """(drift lines, note lines): each of `keys` whose value in key_numbers.json (`cur`) differs from the one computed now (`data`), and a note
    for each key in `not_compared`, which is not compared."""
    drift, notes = [], []
    for k in keys:
        if k in not_compared:
            notes.append(
                f"NOTE: {k} was not compared ({not_compared[k]} is in the private data root, which this checkout does not have)"
            )
        elif cur.get(k) != data[k]:
            drift.append(f"  {k}: JSON={cur.get(k)} != DB={data[k]}")
    return drift, notes


def not_compared_suffix(not_compared):
    """What the PASS line adds when keys were not compared: their names and why; nothing when every key was compared."""
    if not not_compared:
        return ""
    return f" (not compared here: {', '.join(sorted(not_compared))}; no private data root)"
