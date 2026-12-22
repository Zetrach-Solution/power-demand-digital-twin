"""The ten areas as pub.area's rows (#1549, epic #1395): (utility, name_en, name_ja, north_south), north to south. A table of the pub target's in-memory
catalog (database memory): nothing of it reaches pgdt_pub; pub_area merges it into the run's rows.

The rule is not restated here: dt/publish/area_lines.py (area_rows, over AREAS and AREA_NAMES) is loaded by file path, as dbt's lock has not the dt
package; it is the standard library alone at import. Anything but ten rows, each utility once and north_south 1 to 10, raises, so `dbt build` fails at
this stage and nothing is written. The file is var pub_target.area_lines_file, handed over as the config value area_lines_file (pub_build.yml),
relative to dbt/, where every dbt command runs."""

import importlib.util
import sys

COLUMNS = ("utility", "name_en", "name_ja", "north_south")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rows(area_lines_file):
    """[(utility, name_en, name_ja, north_south)] in north-to-south order. Raises unless there are exactly ten, each utility once, north_south 1..10."""
    out = [tuple(r[c] for c in COLUMNS) for r in _module("pgdt_area_lines", area_lines_file).area_rows()]
    if len(out) != 10 or len({r[0] for r in out}) != 10 or sorted(r[3] for r in out) != list(range(1, 11)):
        raise ValueError(f"the areas of {area_lines_file} are not ten, each utility once and north_south 1 to 10: {out!r}")
    return out


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    session.execute("create or replace temp table stg_pub__area_rows (utility varchar, name_en varchar, name_ja varchar, north_south smallint)")
    session.executemany("insert into stg_pub__area_rows values (?, ?, ?, ?)", rows(dbt.config.get("area_lines_file")))
    return session.table("stg_pub__area_rows")
