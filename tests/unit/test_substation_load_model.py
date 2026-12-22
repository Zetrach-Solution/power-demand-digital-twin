"""The substation load engine end to end on a synthetic input folder: the loader, the features, `fit` and `predict`, the MLflow model
(its signature, `predict`, a log and load through a temporary SQLite store) and the package's own environment and image files.

The synthetic world: two areas, a calibration area (TEPCO) of three substations and KANSAI of twelve, each substation at the centre of a
1 km cell of a small grid, every cell with households and employment, no PV capacity, and KANSAI's line flows published from one source
node to each substation, so every KANSAI substation has a nodal residual. Nothing here is real data.
"""
import hashlib
import json
import pathlib
import re
import shutil
import tomllib

import numpy as np
import pandas as pd
import pytest

from substation_load import config, features, inputs, schemas, supply_areas
from substation_load.estimator import SubstationLoadEstimator

REPO = pathlib.Path(__file__).resolve().parents[2]
PACKAGE = REPO / "packages" / "substation-load"
ARROW = chr(0x2192)
HOURS_MS = inputs.hours(2024).astype("datetime64[ms]")
AREAS = {"TEPCO": (53, 39, 3), "KANSAI": (52, 35, 12)}     # first-level cell (p, u) and the number of substations


def _cells(p, u):
    return [p * 1000000 + u * 10000 + q * 1000 + v * 100 + 55 for q in range(8) for v in range(8)]


def _strings(values):
    return pd.Series(values, dtype="str")


def write_world(root, world=AREAS, pv=False, fiscal_year=2024):
    HOURS_MS = inputs.hours(fiscal_year).astype("datetime64[ms]")   # the world's hours: every hourly file is of one fiscal year
    root.mkdir(parents=True, exist_ok=True)
    (root / "line_flows").mkdir()
    rows, locs, cells = [], [], []
    for area, (p, u, n) in world.items():
        codes = _cells(p, u)
        cells += [(c, area) for c in codes]
        for i in range(n):
            lat, lon = (float(x[0]) for x in supply_areas.cell_centres(np.array([codes[i * 5]])))
            rows.append((area, f"{area[0]}{i:02d}", 20.0))
            locs.append((area, f"{area}-{i}", f"{area[0]}{i:02d}", 20.0, lat, lon))
    cap = pd.DataFrame(rows, columns=["utility", "name", "equip_mw"])
    pd.DataFrame({"utility": _strings(cap.utility), "official_code": _strings(cap.name), "name": _strings(cap.name),
                  "pri_kv": _strings(["66kV"] * len(cap)), "sec_kv": _strings(["6.6kV"] * len(cap)),
                  "equip_mw": cap.equip_mw, "opcap_mw": np.nan}).to_parquet(root / "capacity_tables.parquet")
    loc = pd.DataFrame(locs, columns=["utility", "station_id", "station_name", "opcap_mva", "lat", "lon"])
    for c in ("utility", "station_id", "station_name"):
        loc[c] = _strings(loc[c])
    loc.assign(source=_strings(["synthetic"] * len(loc))).to_parquet(root / "substation_locations.parquet")
    grid = pd.DataFrame(cells, columns=["mesh_code", "utility"]).astype({"mesh_code": "int64"})
    grid.assign(utility=_strings(grid.utility)).to_parquet(root / "grid_cells.parquet")
    rng = np.random.default_rng(3)
    codes = grid.mesh_code
    pd.DataFrame({"mesh_code": codes, "households": rng.uniform(500, 3000, len(codes))}).to_parquet(root / "population_census_cells.parquet")
    emp = rng.uniform(500, 5000, len(codes))
    pd.DataFrame({"mesh_code": codes, "employees": emp, "manufacturing_employees": emp * 0.2,
                  "establishments": rng.uniform(20, 200, len(codes))}).to_parquet(root / "economic_census_cells.parquet")
    for band, kw in (("residential", 30.0 * pv), ("commercial", 20.0 * pv)):   # with `pv`, every cell has PV capacity
        pd.DataFrame({"mesh_code": codes if pv else pd.Series([], dtype="int64"),
                      "pv_kw": kw if pv else pd.Series([], dtype=float)}).to_parquet(root / f"pv_capacity_{band}_cells.parquet")
    areas = _strings(list(AREAS))
    pd.DataFrame({"utility": areas, "below_10kw_mw": 10.0, "from_10_to_50kw_mw": 10.0, "from_50kw_to_2mw_mw": 20.0,
                  "from_2mw_mw": 10.0}).to_parquet(root / "pv_registry_size_bands.parquet")
    hourly = pd.DataFrame({"utility": _strings(np.repeat(list(AREAS), len(HOURS_MS))), "hour": np.tile(HOURS_MS, len(AREAS))})
    solar = np.clip(np.sin(np.pi * (HOURS_MS.hour.to_numpy() - 6) / 12), 0, None) * 100.0
    hourly.assign(pv_potential_mw=np.tile(solar, len(AREAS))).to_parquet(root / "area_pv_potential.parquet")
    hourly.assign(pv_curtail_mw=np.tile(0.1 * solar * pv, len(AREAS))).to_parquet(root / "area_pv_curtailment.parquet")
    pd.DataFrame({"utility": areas, "manufacturing_share": 0.2, "households_per_mw": 300.0}).to_parquet(root / "area_aggregates.parquet")
    tepco = range(world["TEPCO"][2])
    pd.DataFrame({"equipment_id": _strings([f"M{i:02d}" for i in tepco]), "header": _strings(["line"] * len(tepco)),
                  "metering_station": _strings([f"T{i:02d}" for i in tepco]), "is_line": pd.Series([True] * len(tepco), dtype=bool),
                  "far_end": _strings([""] * len(tepco)), "far_end_resolved": pd.Series([False] * len(tepco), dtype=bool),
                  }).to_parquet(root / "tokyo_line_endpoints.parquet")
    # one usable 66 kV circuit: line M00, metered at T00, supplies T01
    pd.DataFrame({"region": _strings(["r"]), "busbar": _strings(["T00"]), "circuit": _strings(["M00"]), "substation": _strings(["T01"])}).to_parquet(
        root / "tokyo_circuit_members.parquet")
    pd.DataFrame({"busbar": _strings(["T00"]), "circuit": _strings(["M00"]), "kind": _strings(["to_substations"]),
                  "grade": _strings(["confirmed"])}).to_parquet(root / "tokyo_circuit_grades.parquet")
    pd.DataFrame({"busbar": _strings(["T00"]), "circuit": _strings(["M00"]), "direct_customers": pd.Series([0.0]),
                  "generators": pd.Series([0.0])}).to_parquet(root / "tokyo_circuit_connections.parquet")
    pd.DataFrame({"equipment_id": _strings([])}).to_parquet(root / "tokyo_duplicate_line_series.parquet")
    # KANSAI: one line from the source node to each substation, a daily cycle around 0.35 of capacity, larger for later substations.
    # TEPCO: one line metered at each substation (its name), the same cycle, so its own-line sums are the reference profiles.
    t = np.arange(len(HOURS_MS))
    for area, prefix in (("KANSAI", "L"), ("TEPCO", "M")):
        lines = []
        for i in range(world[area][2]):
            mw = 0.35 * 20.0 * (1 + 0.05 * i) * (1 + 0.2 * np.cos(2 * np.pi * (t % 24 - 12) / 24))
            name, direction = ("Src", f"Src{ARROW}K{i:02d}") if area == "KANSAI" else (f"T{i:02d}", None)
            lines.append(pd.DataFrame({"utility": area, "equipment_id": f"{prefix}{i:02d}", "equipment_no": f"{prefix}{i:02d}",
                                       "equipment_name": name, "flow_positive_dir": direction, "scope": "66kV/synthetic",
                                       "hour": HOURS_MS, "flow_mw": mw}))
        lf = pd.concat(lines, ignore_index=True)
        for c in ("utility", "equipment_id", "equipment_no", "equipment_name", "flow_positive_dir", "scope"):
            lf[c] = _strings(lf[c])
        lf.to_parquet(root / "line_flows" / f"{area}.parquet")
    return inputs.InputLocation(inputs=root)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return write_world(tmp_path_factory.mktemp("substation_load") / "inputs")


@pytest.fixture(scope="module")
def cfg():
    return config.load()


@pytest.fixture(scope="module")
def X(world, cfg):
    return features.build_features(inputs.load_inputs(world, ("KANSAI",)), cfg, ("KANSAI",))


@pytest.fixture(scope="module")
def published():
    return config.published_calibration().calibration


def metered(X, factor):
    """Metered annual means of the synthetic calibration area whose total is `factor` of its listed capacity."""
    tepco = X.substations[X.substations.utility == "TEPCO"]
    return pd.Series(factor * tepco.capacity_mw.to_numpy(), index=tepco.substation.to_numpy(), name="metered_mw")


@pytest.fixture(scope="module")
def scoring(world, X, tmp_path_factory):
    """The input location with a ground-truth folder: each calibration-area substation metered flat at 0.35012 of its capacity,
    so Lambda_T recomputed from it rounds to the published 0.3501."""
    root = tmp_path_factory.mktemp("substation_load_truth")
    y = metered(X, 0.35012)
    names = [f"bank {k}" for k in y.index]
    pd.DataFrame({"station_name": _strings(np.repeat(names, 24)), "hour": np.tile(HOURS_MS[:24], len(y)),
                  "flow_mw": np.repeat(y.to_numpy(), 24)}).to_parquet(root / "tokyo_transformer_flows.parquet")
    pd.DataFrame({"station_name": _strings(names), "substation": _strings(list(y.index))}).to_parquet(root / "tokyo_truth_name_map.parquet")
    return inputs.InputLocation(inputs=world.inputs, truth=root)


def pyfunc_model(location, calibration, tmp_path):
    from mlflow.pyfunc import PythonModelContext

    from substation_load.pyfunc import SubstationLoadModel

    cal = tmp_path / "calibration.json"
    cal.write_text(calibration.model_dump_json(), encoding="utf-8")
    model = SubstationLoadModel()
    model.load_context(PythonModelContext(artifacts={"constants": str(config.default_path()), "calibration": str(cal)},
                                          model_config={"input_location": location.model_dump(mode="json")}))
    return model


REQUEST = pd.DataFrame({"area": ["KANSAI"], "fiscal_year": [2024]})


def test_the_loader_reads_and_checks_every_input(world):
    raw = inputs.load_inputs(world, ("KANSAI",))
    assert len(raw.capacity_tables) == 15 and list(raw.line_flows) == ["KANSAI"]
    assert len(raw.line_flows["KANSAI"]) == 12 * 8760
    with pytest.raises(KeyError):
        raw.line_flows["TEPCO"]                                  # an area not asked for is not read


def test_a_file_off_its_schema_is_refused(world, tmp_path):
    bad = tmp_path / "inputs"
    shutil.copytree(world.inputs, bad)
    pd.read_parquet(bad / "area_aggregates.parquet").drop(columns="households_per_mw").to_parquet(bad / "area_aggregates.parquet")
    with pytest.raises(Exception, match="households_per_mw"):
        inputs.load_inputs(inputs.InputLocation(inputs=bad))


def test_features_are_typed_frames(X):
    assert len(X.substations) == 15 and X.substations.has_cells.all()
    assert list(X.hourly) == ["KANSAI"] and X.circuits is None
    h = X.hourly["KANSAI"]
    assert set(h.residuals.columns) >= {f"K{i:02d}" for i in range(12)}
    assert len(h.pv_profile) == 8760 and (h.pv_profile >= 0).all()
    assert X.areas.at["KANSAI", "visible_share"] == pytest.approx(0.8)


def test_predict_returns_the_hourly_frame_of_both_classes(X, cfg):
    out = SubstationLoadEstimator.from_published(X, metered(X, 0.3501), cfg).predict(X)
    schemas.HOURLY_ESTIMATE.validate(out)
    assert len(out) == 12 * 8760 and out.utility.eq("KANSAI").all()
    assert out.substation.is_monotonic_increasing
    assert set(out["class"]) == {1, 2}                            # the later substations' residuals exceed 1.4 times the level
    assert np.allclose(out.gross_demand_mw - out.net_load_mw, out.pv_mw, atol=2e-3)
    assert (out.net_load_mw.round(3) == out.net_load_mw).all()     # MW at 1 kW


GOLDEN = REPO / "tests" / "fixtures" / "substation_load_fy2024" / "golden.json"
GOLDEN_AREAS = {"TEPCO": (53, 39, 12), "KANSAI": (52, 35, 12)}   # twelve in Tokyo too: an area needs ten admissible references


def fingerprint(frame):
    """Each column of an area's hourly frame as its dtype and the SHA-256 of its values' bytes (text: one value per line)."""
    out = {"rows": len(frame)}
    for c in frame.columns:
        v = frame[c].to_numpy()
        data = np.ascontiguousarray(v).tobytes() if v.dtype.kind in "biufM" else "\n".join(map(str, v)).encode("utf-8")
        out[c] = f"{v.dtype}:{hashlib.sha256(data).hexdigest()}"
    return out


def golden_estimate(root, cfg):
    """The FY2024 estimate of the golden world's two areas, fingerprinted per area: the manuscript's version, Lambda_T at 0.35012."""
    location = write_world(root, GOLDEN_AREAS, pv=True)
    areas = ("TEPCO", "KANSAI")
    X = features.build_features(inputs.load_inputs(location, areas), cfg, areas)
    out = SubstationLoadEstimator.from_published(X, metered(X, 0.35012), cfg).predict(X)
    return {a: fingerprint(out[out.utility == a].reset_index(drop=True)) for a in areas}


def test_the_fy2024_estimate_is_bit_identical_to_the_golden_record(tmp_path, cfg):
    """#1510 step 1: recorded before the year became a parameter; any moved value, hour or dtype changes a hash."""
    assert golden_estimate(tmp_path / "inputs", cfg) == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_fit_estimates_and_records_the_calibration_area_coefficients(X, cfg):
    tepco = X.substations[X.substations.utility == "TEPCO"]
    y = pd.Series(0.3 * tepco.capacity_mw.to_numpy() * np.array([0.9, 1.0, 1.1]), index=tepco.substation.to_numpy(), name="metered_mw")
    est = SubstationLoadEstimator(constants=cfg).fit(X, y)
    assert est.calibration_source_ == "fit"
    assert est.calibration_.calibration_area_load_factor == round(float(y.sum() / tepco.capacity_mw.sum()), 4)
    assert est.calibration_.fit_substations == 3
    assert set(est.fit_report_["against_published"]) == set(config.Calibration.model_fields)


def test_the_published_version_recomputes_the_load_factor_and_refuses_a_disagreement(X, cfg, published):
    est = SubstationLoadEstimator.from_published(X, metered(X, 0.35012), cfg)    # rounds to the frozen 0.3501
    r = est.fit_report_["calibration_area_load_factor"]
    assert r["used"] == published.calibration_area_load_factor == est.calibration_.calibration_area_load_factor
    assert r["recomputed"] == pytest.approx(0.35012) and r["difference"] == pytest.approx(0.00002)
    assert est.metrics()["calibration_area_load_factor_difference"] == pytest.approx(0.00002)
    assert "84b97bf" in est.fit_report_["provenance"]["source"]
    with pytest.raises(ValueError, match="rounds to 0.36"):
        SubstationLoadEstimator.from_published(X, metered(X, 0.36), cfg)


def test_the_selection_is_checked():
    from substation_load.pyfunc import selection

    assert selection(pd.DataFrame({"area": ["KANSAI", "TEPCO", "KANSAI"], "fiscal_year": [2024] * 3})) == (("KANSAI", "TEPCO"), 2024)
    assert selection(pd.DataFrame({"area": ["KANSAI"], "fiscal_year": [2027]})) == (("KANSAI",), 2027)   # any year: the folder decides
    with pytest.raises(ValueError, match="one fiscal year"):
        selection(pd.DataFrame({"area": ["KANSAI", "TEPCO"], "fiscal_year": [2024, 2025]}))
    with pytest.raises(ValueError, match="unknown areas"):
        selection(pd.DataFrame({"area": ["KANTO"], "fiscal_year": [2024]}))


def test_a_folder_holds_one_year_and_refuses_another(world, tmp_path):
    """The year of a folder is its manifest's, else its PV potential's hours'; a request for another year names both."""
    assert inputs.load_inputs(world, ("KANSAI",)).fiscal_year == 2024                    # no manifest: derived from the hours
    with pytest.raises(ValueError, match=r"FY2025 was requested, but the input folder .* holds FY2024"):
        inputs.load_inputs(world, ("KANSAI",), 2025)
    stated = tmp_path / "inputs"
    shutil.copytree(world.inputs, stated)
    (stated / "MANIFEST.json").write_text(json.dumps({"fiscal_year": 2024}), encoding="utf-8")
    with pytest.raises(ValueError, match="FY2025 was requested.*holds FY2024"):
        inputs.load_inputs(inputs.InputLocation(inputs=stated), ("KANSAI",), 2025)


def test_a_fy2025_folder_scores_end_to_end_and_records_the_skipped_recompute(scoring, published, tmp_path):
    """#1510: a synthetic FY2025 folder through the pyfunc, with the calibration area's FY2024 truth: the rows are on FY2025's grid,
    and the load factor is not recomputed from a truth of another year; the version's value is used and the reason recorded."""
    pytest.importorskip("mlflow")
    root = tmp_path / "fy2025"
    write_world(root, fiscal_year=2025)
    (root / "MANIFEST.json").write_text(json.dumps({"fiscal_year": 2025}), encoding="utf-8")
    model = pyfunc_model(inputs.InputLocation(inputs=root, truth=scoring.truth), published, tmp_path)
    out = model.predict(None, pd.DataFrame({"area": ["KANSAI"], "fiscal_year": [2025]}), {"run_id": "r1", "model_version": "7"})
    assert len(out) == 12 * 8760 and out.hour.min() == pd.Timestamp("2025-04-01") and out.hour.max() == pd.Timestamp("2026-03-31 23:00")
    assert set(out["class"]) == {1, 2}
    r = model.fit_report_["calibration_area_load_factor"]
    assert r["used"] == published.calibration_area_load_factor and "recomputed" not in r
    assert r["skipped"].startswith("the ground truth is FY2024 and the inputs FY2025")
    with pytest.raises(ValueError, match="FY2024 was requested.*holds FY2025"):
        model.predict(None, REQUEST, {"run_id": "r1", "model_version": "7"})


def test_the_pyfunc_predicts_the_signatures_columns_with_lineage(scoring, published, tmp_path):
    pytest.importorskip("mlflow")
    from substation_load.pyfunc import SIGNATURE

    model = pyfunc_model(scoring, published, tmp_path)
    out = model.predict(None, REQUEST, {"run_id": "r1", "model_version": "7"})
    assert list(out.columns) == SIGNATURE.outputs.input_names()
    assert out.run_id.eq("r1").all() and out.model_version.eq("7").all()
    assert SIGNATURE.inputs.input_names() == ["area", "fiscal_year"]
    r = model.fit_report_["calibration_area_load_factor"]        # Lambda_T recomputed from the scoring inputs
    assert r["recomputed"] == pytest.approx(0.35012) and r["used"] == published.calibration_area_load_factor


def test_the_pyfunc_refuses_a_tampered_stored_load_factor(scoring, published, tmp_path):
    pytest.importorskip("mlflow")
    tampered = published.model_copy(update={"calibration_area_load_factor": 0.36})
    model = pyfunc_model(scoring, tampered, tmp_path)
    with pytest.raises(ValueError, match="rounds to 0.3501, not to the model version's 0.36"):
        model.predict(None, REQUEST, {"run_id": "r1", "model_version": "7"})


def test_the_pyfunc_refuses_to_score_without_the_ground_truth(world, published, tmp_path):
    pytest.importorskip("mlflow")
    model = pyfunc_model(world, published, tmp_path)
    with pytest.raises(ValueError, match="ground-truth folder"):
        model.predict(None, REQUEST)


def test_log_model_registers_from_code_with_artefacts_tags_and_locked_requirements(scoring, X, cfg, published, tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    if shutil.which("uv") is None:
        pytest.skip("log_model exports the requirements from uv.lock with uv")
    from substation_load.pyfunc import log_model

    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    exp = mlflow.create_experiment("substation-load-test", artifact_location=(tmp_path / "artifacts").as_uri())
    with mlflow.start_run(experiment_id=exp):
        run = mlflow.active_run().info.run_id
        info = log_model(SubstationLoadEstimator.from_published(X, metered(X, 0.35012), cfg), input_location=scoring, git_sha="a" * 40,
                         image_digest="sha256:" + "b" * 64, registered_model_name="substation-load")
    client = mlflow.MlflowClient()
    logged = client.get_run(run).data.metrics
    assert logged["calibration_area_load_factor"] == 0.3501 and logged["calibration_area_load_factor_difference"] == pytest.approx(0.00002)
    version = client.get_model_version("substation-load", info.registered_model_version)
    assert version.tags["git_sha"] == "a" * 40 and version.tags["calibration_source"] == "published"
    assert client.get_registered_model("substation-load").tags["engine_class"] == "R"
    local = pathlib.Path(mlflow.artifacts.download_artifacts(info.model_uri, dst_path=str(tmp_path / "model")))
    assert not list(local.rglob("*.pkl")), "models from code: nothing is pickled"
    reqs = (local / "requirements.txt").read_text(encoding="utf-8")
    assert "pandas==3.1.2" in reqs and "numpy==2.5.5" in reqs
    assert json.loads((local / "artifacts" / "calibration.json").read_text(encoding="utf-8")) == published.model_dump(mode="json")
    model = mlflow.pyfunc.load_model(info.model_uri)
    out = model.predict(pd.DataFrame({"area": ["KANSAI"], "fiscal_year": [2024]}), params={"run_id": "r2", "model_version": "1"})
    assert len(out) == 12 * 8760 and out.model_version.eq("1").all()


# ---- the package's own environment and image --------------------------------------------------------------

def _root_pins():
    pins = {}
    for line in (REPO / "requirements_lock.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==([^ ;\\]+)", line)
        if m:
            pins[m.group(1).lower().replace("_", "-")] = m.group(2)
    return pins


def test_the_packages_pins_are_the_repository_locks_and_its_own():
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    lock = {p["name"]: p.get("version") for p in tomllib.loads((PACKAGE / "uv.lock").read_text(encoding="utf-8"))["package"]}
    root = _root_pins()
    for dep in project["dependencies"]:
        name, version = dep.split("==")
        assert root[name] == version, f"{name}: requirements_lock.txt has {root[name]}, the package pins {version}"
        assert lock[name] == version, f"{name}: uv.lock has {lock[name]}, the package pins {version}"


def test_the_image_is_pinned_by_digest_runs_as_a_user_and_syncs_from_the_lock():
    text = (PACKAGE / "Dockerfile").read_text(encoding="utf-8")
    froms = re.findall(r"^FROM (\S+)", text, re.M)
    assert froms and all(re.fullmatch(r"[^@\s]+:[^@\s]+@sha256:[0-9a-f]{64}", f) for f in froms)
    assert "uv sync --frozen --no-dev --no-editable" in text
    assert re.search(r"^USER 10001$", text, re.M)
    assert '"substation-load", "score"' in text
    dependabot = (REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert '"/packages/substation-load"' in dependabot
