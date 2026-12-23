"""orjson off every production path (#1844): orjson has open advisories with no patched release. The loader tasks' environment
(orchestration/pgdt_pins.py ENV) sets DLT_USE_JSON=simplejson, so dlt never loads it. The API never imports dlt: import-linter's
`api-no-loader` contract (pyproject.toml) holds the source and tests/unit/test_api_scenario_runs.py's closure check what the API loads at run
time. The API image (conf/deploy/api_closure.py) does not hold orjson, so fastapi.responses' optional `import orjson` finds nothing there. The
loader check runs in a fresh interpreter, because dlt picks its backend once, when it is imported."""
import importlib.metadata
import importlib.util
import os
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
LOADERS = ("estat_econ_census_2021", "ksj_railway", "ksj_zoning", "national_holidays", "plateau_buildings")


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, REPO / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(code, **env):
    base = {k: v for k, v in os.environ.items() if k != "DLT_USE_JSON"}           # only what the test passes, never the caller's
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO, env={**base, **env}, timeout=300)
    assert r.returncode == 0, r.stderr


def test_a_loader_task_runs_dlt_on_simplejson_and_never_loads_orjson():
    value = _load("pgdt_pins_json_backend", "orchestration/pgdt_pins.py").ENV.get("DLT_USE_JSON")
    imports = "; ".join(f"import dt.ingest.{m}" for m in LOADERS)
    _run(
        f"import importlib, sys; {imports}; import dlt.common.json; "         # dlt.common re-exports the backend as `json`: read the package itself
        "assert 'orjson' not in sys.modules, 'orjson was imported'; backend = sys.modules['dlt.common.json'].json; "
        "assert backend is importlib.import_module('dlt.common.json._simplejson'), backend",
        **({"DLT_USE_JSON": value} if value is not None else {}),
    )


def test_the_api_image_holds_neither_dlt_nor_orjson():
    ac = _load("api_closure_json_backend", "conf/deploy/api_closure.py")
    pins = ac.parse_lock((REPO / "requirements_lock.txt").read_text(encoding="utf-8"))
    _, third = ac.import_closure(REPO, ac.ENTRY)
    requires = lambda name: "".join(f"Requires-Dist: {r}\n" for r in importlib.metadata.requires(name) or [])  # noqa: E731
    held = ac.closure(ac.distributions_for(third, pins), pins, requires)
    assert "fastapi" in held and not {"dlt", "orjson"} & set(held)
