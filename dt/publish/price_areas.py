"""JEPX's price areas and the utility area each serves, for pgdt_pub's pub.area_price (#2082).

JEPX names its nine price areas in lower case (dt/ingest/jepx_spot.py, AREA_NAMES_JA); the register names the ten utility areas in upper case
(dt/publish/area_lines.py, AREAS). An area's utility is its name in upper case, with one exception: JEPX's tokyo is TEPCO's area. JEPX has no
Okinawa area, so OKINAWA is no area's utility, and the system price is no area's price, so `system` is not an area here.

The standard library alone, at import and after: dbt's stage dbt/models/pub_build/stg_pub__area_price.py loads this file by path.
tests/unit/test_pub_area_price.py holds PRICE_AREAS equal to jepx_spot.AREAS without system and the utilities equal to area_lines.AREAS without
OKINAWA, so the lists cannot drift apart.
"""

PRICE_AREAS = (
    "hokkaido",
    "tohoku",
    "tokyo",
    "chubu",
    "hokuriku",
    "kansai",
    "chugoku",
    "shikoku",
    "kyushu",
)
EXCEPTIONS = {"tokyo": "TEPCO"}  # the one area whose utility is not its name in upper case


def utility(area):
    """The utility area a JEPX price area serves. ValueError for anything that is not one of the nine areas, `system` among them."""
    if area not in PRICE_AREAS:
        raise ValueError(f"{area!r} is not a JEPX price area (the system price is no area's)")
    return EXCEPTIONS.get(area, area.upper())


def utilities():
    """{price area: utility}, in JEPX's order, north to south."""
    return {a: utility(a) for a in PRICE_AREAS}
