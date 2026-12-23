"""Persist calls the engine interface and imports no engine (decision 0034, #235). What the engine module used to supply to persist is now read from conf/ and the registry;
these tests hold the two equal, and hold the sequence of calls to what persist has always made.
The seam itself, no import of dt.engine.estimate directly or through another module, is import-linter's persist-engine-seam contract (pyproject.toml)."""
import importlib.util
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "pipelines" / "persist_stage2_fy2024.py"
sys.path.insert(0, str(ROOT))


def _load():
    spec = importlib.util.spec_from_file_location("persist_stage2_fy2024", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def persist():
    return _load()


def test_the_values_persist_read_from_the_engine_module_are_the_ones_it_reads_now(persist):
    from dt.engine.estimate import v6_5 as engine
    assert persist.ROOT == engine.ROOT and list(persist._ALL) == list(engine.REGIONS)
    assert persist.IDX.equals(engine.IDX) and persist.Z1_GATE == tuple(engine.Z1_GATE)
    assert persist.ENGINE_ID == "dt.engine.estimate.v6_5" and persist.MODEL_VERSION == "v6_5"       # what the run record has always stored


class Fake:
    def __init__(self, idx_len):
        self.calls = []
        self.n = idx_len

    def __call__(self, area, blend=None):
        self.calls.append((area,) if blend is None else (area, blend))
        n = 2
        z = np.zeros((n, self.n))
        return {"stations": [f"{area}{i}" for i in range(n)], "net": z, "gross": z, "pv": z, "src": np.array(["z1", "z2"]), "f_src": "x", "covered": np.ones(self.n, bool)}


def test_the_calibration_runs_first_once_and_each_area_follows(persist):
    """The calls persist made before the seam: compute('TEPCO') first when TEPCO is not asked for, then compute(area, blend=True) per area. With TEPCO asked for, the calibration
    result is the area's result and TEPCO is computed once."""
    from dt.engine import registry
    fake = Fake(len(persist.IDX))
    engine = registry.create(persist._ENTRY, compute=fake)
    engine.fit()
    assert fake.calls == [("TEPCO",)]
    engine.predict("KANSAI")
    engine.predict("TEPCO")
    engine.predict("KYUSHU")
    assert fake.calls == [("TEPCO",), ("KANSAI", True), ("KYUSHU", True)]
