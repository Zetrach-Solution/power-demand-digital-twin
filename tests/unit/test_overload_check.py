"""The DC/AC overload ratios against their source (IWA-119 row 8). No database.

The source file is kept outside git, under data/PV/, so the result on the real file is
checked only where the file is present. The rules are checked everywhere, on small
synthetic files."""
import csv
import io
import pathlib

import pytest

from dt.foundation import overload_check as oc

COLUMNS = ["id", "pref"] + [c for ac, dc in oc.BANDS.values() for c in ac + dc]


def _csv(tmp_path, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS)
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, 0) for c in COLUMNS})
    p = tmp_path / "capacity_summary_wide.csv"
    p.write_text(buf.getvalue(), encoding="utf-8")
    return p


def _row(**values):
    """A full row: every capacity column present, zero unless given."""
    return {c: str(values.get(c, 0)) for c in COLUMNS}


def test_the_ratio_is_capacity_weighted_and_the_bands_map_as_documented():
    rows = [_row(cap_AC_lt10=100, cap_DC_lt10=110, cap_AC_10_20=10, cap_DC_10_20=12,
                 cap_AC_20_50=30, cap_DC_20_50=39, cap_AC_kouatsu=50, cap_DC_kouatsu=60),
            _row(cap_AC_lt10=300, cap_DC_lt10=310, cap_AC_tokkou=20, cap_DC_tokkou=25)]
    r = oc.ratios(rows)
    assert r["lt10"] == pytest.approx(420 / 400)              # summed, not averaged per row
    assert r["t10_50"] == pytest.approx((12 + 39) / (10 + 30))
    assert r["t50_2000"] == pytest.approx(60 / 50)
    assert r["ge2000"] == pytest.approx(25 / 20)


def test_match_known_finding_and_differs():
    typed = {"lt10": 1.080, "t10_50": 1.285, "t50_2000": 1.196, "ge2000": 1.281}
    known = {"t10_50": 1.28565}
    status = {b: s for b, *_, s in oc.compare(
        {"lt10": 1.08000, "t10_50": 1.28565, "t50_2000": 1.19571, "ge2000": 1.28070}, typed, known)}
    assert status == {"lt10": "match", "t10_50": "known finding", "t50_2000": "match", "ge2000": "match"}
    # the recorded finding itself moving is a failure, and so is any other band moving
    status = {b: s for b, *_, s in oc.compare(
        {"lt10": 1.08000, "t10_50": 1.28600, "t50_2000": 1.19700, "ge2000": 1.28070}, typed, known)}
    assert status["t10_50"] == "DIFFERS" and status["t50_2000"] == "DIFFERS"


def test_a_file_that_is_not_the_pinned_one_fails(tmp_path, capsys):
    p = _csv(tmp_path, [{"cap_AC_lt10": "100", "cap_DC_lt10": "108", "cap_AC_10_20": "40", "cap_DC_10_20": "51.426",
                         "cap_AC_kouatsu": "100", "cap_DC_kouatsu": "119.571",
                         "cap_AC_tokkou": "100", "cap_DC_tokkou": "128.07"}])
    assert oc.main(["--source", str(p)]) == 1
    assert "is NOT the pinned file" in capsys.readouterr().out


def test_a_missing_source_fails_and_says_where_it_belongs(tmp_path, capsys):
    assert oc.main(["--source", str(tmp_path / "absent.csv")]) == 1
    assert "data/PV/" in capsys.readouterr().out


def test_the_typed_ratios_are_imported_not_copied():
    txt = pathlib.Path(oc.__file__).read_text(encoding="utf-8")
    assert "from dt.foundation.pv_potential import OVERLOAD" in txt
    assert "OVERLOAD = {" not in txt


def test_both_typed_copies_of_the_ratios_agree():
    """The PV generator and build_fit_regional.py each type the ratios. They must not drift apart."""
    assert oc.typed_copy(oc.SECOND_COPY) == oc.OVERLOAD


@pytest.mark.skipif(not oc.SOURCE.exists(), reason="data/PV/capacity_summary_wide.csv is not placed on this host")
def test_the_pinned_source_gives_the_recorded_result():
    assert oc.main([]) == 0
