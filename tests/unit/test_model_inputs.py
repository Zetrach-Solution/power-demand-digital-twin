"""dt/registry/model_inputs.py: the substation load engine's input folder exported from its contracted dbt models (#1205).

The warehouse is DuckDB in memory: one table per model, named as the model in a schema named as the prod target's, filled with synthetic
rows built from each model's contract (nothing here is real data). `read` runs the composed query on it, so the tests need no database.
"""
import json
import pathlib

import duckdb
import pandas as pd
import pytest
import yaml

from dt.registry import model_inputs as M
from substation_load import inputs
from substation_load.config import AREAS

SCHEMA = M.prod_schema()
DUCK_TYPES = {"text": "VARCHAR", "bigint": "BIGINT", "double precision": "DOUBLE", "timestamp": "TIMESTAMP", "boolean": "BOOLEAN",
              "integer": "INTEGER"}
# The files a FY2024 export wrote on this warehouse before the year became a parameter (#1510 step 1).
FY2024_HASHES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "substation_load_fy2024" / "export_hashes.json"


def _value(column, data_type, i):
    if column == "utility":
        return AREAS[i % len(AREAS)]
    if column == "fiscal_year":
        return 2024
    return {
        "text": f"v{i:03d}",
        "bigint": 53390000 + i,
        "double precision": i * 0.1,
        "timestamp": pd.Timestamp("2024-04-01") + pd.Timedelta(hours=i),
        "boolean": i % 2 == 0,
    }[data_type]


def _rows(m, n=30):
    """A model's synthetic rows; a year-bearing model's FY2024 rows and the same a year later as FY2025, which a FY2024 export never reads."""
    frame = pd.DataFrame({c: [_value(c, t, i) for i in range(n)] for c, t in m.columns})
    if not m.by_year:
        return frame
    later = frame.assign(fiscal_year=2025, **{c: frame[c] + pd.Timedelta(days=365) for c, t in m.columns if t == "timestamp"})
    return pd.concat([frame, later], ignore_index=True)


def _warehouse(models, n=30, override=None):
    """A DuckDB database with each model's table, its rows inserted in reverse key order (a view has no row order)."""
    con = duckdb.connect()
    con.execute(f'CREATE SCHEMA "{SCHEMA}"')
    for m in models:
        cols = ", ".join(f'"{c}" {DUCK_TYPES[t]}' for c, t in m.columns)
        con.execute(f'CREATE TABLE "{SCHEMA}"."{m.name}" ({cols})')
        frame = (override or {}).get(m.name)
        if frame is None:
            frame = _rows(m, n)
        frame = frame.iloc[::-1].reset_index(drop=True)
        con.register("rows_in", frame)
        con.execute(f'INSERT INTO "{SCHEMA}"."{m.name}" SELECT * FROM rows_in')
        con.unregister("rows_in")
    return con


class Reader:
    """The injected `read`: runs the composed statement on DuckDB, records it, and yields the rows in batches of `batch`."""

    def __init__(self, con, batch=None):
        self.con, self.batch, self.calls = con, batch, []

    def __call__(self, statement, names, params):
        text = statement.as_string()
        self.calls.append((text, list(params)))
        frame = self.con.execute(text.replace("%s", "?"), list(params)).df()
        assert list(frame.columns) == list(names)
        step = self.batch or max(len(frame), 1)
        for start in range(0, max(len(frame), 1), step):
            yield frame.iloc[start : start + step]


def _export(tmp_path, models_file=M.MODELS_FILE, override=None, batch=None, chunk_rows=M.CHUNK_ROWS, out="out", fiscal_year=2024):
    reader = Reader(_warehouse(M.models(models_file), override=override), batch)
    manifest = M.export(tmp_path / out, fiscal_year=fiscal_year, read=reader, models_file=models_file, chunk_rows=chunk_rows,
                        commit={"commit": "test"})
    return manifest, reader


def _by_file(manifest, part):
    return {e["file"]: e for e in manifest[part]}


def test_the_model_list_is_read_from_the_properties_file():
    spec = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))["models"]
    found = {m.name: m for m in M.models()}
    assert set(found) == {m["name"] for m in spec if (m.get("config") or {}).get("meta", {}).get("engine_input")}
    for m in spec:
        assert found[m["name"]].names == [c["name"] for c in m["columns"]]
        assert found[m["name"]].engine_input == m["config"]["meta"]["engine_input"]
    assert found["substation_load_line_flows"].key == ("utility", "equipment_id", "hour")
    assert found["substation_load_grid_cells"].key == ("mesh_code",)
    assert all(m.key for m in found.values())
    assert SCHEMA == yaml.safe_load(M.PROJECT_FILE.read_text(encoding="utf-8"))["vars"]["target_schemas"]["prod"]


def test_a_model_added_to_the_properties_file_is_exported_without_a_code_change(tmp_path):
    spec = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))
    spec["models"] = [m for m in spec["models"] if m["name"] != "substation_load_tokyo_circuit_grades"]     # every engine file has its model (#1434)
    models_file = tmp_path / "without.yml"
    models_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    manifest, _ = _export(tmp_path, models_file, out="without")
    assert _by_file(manifest, "not_exported")["tokyo_circuit_grades.parquet"]["reason"].startswith("not built yet")
    spec["models"].append(
        {
            "name": "substation_load_tokyo_circuit_grades",
            "config": {"meta": {"engine_input": "tokyo_circuit_grades.parquet"}},
            "data_tests": [{"dbt_utils.unique_combination_of_columns": {"arguments": {"combination_of_columns": ["busbar", "circuit"]}}}],
            "columns": [
                {"name": "busbar", "data_type": "text", "data_tests": ["not_null"]},
                *({"name": c, "data_type": "text"} for c in ("circuit", "kind", "grade")),
            ],
        }
    )
    models_file = tmp_path / "models.yml"
    models_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    manifest, _ = _export(tmp_path, models_file)
    row = _by_file(manifest, "exported")["tokyo_circuit_grades.parquet"]
    assert row["model"] == "substation_load_tokyo_circuit_grades" and row["key"] == ["busbar", "circuit"]
    assert (tmp_path / "out" / "tokyo_circuit_grades.parquet").exists()


def test_each_query_orders_by_the_key_and_the_file_keeps_that_order(tmp_path):
    manifest, reader = _export(tmp_path)
    texts = [t for t, _ in reader.calls]
    assert f'SELECT "utility", "station_id", "station_name", "opcap_mva", "lat", "lon", "source" FROM "{SCHEMA}"."substation_load_substation_locations" ORDER BY "utility", "station_id"' in texts
    assert f'SELECT "mesh_code", "utility" FROM "{SCHEMA}"."substation_load_grid_cells" ORDER BY "mesh_code"' in texts
    assert all(f'FROM "{SCHEMA}".' in t for t in texts)
    for e in manifest["exported"]:
        frame = pd.read_parquet(tmp_path / "out" / e["file"])
        keys = list(frame[e["key"]].itertuples(index=False, name=None))
        assert keys == sorted(keys) and len(frame) == e["rows"] > 0


def test_the_line_flows_are_read_one_area_at_a_time_in_the_engines_order(tmp_path):
    manifest, reader = _export(tmp_path)
    flows = [(t, p) for t, p in reader.calls if "substation_load_line_flows" in t]
    assert [p for _, p in flows] == [[a, 2024] for a in AREAS]
    assert all(t.endswith(' WHERE "utility" = %s AND "fiscal_year" = %s ORDER BY "utility", "equipment_id", "hour"') for t, _ in flows)
    assert all('"fiscal_year"' not in t[: t.index(" FROM ")] for t, _ in flows)       # bound, not selected: the file's columns are the engine's
    exported = _by_file(manifest, "exported")
    for area in AREAS:
        frame = inputs.LineFlows(tmp_path / "out" / "line_flows", AREAS)[area]  # the engine's own reader and schema
        assert set(frame["utility"]) == {area}
        assert exported[f"line_flows/{area}.parquet"]["rows"] == len(frame)


def test_a_fy2024_export_writes_the_files_it_wrote_before_the_year_was_bound(tmp_path):
    """#1510: the year is bound in every year-bearing model's query and left out of its file; FY2024's files hash as they did when the
    models typed the year, though the warehouse now holds FY2025 rows too. The manifest names the year and each area's line-flow rows."""
    manifest, reader = _export(tmp_path)
    assert {e["file"]: e["sha256"] for e in manifest["exported"]} == json.loads(FY2024_HASHES.read_text(encoding="utf-8"))
    bound = {t.split(".", 1)[1].split('"')[1] for t, p in reader.calls if '"fiscal_year" = %s' in t and p[-1] == 2024}
    assert bound == {"substation_load_line_flows", "substation_load_area_pv_potential", "substation_load_area_pv_curtailment",
                     "substation_load_tokyo_duplicate_line_series", "substation_load_pv_registry_size_bands",
                     "substation_load_pv_capacity_commercial_cells"}                        # the commercial cells by year too, same hash (#1963)
    assert manifest["fiscal_year"] == 2024 and manifest["line_flow_rows"] == {a: 3 for a in AREAS}
    for e in manifest["exported"]:
        assert "fiscal_year" not in pd.read_parquet(tmp_path / "out" / e["file"]).columns


def test_an_area_with_no_line_flows_for_the_year_is_not_exported(tmp_path):
    flows = next(m for m in M.models() if m.name == "substation_load_line_flows")
    rows = _rows(flows)
    rows = rows[~((rows.fiscal_year == 2025) & (rows.utility == "OKINAWA"))]
    manifest, _ = _export(tmp_path, override={flows.name: rows}, fiscal_year=2025)
    assert manifest["fiscal_year"] == 2025 and manifest["line_flow_rows"]["OKINAWA"] == 0 and manifest["line_flow_rows"]["TEPCO"] == 3
    assert _by_file(manifest, "not_exported")["line_flows/OKINAWA.parquet"]["reason"] == "no line flows for FY2025"
    assert not (tmp_path / "out" / "line_flows" / "OKINAWA.parquet").exists() and manifest["failed"] == 0
    tepco = pd.read_parquet(tmp_path / "out" / "line_flows" / "TEPCO.parquet")
    assert tepco.hour.min() >= pd.Timestamp("2025-04-01")                               # the year's rows only


def test_a_year_bearing_file_with_no_rows_for_the_year_is_not_exported(tmp_path):
    """The PV potential of a year the generator has not computed, the size bands of a year with no 30 September snapshot of Table B
    (#1641) and the commercial cells of a year whose facility list is not geocoded (#1963): refused, not written empty (the engine would
    read it as zero PV)."""
    required = (("substation_load_area_pv_potential", "area_pv_potential.parquet"),
                ("substation_load_pv_registry_size_bands", "pv_registry_size_bands.parquet"),
                ("substation_load_pv_capacity_commercial_cells", "pv_capacity_commercial_cells.parquet"))
    held = {}
    for name, _ in required:
        rows = _rows(next(m for m in M.models() if m.name == name))
        held[name] = rows[rows.fiscal_year == 2024]
    manifest, _ = _export(tmp_path, override=held, fiscal_year=2025)
    for name, file in required:
        refused = _by_file(manifest, "not_exported")[file]
        assert refused == {"file": file, "model": name, "reason": f"no rows of {name} for FY2025"}
        assert file not in _by_file(manifest, "exported") and not (tmp_path / "out" / file).exists()
    assert manifest["failed"] == 0
    assert "area_pv_curtailment.parquet" in _by_file(manifest, "exported")            # a year that has rows is written as before


def test_an_empty_duplicate_series_list_is_exported_not_refused(tmp_path):
    """No Tokyo duplicate series in a year is a valid answer, not a missing input: the file is written empty and the engine reads it."""
    assert M.ROWS_REQUIRED == {M.LINE_FLOWS, "area_pv_potential.parquet", "pv_registry_size_bands.parquet", "pv_capacity_commercial_cells.parquet"}
    duplicates = next(m for m in M.models() if m.name == "substation_load_tokyo_duplicate_line_series")
    rows = _rows(duplicates)
    manifest, _ = _export(tmp_path, override={duplicates.name: rows[rows.fiscal_year == 2024]}, fiscal_year=2025)
    written = _by_file(manifest, "exported")[duplicates.engine_input]
    assert manifest["not_exported"] == [] and manifest["failed"] == 0
    assert written["rows"] == 0 and duplicates.engine_input not in _by_file(manifest, "not_exported")
    assert pd.read_parquet(tmp_path / "out" / duplicates.engine_input).empty


def test_the_export_writes_the_requested_areas_line_flows_only(tmp_path):
    """#1510: plan exports the areas it scores; an unrequested area's missing flows refuse nothing, and its file is listed as not requested."""
    flows = next(m for m in M.models() if m.name == "substation_load_line_flows")
    rows = _rows(flows)
    rows = rows[~((rows.fiscal_year == 2025) & (rows.utility == "OKINAWA"))]
    reader = Reader(_warehouse(M.models(), override={flows.name: rows}))
    manifest = M.export(tmp_path / "out", fiscal_year=2025, areas=["KANSAI", "TEPCO"], read=reader, commit={"commit": "test"})
    assert [p[0] for t, p in reader.calls if flows.name in t] == ["TEPCO", "KANSAI"]          # the engine's order
    assert manifest["areas"] == ["TEPCO", "KANSAI"] and set(manifest["line_flow_rows"]) == {"TEPCO", "KANSAI"}
    assert manifest["not_exported"] == [] and manifest["failed"] == 0
    assert sorted(manifest["not_requested"]) == sorted(f"line_flows/{a}.parquet" for a in AREAS if a not in ("TEPCO", "KANSAI"))
    assert sorted(p.name for p in (tmp_path / "out" / "line_flows").iterdir()) == ["KANSAI.parquet", "TEPCO.parquet"]
    with pytest.raises(ValueError, match="unknown or no areas"):
        M.export(tmp_path / "other", fiscal_year=2025, areas=["MARS"], read=reader, commit={"commit": "test"})


def test_the_hash_does_not_depend_on_the_batch_size_and_content_hash_reads_it_back(tmp_path):
    hashes = []
    for i, (batch, chunk) in enumerate([(None, M.CHUNK_ROWS), (7, 5), (1, 1)]):
        manifest, _ = _export(tmp_path, batch=batch, chunk_rows=chunk, out=f"out{i}")
        hashes.append({e["file"]: e["sha256"] for e in manifest["exported"]})
        for e in manifest["exported"]:
            assert M.content_hash(tmp_path / f"out{i}" / e["file"]) == e["sha256"]
            assert M.content_hash(tmp_path / f"out{i}" / e["file"], chunk_rows=4) == e["sha256"]
    assert hashes[0] == hashes[1] == hashes[2] and hashes[0]


def test_the_hash_moves_with_a_value():
    model = M.Model("m", "grid_cells.parquet", ("mesh_code",), (("mesh_code", "bigint"), ("utility", "text")))
    schema = M._arrow_schema(model)

    def digest(utilities):
        d = M._start(model.names)
        d.update(M._rows(M._frame(M._table(pd.DataFrame({"mesh_code": ["1", "2"], "utility": utilities}), model, schema))))
        return d.hexdigest()

    assert digest(["TEPCO", "KANSAI"]) != digest(["TEPCO", "CHUBU"])
    assert digest(["TEPCO", None]) != digest(["TEPCO", ""])


def _renamed(tmp_path, model, old, new):
    """A copy of the properties file in which `model`'s column `old` is named `new`."""
    spec = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))
    for m in spec["models"]:
        if m["name"] == model:
            for c in m["columns"]:
                if c["name"] == old:
                    c["name"] = new
    models_file = tmp_path / "models.yml"
    models_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    return models_file


def test_every_built_model_passes_the_engines_schema(tmp_path):
    """#1330: each contracted model's columns and types are the engine's file's, so every one is exported and none fails."""
    manifest, _ = _export(tmp_path)
    assert manifest["failed"] == 0
    exported = _by_file(manifest, "exported")
    for m in M.models():
        for file, _area in M._files(m):
            assert exported[file]["model"] == m.name
    for _name, file, schema in inputs.INPUT_FILES:
        if file in exported:
            schema.validate(pd.read_parquet(tmp_path / "out" / file))  # the engine's own check, on the file it would read


def test_a_column_mismatch_writes_no_file_is_reported_and_fails_the_command(tmp_path, capsys, monkeypatch):
    models_file = _renamed(tmp_path, "substation_load_area_pv_curtailment", "hour", "ts")
    manifest, reader = _export(tmp_path, models_file)
    failed = _by_file(manifest, "not_exported")["area_pv_curtailment.parquet"]
    assert failed["model"] == "substation_load_area_pv_curtailment"
    assert "schema mismatch" in failed["reason"] and "hour" in failed["reason"]
    assert not (tmp_path / "out" / "area_pv_curtailment.parquet").exists()
    assert not any("substation_load_area_pv_curtailment" in t for t, _ in reader.calls)  # refused before any query
    assert manifest["failed"] == 1
    assert not list((tmp_path / "out").rglob("*.part"))

    monkeypatch.setattr(M, "MODELS_FILE", models_file)
    monkeypatch.setattr(M.export, "__kwdefaults__", {**M.export.__kwdefaults__, "models_file": models_file})
    code = M.main(["export", "--out", str(tmp_path / "cli"), "--fiscal-year", "2024"], read=Reader(_warehouse(M.models(models_file))),
                  reader=lambda schema: True)
    assert code == 1
    assert "not exported area_pv_curtailment.parquet: schema mismatch" in capsys.readouterr().out
    assert json.loads((tmp_path / "cli" / M.MANIFEST).read_text(encoding="utf-8"))["failed"] == 1


def test_a_value_the_engine_refuses_leaves_no_file(tmp_path):
    cells = pd.DataFrame({"mesh_code": [53390001, 53390002], "utility": ["TEPCO", None]})
    manifest, _ = _export(tmp_path, override={"substation_load_grid_cells": cells})
    assert "grid_cells.parquet" in _by_file(manifest, "not_exported")
    assert not (tmp_path / "out" / "grid_cells.parquet").exists()
    assert not list((tmp_path / "out").rglob("*.part"))


def test_the_manifest_accounts_for_every_engine_input(tmp_path):
    manifest, _ = _export(tmp_path)
    files = [e["file"] for e in manifest["exported"] + manifest["not_exported"]]
    expected = [f for _, f, _ in inputs.INPUT_FILES] + [f"line_flows/{a}.parquet" for a in AREAS]
    assert sorted(files) == sorted(expected) and len(files) == len(set(files))
    for e in manifest["not_exported"]:
        assert e["reason"]
        assert not (tmp_path / "out" / e["file"]).exists()
    not_built = {e["file"] for e in manifest["not_exported"] if e["model"] is None}
    assert not_built == set()                                        # #1434: all 26 engine inputs are contracted models
    assert len({e["file"] for e in manifest["exported"]}) == len(expected) == 26
    assert all(e["reason"].startswith("not built yet") for e in manifest["not_exported"] if e["model"] is None)
    on_disk = json.loads((tmp_path / "out" / M.MANIFEST).read_text(encoding="utf-8"))
    assert on_disk == manifest and on_disk["commit"] == {"commit": "test"} and on_disk["schema"] == SCHEMA


def test_a_model_outside_the_prod_schema_is_refused(tmp_path):
    spec = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))
    for m in spec["models"]:
        if m["name"] == "substation_load_grid_cells":
            m["config"]["schema"] = "validation"
    models_file = tmp_path / "models.yml"
    models_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    manifest, reader = _export(tmp_path, models_file)
    assert _by_file(manifest, "not_exported")["grid_cells.parquet"]["reason"].startswith("refused: its properties name schema validation")
    assert not any("grid_cells" in t for t, _ in reader.calls)


def test_the_command_stops_naming_the_reader_role_when_the_schema_cannot_be_read(tmp_path):
    with pytest.raises(SystemExit) as stop:
        M.main(["export", "--out", str(tmp_path), "--fiscal-year", "2024"], read=Reader(duckdb.connect()), reader=lambda schema: False)
    message = str(stop.value)
    assert SCHEMA in message and M.READER_ROLE == "pgdt_engine" and "\n" not in message
    assert "run as DT_DB_ROLE=pgdt_engine" in message and "prod target's build" in message and "does not exist yet" not in message
    assert not (tmp_path / M.MANIFEST).exists()


def test_python_m_dt_has_the_verb(monkeypatch):
    from dt.__main__ import main as dt_main

    seen = []
    monkeypatch.setattr(M, "main", lambda argv: seen.append(argv) or 0)
    assert dt_main(["model-inputs", "export", "--out", "x"]) == 0
    assert seen == [["export", "--out", "x"]]


def test_the_module_reaches_the_warehouse_only_through_dt_db():
    source = pathlib.Path(M.__file__).read_text(encoding="utf-8")
    assert "import psycopg" not in source and "from psycopg" not in source
