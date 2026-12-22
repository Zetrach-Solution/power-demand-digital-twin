"""The rule the publication build of station search follows for the roster's text primary voltage (Validator, Zetrach-Solution/power-grid-dt-history#821)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))


def test_the_roster_primary_voltage_is_a_single_whole_number_of_kv_or_nothing():
    from dt.publish import station_search as ss
    assert [ss.parse_primary_kv(t) for t in ("66kV", " 154 kV ", "22KV", "6kv", "110kV")] == [66, 154, 22, 6, 110]
    for compound in ("110kV/66kV", "66kV/22kV", "154kV/6kV", "66kV\uff0f22kV", "66kV, 22kV"):
        assert ss.parse_primary_kv(compound) is None                                     # never the first token
    for non_value in ("", None, "0kV", "6.6kV", "66", "kV", "\u4e0d\u660e", "\u8981\u76ee\u8996"):
        assert ss.parse_primary_kv(non_value) is None
