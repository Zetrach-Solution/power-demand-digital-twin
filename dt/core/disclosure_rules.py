"""Whether a given slice of the product may be handed to a given audience.

Pure decision logic, no IO — so it can be unit tested, and so the same rule runs at
export, at the API, and in a contract check. Keeping the rule in one testable place
matters more here than in most code: a disclosure cannot be withdrawn once it has left.

The rules are the member-login rule for station hours and the simulated-values rule below. The project lead decided on 2026-11-13 that the public-data estimates are open data behind
member login, so there is no capacity floor and no coarser grain on offer: a station's hourly series is served to every audience the API serves at all.
"""

from dataclasses import dataclass

AUDIENCES = ("internal", "authenticated", "partner", "public")
EXTERNAL = ("authenticated", "partner", "public")
EVIDENCE_CLASSES = ("measured", "estimated", "simulated")

# What a delivery holds, named for the audit record: a station's hourly series, a per-station summary (no hourly value), or an area's hourly values.
GRAINS = ("station_hourly", "station_summary", "area_hourly")


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    mitigation: str = ""

    def __bool__(self):
        return self.allowed


def station_grain(has_series, placed):
    """The grain a member's frame and the unit marker give a unit: "hourly" (it has a series and a place) or None (a gap: no series, or no geometry at all). The one function the
    frames build, the bundle's unit marker and their contract test decide with; it states a grain and nothing else (no reason, no tier)."""
    if not has_series or not placed:
        return None
    return "hourly"


def decide(audience, grain, *, evidence_class="estimated", labelled=True):
    """Decide, and say why. The reason is part of the answer, not decoration —
    a refusal nobody can explain gets overridden by the next person in a hurry.

    Arguments are keyword-only past the first two on purpose: a positional boolean
    in a disclosure call is exactly the kind of thing that gets passed wrongly.
    """
    if audience not in AUDIENCES:
        return Decision(False, f"unknown audience {audience!r}")
    if evidence_class not in EVIDENCE_CLASSES:
        return Decision(False, f"unknown evidence class {evidence_class!r}")
    if grain not in GRAINS:
        # Fail closed. An unrecognised grain is more likely a new, finer slice than
        # a coarser one, and guessing in the permissive direction is how disclosure
        # rules quietly stop applying.
        return Decision(False, f"unknown grain {grain!r}; add it to the policy first")

    if audience == "internal":
        return Decision(True, "internal use")

    # 0. A station's hourly series is for a signed-in member: the public audience is never served station hours (the project lead, 2026-11-13: open data, behind member login).
    if grain == "station_hourly" and audience == "public":
        return Decision(
            False,
            "a station's hourly series is for signed-in members; the public audience is not served station hours",
        )

    # 1. Simulated values have no measured truth behind them. They may be delivered,
    #    but not unlabelled — a reader cannot otherwise tell a projection from a
    #    reconstruction of something that happened.
    if evidence_class == "simulated" and not labelled:
        return Decision(
            False,
            "simulated values must carry evidence_class",
            "attach evidence_class=simulated and the assumption set",
        )

    return Decision(True, f"{grain} is open data for {audience}")


# docs/key_numbers.json as the member role may read it (pub.key_number). A key belongs to a list when it equals an entry or starts with the entry and a dot. Every key of the file
# must be in one of the two lists: a figure added to the file is not published until someone puts it in KEY_NUMBERS_PUBLISHED (Validator, Zetrach-Solution/power-grid-dt-history#838).
KEY_NUMBERS_PUBLISHED = (
    "stations.headline",
    "stations.daicho_covered",
    "stations.decision_layer",
    "regions",
    "hours_fy2024",
    "data_points",
    "capacity_gw",
    "validation_entries",
    "measured_share_pct",
    "model_share_pct",
    "capture_fy2024.by_region",
    "capture_fy2024.within_10pct",
    "capture_fy2024.in_band_102_108",
    "capture_fy2024.outside_10pct",
    "capture",
    "validation_panel.whole_station",
    "validation_panel.partial",
    "validation_panel.monthly_ratio",
    "validation_panel.calibration_area",  # the accuracy panel's figures per area (cv_rmse in percent of the mean)
    "validation_panel.station_level_truth",
    "validation_panel.min_for_median",
    "validation_panel.small_count_below",
    "tiers.register.total",
    "tiers.register.by_area",  # the tier counts of the register: a member sees a tier (decision 0038 point 2), and the copy quotes these
    "headroom.share_of_hours",
    "headroom.n_no_value",
)  # the share of hours the headroom is reached in, the count with no value: the ESI script quotes them
KEY_NUMBERS_HELD_BACK = (
    "stations.estimated",  # the engine-id count, never published
    "stations.registry_daicho",  # the register count, never shown
    "tiers.register.basis",  # the words of the basis (text, and the copy says them itself)
    "valid_tiers",  # the tier counts of the validated stations only; no copy uses them
    "validation_panel.units",
    "validation_panel.basis",  # the words of the unit and of the three bases (text; the copy says them itself)
    "validation_panel.station_values",  # one station's score in an area with few comparisons: identifiable by its tier, so not member content (Zetrach-Solution/power-grid-dt-history#1172)
    "capture_fy2024.note",  # a maintainer note naming internal contracts and the rejected-ideas file
    "src_layers",  # the engine layer (z1, z1s, z2): decision 0038 names the basis marker, not the layer; a member never receives `layer`
    "freshness",
)  # loaded-through and published-through years, the two dates and a status per utility (dt/publish/freshness_rows.py): held until the Validator rules on the keys and the band edges


# The product text as the member role may read it (pub.product_copy, served by /v1/copy to both audiences). Proposed by Platform on 2026-10-23; ruled by the Validator on
# 2026-10-28 under decision 0038 (PGDT_state/validator/copy_lists_ruling_2026-10-28.md): a copy
# file (its stem) is published, or held back whole; a row of a published file can be held back by name (`stem.Row name`). A stem in neither list stops the load, a held-back row
# that no file has stops it too (a renamed row must not publish itself), and a row of a published stem whose name matches COPY_RISK_WORDS publishes only when it is confirmed
# in COPY_CONFIRMED_KEYS. The wording is the product manager's; this list only decides where it may go.
COPY_PUBLISHED_STEMS = (
    "account",
    "area-lines",
    "claims",
    "grid-page",
    "grid-web",
    "headroom",
    "register",
    "shell",
    "station-card",
    "workbench",
    "workbench-controls",
)
COPY_HELD_BACK_STEMS = (
    "data-platform",
    "development-preview",
    "freshness",
    "hourly-lead-view",  # the data console, the preview banner, the freshness page and the internal lead view
    "register-sources",
)  # until the product manager fixes its two rows (the open flow question, the governance wording)
COPY_HELD_BACK_KEYS = (
    "headroom.Headroom, load not shown",  # false once members see the load side (decision 0038)
    "headroom.Headroom, caveat",
    "headroom.Download, file note",  # carry {run}: the route is member-only and cannot fill a run id (the member rows, published, carry {built})
    "headroom.Headroom, member heading",  # lacks the load side; waits for the product manager's pass
    "grid-web.Ranking, left out, internal",
    "shell.internal preview",
    "station-card.Validation tier, caveat",
    "register.Validation tier, caveat",  # "shown on this internal preview only": false for a member
    "shell.About, what this is, text",  # says the site is an internal preview for the team, not for publication: false for a member
    "workbench.Run label",
    "workbench-controls.Basis, run",
)  # the run label is a run id for a member (decision 0033)
COPY_RISK_WORDS = ("load", "basis", "internal", "tier", "layer", "reason")
COPY_CONFIRMED_KEYS = (
    "headroom.Headroom, side, load",
    "headroom.Strip, cell, added load",
    "headroom.Strip, cell, added load, this substation",  # the KPI strip cells carry the side row's words without the bracket (decision 0038 point 2)
    "headroom.Basis marker, published flow",
    "headroom.Basis marker, model estimate",  # opened to a signed-in member by decision 0038 point 2
    "station-card.Validation tier, label",
    "station-card.Validation tier, compared with measurements",
    "station-card.Validation tier, checked against the area total",
    "station-card.Validation tier, not yet validated",
    "station-card.Validation tier, none",
    "headroom.memberReason.noOwnSeries",
    "headroom.memberReason.negativeDemand",  # the two reasons a member may be told
    "headroom.No value, load, level from capacity",  # shown on every build (decision 0038); its wording now says "equipment capacity" (Zetrach-Solution/power-grid-dt-history#799 item 11)
    "shell.Panel, details could not load",
    "shell.Shell, load failed",  # "load" here means loading a page, not load headroom
    "workbench.Layer, no time axis",
    "workbench-controls.Layer, service areas",  # a map layer, not the engine layer
    "workbench-controls.App, copy failed to load",  # loading a page
    "workbench.Screen, side, load, in condition",  # the words of headroom's "Headroom, side, load" in lower case, mid-line in the screen's condition (decision 0038 point 2)
    "workbench-controls.Basis, heading",
    "workbench-controls.Basis, as of",
    "register.Column: validation tier",
    "register.Filter, validation tier",
    "register.Validation tier values",
)  # labels and the four tier names; no value


# The load's own record of which copy commit it loaded: two reserved rows of pub.product_copy, one per language, built by dbt's stg_pub__product_text (meta_rows) and never read from a copy file.
# `order` is the number of commits that touched docs/product/copy (dt/publish/product_text.copy_order), `commit` the last of them. /v1/copy sends the order in a header and never in its body.
COPY_META_STEM = "_copy"
COPY_META_ROWS = ("order", "commit")


def copy_base_key(key):
    """The row name without its singular suffix: `Ranking, left out, internal_one` is the singular of `Ranking, left out, internal` and is held or confirmed with it."""
    return key[:-4] if key.endswith("_one") else key


def copy_class(stem, key):
    """'published' or 'held' for one copy row; None for a stem that neither list names (the loader stops on it). 'meta' only for the exact pairs of COPY_META_STEM and COPY_META_ROWS."""
    if stem == COPY_META_STEM:
        return "meta" if key in COPY_META_ROWS else None
    if stem in COPY_HELD_BACK_STEMS or f"{stem}.{copy_base_key(key)}" in COPY_HELD_BACK_KEYS:
        return "held"
    if stem in COPY_PUBLISHED_STEMS:
        return "published"
    return None


def copy_unconfirmed_risk(stem, key):
    """True for a row of a published stem whose name holds a risk word and that nobody has confirmed as member-safe (or held back)."""
    full = f"{stem}.{copy_base_key(key)}"
    if copy_class(stem, key) != "published" or full in COPY_CONFIRMED_KEYS:
        return False
    words = [w for w in __import__("re").split(r"[^a-z]+", key.lower()) if w]
    return any(w in COPY_RISK_WORDS for w in words)


def key_number_listed(key, entries):
    """True when `key` is an entry or lies under one."""
    return any(key == e or key.startswith(e + ".") for e in entries)


def key_number_held_back(key):
    """True when `key` lies under an entry of KEY_NUMBERS_HELD_BACK: content the member role does not receive yet. `key` is a key of docs/key_numbers.json or a check id named
    under the same family (the check-result row `freshness.loaded_vs_published` states what `freshness.*` holds), so a check-result row's audience follows the same hold
    (dt/publish/check_result.py): it is internal while its family is held back here, and may be member once the hold is lifted."""
    return key_number_listed(key, KEY_NUMBERS_HELD_BACK)
