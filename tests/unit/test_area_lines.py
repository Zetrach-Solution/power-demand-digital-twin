"""The area-level validation lines: figures come only from key_numbers.json, and the build stops on a missing key, a zero or a stale area set."""
import copy
import pathlib

import pytest

from dt.publish import area_lines as al
from dt.publish import station_card as sc
from tests.unit.product_text_fixture import copy_text

_LABELS = sc.load_card_copy((pathlib.Path(__file__).resolve().parents[2] / sc.CARD_COPY_FILE).read_text(encoding="utf-8"))
KN = {"stations": {"headline": 5968},
      "tiers": {"register": {"by_area": {a: {"T1": 3, "T2": 2, "T3": 1234, "none": 1} for a in al.AREAS}}},
      "capture_fy2024": {"by_region": {a: 100.0 + i for i, a in enumerate(al.AREAS)}, "outside_10pct": {}},
      "capture": {"tolerance_lower_pct": 90.0, "tolerance_upper_pct": 110.0}}


def _copy(en=None, ja=None):
    en = en or {a: f"{a}: {{kn:tiers.register.by_area.{a}.T3}} of {{kn:stations.headline}}, {{kn:capture_fy2024.by_region.{a}}} percent." for a in al.AREAS}
    ja = ja or {a: f"{a}:{{kn:tiers.register.by_area.{a}.T3}}" for a in al.AREAS}

    return copy_text(en, ja, heading="## EN")


def test_the_ten_areas_run_north_to_south_with_the_names_the_register_page_uses():
    rows = al.area_rows()
    assert [r["north_south"] for r in rows] == list(range(1, 11)) and rows[0]["utility"] == "HOKKAIDO" and rows[-1]["utility"] == "OKINAWA"
    assert rows[2] == {"utility": "TEPCO", "name_en": "Tokyo area", "name_ja": "".join(map(chr, (0x6771, 0x4EAC, 0x30A8, 0x30EA, 0x30A2))), "north_south": 3}


def test_every_placeholder_is_filled_from_the_key_numbers_with_counts_grouped_and_whole_percentages_plain():
    out = al.build(_copy(), KN)
    assert list(out) == list(al.AREAS)
    assert out["HOKKAIDO"]["en"] == "HOKKAIDO: 1,234 of 5,968, 100 percent."
    assert out["OKINAWA"]["ja"] == "OKINAWA:1,234"
    assert out["TOHOKU"]["en"].endswith("101 percent.")


def test_a_fraction_keeps_its_digits_and_a_whole_float_loses_the_point_zero():
    assert al.fill("{kn:a}", {"a": 90.0}) == "90" and al.fill("{kn:a}", {"a": 97.5}) == "97.5" and al.fill("{kn:a}", {"a": 12345}) == "12,345"


def test_a_missing_key_stops_and_names_it():
    kn = copy.deepcopy(KN)
    del kn["tiers"]["register"]["by_area"]["KANSAI"]["T3"]
    with pytest.raises(al.AreaLinesStop, match=r"by_area\.KANSAI\.T3"):
        al.build(_copy(), kn)
    with pytest.raises(al.AreaLinesStop, match="no 'stations.nope'"):
        al.fill("{kn:stations.nope}", KN)


def test_a_zero_count_stops_because_the_copy_would_quote_a_tier_that_is_empty():
    kn = copy.deepcopy(KN)
    kn["tiers"]["register"]["by_area"]["TEPCO"]["T3"] = 0
    with pytest.raises(al.AreaLinesStop, match="TEPCO.T3' is zero"):
        al.build(_copy(), kn)


@pytest.mark.parametrize("bad", ["x", None, True, [1], {"a": 1}])
def test_a_value_that_is_not_a_number_stops(bad):
    with pytest.raises(al.AreaLinesStop, match="not a number"):
        al.fill("{kn:a}", {"a": bad})


def test_an_empty_or_leftover_placeholder_stops():
    with pytest.raises(al.AreaLinesStop, match="empty placeholder"):
        al.fill("{kn:}", KN)
    with pytest.raises(al.AreaLinesStop, match="unfilled or malformed"):
        al.fill("{kn:stations.headline", KN)


def test_the_ten_areas_must_be_there_in_both_languages_and_no_other():
    en = {a: "x" for a in al.AREAS}
    del en["SHIKOKU"]
    with pytest.raises(al.AreaLinesStop, match="missing .*SHIKOKU"):
        al.build(_copy(en=en), KN)
    en = {a: "x" for a in al.AREAS}
    en["ATLANTIS"] = "x"
    with pytest.raises(al.AreaLinesStop, match="ATLANTIS"):
        al.build(_copy(en=en), KN)
    with pytest.raises(al.AreaLinesStop, match="is empty"):
        al.build(_copy(ja={**{a: "x" for a in al.AREAS}, "KYUSHU": " "}), KN)


def test_a_copy_file_without_both_blocks_stops():
    with pytest.raises(al.AreaLinesStop, match="no area_lines_ja rows"):
        al.load_blocks(copy_text({"HOKKAIDO": "x"}, {}))


def test_the_built_lines_pass_through_the_served_payload_in_both_languages():
    notes = {"stations": {}, "areas": {}}
    p = sc.served_payload(notes, al.build(_copy(), KN), labels=_LABELS)
    assert p["areas"]["TEPCO"]["line"]["en"].startswith("TEPCO: 1,234") and p["areas"]["TEPCO"]["line"]["ja"].startswith("TEPCO:")


def test_the_tolerance_clause_must_sit_on_exactly_the_areas_key_numbers_lists_outside_the_band():
    clause = " outside the band {kn:capture.tolerance_lower_pct} {kn:capture.tolerance_upper_pct}"
    kn = copy.deepcopy(KN)
    kn["capture_fy2024"]["outside_10pct"] = {"OKINAWA": 126}
    en = {a: f"{a} {{kn:stations.headline}}" for a in al.AREAS}
    with pytest.raises(al.AreaLinesStop, match=r"clause is on \[\] but key_numbers lists \['OKINAWA'\]"):
        al.build(_copy(en=en), kn)                                          # the list names Okinawa, the copy has no clause
    ja = {a: f"{a} {{kn:stations.headline}}" for a in al.AREAS}
    en["OKINAWA"] += clause
    ja["OKINAWA"] += clause
    out = al.build(_copy(en=en, ja=ja), kn)
    assert out["OKINAWA"]["en"].endswith("outside the band 90 110")
    with pytest.raises(al.AreaLinesStop, match="clause is on"):
        al.build(_copy(en=en, ja=ja), KN)                                   # the clause is there but no area is outside the band
