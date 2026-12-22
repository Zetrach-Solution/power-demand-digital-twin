"""The bundle does no per-unit work that leaves the process: the same number of database statements and policy-file reads whatever the number of units. This pins the cold-load fix (Zetrach-Solution/power-grid-dt-history#1373:
the wait before the first byte of /v1/bundle fell from 9,156 ms to about 200 ms) after the capacity floor was removed (the floor read it used to count is gone). The tests count statements
and reads, never seconds."""
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402
from test_api_store import FakeDB  # noqa: E402

from dt import disclosure  # noqa: E402
from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402


class ManyUnitsDB(FakeDB):
    """The test database of test_api_store, answering the bundle's units statement with `n` register units."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def __call__(self, view, sql, params=()):
        if sql.startswith("SELECT s.station_key, s.utility, s.name, s.municipality"):
            self.calls.append((view, sql))
            base = {"municipality": "M", "operating_capacity_source": "opcap_mva", "rank_eligible_member": True, "reverse_eligible": True, "has_series": True, "load_eligible": False,
                    "flag_reason": None, "basis": "model estimate", "placed": True, "label_lon": 139.5, "label_lat": 35.5, "operating_capacity_mw": 40.0}
            return [dict(base, station_key=f"A/{i}", utility="A", name=f"S{i}", frame_col=i) for i in range(self.n)]
        return super().__call__(view, sql, params)


def bundle(n, audience="partner"):
    db = ManyUnitsDB(n)
    reply = call(api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve), "/v1/bundle", audience=audience)
    assert reply["status"] == 200 and len(json.loads(reply["body"])["units"]) == n
    return db


def test_the_number_of_statements_for_a_bundle_does_not_depend_on_the_number_of_units():
    small, large = bundle(2), bundle(1500)
    assert len(small.calls) == len(large.calls), f"{len(small.calls)} statements for 2 units, {len(large.calls)} for 1,500"
    assert len(large.calls) < 20, "a bundle is a handful of statements, not one per unit"


def test_the_policy_file_is_read_a_fixed_number_of_times_whatever_the_number_of_units(monkeypatch):
    reads = []
    real = disclosure.policy
    monkeypatch.setattr(disclosure, "policy", lambda: reads.append(1) or real())
    bundle(2)
    small = len(reads)
    reads.clear()
    bundle(1500)
    assert len(reads) == small and small <= 2, f"{small} policy reads for 2 units, {len(reads)} for 1,500"
