"""No dbt description carries an internal station count (data-platform-0.1.1, audit B1).

The dbt documentation site inlines the manifest and the catalogue, so a description in `dbt/models/**/*.yml` is read by whoever opens `/dbt/`. The crosswalk, roll-up and engine-id
bases of the station-count ladder are internal and never published (CLAUDE.md; docs/DATA_CONTRACT.md section 2).
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]


def test_no_dbt_description_carries_an_internal_station_count():
    files = sorted((REPO / "dbt" / "models").rglob("*.yml"))                  # a folder's own properties file too
    assert files, "no dbt model files found: the check would pass on nothing"
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"6,?105|6,?095|6,?270|6,?039", text), f.name
