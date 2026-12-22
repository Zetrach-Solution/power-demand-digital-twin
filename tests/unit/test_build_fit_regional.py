"""dt/foundation/build_fit_regional.py's sheet reader on rows built here in the workbook's own shape: each sheet is read with the loader's
columns for its kind (#1648). No workbook file, no database."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dt.foundation import build_fit_regional as b  # noqa: E402

HEADER = [("title",), (None, "unit"), ("h3",), ("h4",), ("h5",)]


def test_a_transferred_row_lands_in_its_own_bands_one_column_left_of_the_new_sheet():
    # lt10, ge10, its five bands; then a ninth column the loader does not read, which must reach no tier
    rows = [*HEADER, ("PlaceA", 40.0, 6.0, 1.0, 2.0, 1.0, 1.0, 1.0, 99.0)]
    assert b.read_sheet(rows, "transferred") == {"PlaceA": (40.0, 1.0, 4.0, 1.0)}


def test_a_new_row_skips_the_on_site_subset_and_the_10_kw_total():
    rows = [*HEADER, ("PlaceA", 100.0, 7.0, 60.0, 10.0, 20.0, 10.0, 15.0, 5.0)]
    assert b.read_sheet(rows, "new") == {"PlaceA": (100.0, 10.0, 45.0, 5.0)}


def test_a_repeated_label_is_summed_and_an_empty_cell_is_zero():
    rows = [
        *HEADER,
        ("PlaceA", 1.0, None, 1.0, 1.0, 0, 0, 0),
        ("PlaceA", 2.0, 3.0, 3.0, None, 3.0, 0, 0),
    ]
    assert b.read_sheet(rows, "transferred") == {"PlaceA": (3.0, 4.0, 4.0, 0.0)}
