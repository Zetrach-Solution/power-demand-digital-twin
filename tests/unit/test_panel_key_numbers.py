"""validation_panel: the accuracy panel's figures as key numbers. The shape the member table can hold (numbers and booleans, no null, no list), the three cases of an area, and the lists."""
import json
import pathlib

import pytest
from test_pub_key_number import stage_rows

from db.pub import restore_check
from dt.core import disclosure_rules as rules
from dt.publish import panel_key_numbers as pk

ROOT = pathlib.Path(__file__).resolve().parents[2]


def block(n, r=None, cv=None, values=()):
    return {"n": n, "r_median": r, "cv_rmse_median": cv, "values": list(values)}


PANEL = {"basis": {"min_for_median": 5, "monthly_ratio": "m", "partial": "p", "whole_station": "w"}, "fiscal_year": 2024, "areas": {
    "AAA": {"calibration_area": True, "station_level_truth": True, "whole_station": block(9, 0.8, 40.0), "partial": None, "monthly_ratio": {"median": 1.0, "min": 0.9, "max": 1.1, "n_months": 12}},
    "BBB": {"calibration_area": False, "station_level_truth": True, "whole_station": block(0), "partial": block(7, 0.3, 120.0), "monthly_ratio": {"median": 1.0, "min": 0.9, "max": 1.1, "n_months": 12}},
    "CCC": {"calibration_area": False, "station_level_truth": True, "whole_station": block(2, values=[{"register_key": "CCC/x", "r": 0.5, "cv_rmse": 30.0}, {"register_key": "CCC/y", "r": 0.6, "cv_rmse": 31.0}]),
            "partial": block(5, 0.4, 100.0), "monthly_ratio": {"median": 1.0, "min": 0.9, "max": 1.1, "n_months": 12}},
    "DDD": {"calibration_area": False, "station_level_truth": False, "whole_station": None, "partial": None, "monthly_ratio": {"median": 0.95, "min": 0.85, "max": 1.05, "n_months": 12}},
}}


def test_the_small_count_threshold_is_published_and_sits_above_the_threshold_for_a_median():
    out = pk.key_numbers(PANEL)
    assert out["small_count_below"] == pk.SMALL_COUNT_BELOW == 20
    assert out["small_count_below"] > out["min_for_median"]
    assert rules.key_number_listed("validation_panel.small_count_below", rules.KEY_NUMBERS_PUBLISHED)
    assert not rules.key_number_listed("validation_panel.small_count_below", rules.KEY_NUMBERS_HELD_BACK)
    low = {**PANEL, "basis": {**PANEL["basis"], "min_for_median": pk.SMALL_COUNT_BELOW}}
    with pytest.raises(SystemExit, match="above min_for_median"):
        pk.key_numbers(low)


def test_an_area_with_no_whole_station_comparison_has_a_count_of_zero_and_no_median():
    out = pk.key_numbers(PANEL)
    assert out["whole_station"]["BBB"] == {"n": 0}


def test_an_area_below_the_threshold_publishes_its_count_only_and_its_station_values_are_held_back_without_a_key():
    out = pk.key_numbers(PANEL)
    assert out["whole_station"]["CCC"] == {"n": 2}                                   # the published part: no station figure, no median
    assert out["station_values"]["whole_station"]["CCC"] == {"1": {"r": 0.5, "cv_rmse": 30.0}, "2": {"r": 0.6, "cv_rmse": 31.0}}
    assert "CCC/x" not in json.dumps(out)
    leaves = restore_check.flatten({"validation_panel": out})
    published = [k for k in leaves if rules.key_number_listed(k, rules.KEY_NUMBERS_PUBLISHED)]
    held = [k for k in leaves if k.startswith("validation_panel.station_values.")]
    assert held and all(rules.key_number_listed(k, rules.KEY_NUMBERS_HELD_BACK) and k not in published for k in held)


def test_an_area_with_no_station_level_truth_has_no_block_and_keeps_its_monthly_ratio():
    out = pk.key_numbers(PANEL)
    assert "DDD" not in out["whole_station"] and "DDD" not in out["partial"]
    assert out["station_level_truth"]["DDD"] is False and out["monthly_ratio"]["DDD"]["n_months"] == 12


def test_the_calibration_area_is_marked_and_nothing_is_pooled():
    out = pk.key_numbers(PANEL)
    assert out["calibration_area"] == {"AAA": True, "BBB": False, "CCC": False, "DDD": False}
    assert sorted(out["whole_station"]) == ["AAA", "BBB", "CCC"]                 # one entry per area, no national entry


def test_the_published_part_holds_only_numbers_and_booleans():
    out = pk.key_numbers(PANEL)
    leaves = restore_check.flatten({"validation_panel": out})
    for key, v in leaves.items():
        if rules.key_number_listed(key, rules.KEY_NUMBERS_PUBLISHED):
            assert isinstance(v, (int, float, bool)), (key, v)                       # not null, not text
    def has_list(x):
        return isinstance(x, list) or (isinstance(x, dict) and any(has_list(v) for v in x.values()))
    assert not has_list(out)


def test_every_leaf_of_the_section_is_published_or_held_back_and_the_text_is_held_back():
    leaves = restore_check.flatten({"validation_panel": pk.key_numbers(PANEL)})
    unlisted = [k for k in leaves if not rules.key_number_listed(k, rules.KEY_NUMBERS_PUBLISHED + rules.KEY_NUMBERS_HELD_BACK)]
    assert not unlisted
    text = [k for k, v in leaves.items() if isinstance(v, str)]
    assert text and all(rules.key_number_listed(k, rules.KEY_NUMBERS_HELD_BACK) for k in text)


def test_the_unit_says_percent_of_the_mean():
    assert "percent of the mean" in pk.key_numbers(PANEL)["units"]


def test_a_missing_panel_stops_loudly(tmp_path):
    with pytest.raises(SystemExit):
        pk.load(tmp_path)


def test_the_committed_file_carries_the_section_as_the_panel_gives_it():
    if not (ROOT / pk.PANEL).is_file():
        pytest.skip(f"{pk.PANEL.as_posix()} is in the private data root, which this checkout does not have")
    committed = json.loads((ROOT / "docs" / "key_numbers.json").read_text(encoding="utf-8"))["validation_panel"]
    assert committed == pk.load(ROOT)


def test_the_real_file_loads_as_key_numbers():
    keys = [key for key, _value, _unit, _sha in stage_rows(ROOT / "docs" / "key_numbers.json")]   # the dbt stage's compiled SQL, as pub.key_number is built
    assert any(k.startswith("validation_panel.whole_station.KANSAI.n") for k in keys)
    assert not any(k.startswith(("validation_panel.units", "validation_panel.basis")) for k in keys)


def test_no_published_key_of_the_real_file_carries_a_per_station_score_for_an_area_below_the_threshold():
    flat = restore_check.flatten(json.loads((ROOT / "docs" / "key_numbers.json").read_text(encoding="utf-8")))
    published = {k: v for k, v in flat.items() if rules.key_number_listed(k, rules.KEY_NUMBERS_PUBLISHED)}
    threshold = published["validation_panel.min_for_median"]
    checked = 0
    for block in ("whole_station", "partial"):
        for key, n in published.items():
            parts = key.split(".")
            if key.startswith(f"validation_panel.{block}.") and parts[-1] == "n" and len(parts) == 4 and n < threshold:
                checked += 1
                under = sorted(k for k in published if k.startswith(".".join(parts[:3]) + "."))
                assert under == [key], under                               # the count only: no median, no station score
    assert checked                                                         # the real file has such an area (Tohoku, whole-station): the test is not looking at nothing
    assert not [k for k in published if k.startswith("validation_panel.station_values")]


KEYS = ("stations", "validation_entries", "validation_panel")


def test_check_without_the_private_data_root_compares_the_rest_and_its_pass_line_names_the_skip(tmp_path):
    """The skip path, run: a checkout without the private data root (tmp_path holds neither file). Both figures come back as None, named;
    the comparison skips them, with a note each, and still compares the rest; the PASS line, which verify.py's stage 2 shows, names both."""
    n, panel, skipped = pk.private_figures(tmp_path, check=True)
    assert (n, panel) == (None, None)
    assert skipped == {"validation_entries": pk.MICRO_ACCURACY.as_posix(), "validation_panel": pk.PANEL.as_posix()}
    data = {"stations": {"headline": 1}, "validation_entries": n, "validation_panel": panel}
    cur = {"stations": {"headline": 1}, "validation_entries": 1679, "validation_panel": {"n": 1}}
    drift, notes = pk.compare(cur, data, KEYS, skipped)
    assert drift == [] and len(notes) == 2 and all("not compared" in x for x in notes)
    drift, _ = pk.compare({**cur, "stations": {"headline": 2}}, data, KEYS, skipped)
    assert [d.split(":")[0].strip() for d in drift] == ["stations"]                 # the rest is still compared
    assert pk.not_compared_suffix(skipped) == " (not compared here: validation_entries, validation_panel; no private data root)"


def test_with_the_private_data_root_everything_is_compared_and_the_pass_line_adds_nothing(tmp_path):
    (tmp_path / pk.MICRO_ACCURACY).parent.mkdir(parents=True)
    (tmp_path / pk.MICRO_ACCURACY).write_text("key,ape\na,1\nb,2\nc,3\n", encoding="utf-8")
    (tmp_path / pk.PANEL).parent.mkdir(parents=True)
    (tmp_path / pk.PANEL).write_text(json.dumps(PANEL), encoding="utf-8")
    n, panel, skipped = pk.private_figures(tmp_path, check=True)
    assert (n, panel, skipped) == (3, pk.key_numbers(PANEL), {})
    assert pk.compare({"validation_entries": 4}, {"validation_entries": 3}, ("validation_entries",), skipped)[0]   # a drift is caught
    assert pk.not_compared_suffix(skipped) == ""


def test_generating_without_the_private_data_root_still_stops(tmp_path):
    with pytest.raises(SystemExit, match="h0_rescore"):
        pk.private_figures(tmp_path, check=False)
    (tmp_path / pk.MICRO_ACCURACY).parent.mkdir(parents=True)
    (tmp_path / pk.MICRO_ACCURACY).write_text("key,ape\na,1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="accuracy panel"):
        pk.private_figures(tmp_path, check=False)


def test_gen_key_numbers_takes_its_skip_and_its_pass_line_from_these_functions_and_verify_shows_that_line():
    """gen_key_numbers' wiring, read from its text: the figures, the comparison and the PASS line come from the functions above, and verify.py's
    stage 2 reports the script's last line."""
    text = (ROOT / "dt" / "publish" / "gen_key_numbers.py").read_text(encoding="utf-8")
    flat = " ".join(text.split())                                   # as ruff format lays it out, or on one line
    assert "n_validation, validation_panel, not_compared = _panel.private_figures(ROOT, check)" in flat
    assert "drift, notes = _panel.compare(cur, data, keys, not_compared)" in flat
    check = " ".join(text[text.index("    if args.check:\n"):text.index("    if args.promote is not None:")].split())
    last = check[check.rindex('print( f"PASS: '):]                 # the last print of --check, before its exit 0
    assert last.endswith("+ _panel.not_compared_suffix(not_compared) ) sys.exit(0) # verify.py's stage 2 and the gates step show the PASS line, the last one")
    assert text.count("not_compared") == 11                         # the private keys this checkout lacks: named, set, returned, passed, compared, gathered, printed; nothing else skips
    verify = (ROOT / "governance" / "verify.py").read_text(encoding="utf-8")
    stage2 = verify[verify.index('head("2. The published figures'):verify.index('head("3. The estimation engine')]
    assert '"dt/publish/gen_key_numbers.py", "--check"' in stage2 and "r.stdout.strip().splitlines()[-1]" in stage2


def test_the_year_of_the_private_files_is_the_one_their_producers_write():
    """Neither private file's rows carry a year, so another year's figures leave both keys out; the year stated here is the producers' own."""
    h0 = (ROOT / "dt" / "validate" / "h0_rescore.py").read_text(encoding="utf-8")
    panel = (ROOT / "dt" / "validate" / "accuracy_panel.py").read_text(encoding="utf-8")
    assert f'RUN_PREFIX = "stage2_pvaware_fy{pk.FISCAL_YEAR}_"' in h0 and f'"fiscal_year": {pk.FISCAL_YEAR},' in panel
