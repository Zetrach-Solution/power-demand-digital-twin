"""The engine-equivalence check (governance/engine_equivalence.py, IWA-102): its pure parts.

Running the engine needs the database and takes minutes; that is the done-check, not
a unit test. Here: the first-difference finder and its tolerance, the spread report,
the digests, the manifest guard, revision resolution, and the self-test's perturbation.
"""
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import engine_equivalence as e  # noqa: E402

HOURS = ["2024-04-01 00:00:00", "2024-04-01 01:00:00", "2024-04-01 02:00:00"]


def area(stations=("A", "B"), shift=None, by=1e-12, src=("z2", "z1"), f_src="own", covered=(True, False, True)):
    net = np.arange(6, dtype=float).reshape(2, 3) * 100
    if shift:
        net[shift] += by
    return {"stations": np.array(stations), "net": net, "gross": net + 1, "pv": net * 0,
            "src": np.array(src), "covered": np.array(covered), "f_src": np.array(f_src),
            "R": np.arange(6, dtype=float).reshape(3, 2), "R_cols": np.array(["A", "B"]),
            "cov": np.ones((2, 2)), "cov_index": np.array(list(stations)), "cov_cols": np.array(["hh", "pv"]),
            "lev": np.array([1.0, 2.0]), "lev_index": np.array(list(stations))}


def test_identical_runs_are_the_same():
    assert e.first_difference({"TEPCO": area()}, {"TEPCO": area()}, HOURS) is None


def test_one_value_is_named_by_area_station_field_and_hour():
    d = e.first_difference({"TEPCO": area()}, {"TEPCO": area(shift=(1, 2))}, HOURS)
    assert d.startswith("TEPCO, station B, hour 2024-04-01 02:00:00: net")
    assert "1 value(s) differ" in d


def test_the_default_is_exact_down_to_the_last_bit():
    # Kansai's run-to-run noise on 2026-09-12 was 4.3e-14 MW. By default that is a difference.
    assert e.first_difference({"X": area()}, {"X": area(shift=(0, 1), by=4.3e-14)}, HOURS) is not None


def test_the_tolerance_is_fixed_and_relaxes_values_only():
    assert e.TOLERANCE == 1e-9
    small, big = area(shift=(0, 1), by=4.3e-14), area(shift=(0, 1), by=1e-6)
    assert e.first_difference({"X": area()}, {"X": small}, HOURS, tol=e.TOLERANCE) is None
    assert "beyond 1e-09" in e.first_difference({"X": area()}, {"X": big}, HOURS, tol=e.TOLERANCE)
    for changed in (area(stations=("B", "A")), area(src=("z2", "z2")),
                    area(covered=(True, True, True)), area(f_src="TEPCO fallback")):
        assert e.first_difference({"X": area()}, {"X": changed}, HOURS, tol=e.TOLERANCE) is not None


def test_the_intermediates_are_compared_and_located():
    b = area(); b["R"] = b["R"].copy(); b["R"][2, 1] += 1.0
    assert "hour 2024-04-01 02:00:00, column B: R" in e.first_difference({"X": area()}, {"X": b}, HOURS)
    b = area(); b["lev"] = np.array([1.0, 2.5])
    assert "station B: lev" in e.first_difference({"X": area()}, {"X": b}, HOURS)
    b = area(); b["cov_cols"] = np.array(["hh", "manu"])
    assert "cov_cols" in e.first_difference({"X": area()}, {"X": b}, HOURS)


def test_fields_of_stores_plain_arrays_that_load_without_pickle(tmp_path):
    # The bug this pins: R_cols was stored as None, an object array, and loading it failed.
    import pandas as pd
    idx = pd.date_range("2024-04-01", periods=3, freq="h")
    r = {"stations": ["B", "A"], "net": np.ones((2, 3)), "gross": np.ones((2, 3)), "pv": np.zeros((2, 3)),
         "src": np.array(["z2", "z1"]), "covered": np.array([True, False, True]), "f_src": "own",
         "R": pd.DataFrame([[1.0, 2.0]] * 3, index=idx, columns=["Y", "X"]),
         "cov": pd.DataFrame([[3.0, 4.0], [1.0, 2.0]], index=["B", "A"], columns=["pv", "hh"]),
         "lev": pd.Series([2.0, 1.0], index=["B", "A"])}
    f = e.fields_of(r)
    assert all(np.asarray(v).dtype != object for v in f.values())
    np.savez(tmp_path / "X.npz", **f)
    back = e.area_arrays(tmp_path, "X")
    assert set(back) == set(e.FIELDS) and list(back["R_cols"]) == ["X", "Y"] and back["R"][0].tolist() == [2.0, 1.0]
    assert list(back["cov_index"]) == ["A", "B"] and list(back["lev_index"]) == ["A", "B"]
    (tmp_path / "X.npz").unlink()          # closed: Windows can delete it


def test_labels_are_compared_before_their_values():
    order = list(e.FIELDS)
    for label, val in (("R_cols", "R"), ("cov_index", "cov"), ("cov_cols", "cov"), ("lev_index", "lev")):
        assert order.index(label) < order.index(val)


def test_intermediates_are_compared_by_label_not_by_row_order():
    # covariates() ends in GROUP BY with no ORDER BY, so cov's rows come back in whatever
    # order the database chooses (IWA-101). compute_region reads cov by label, so the order
    # is not part of the result; a value under a label is.
    v, idx, cols = e.canon_table(np.array([[1.0, 2.0], [3.0, 4.0]]), ["B", "A"], ["pv", "hh"])
    assert list(idx) == ["A", "B"] and list(cols) == ["hh", "pv"]
    assert v.tolist() == [[4.0, 3.0], [2.0, 1.0]]
    same = e.canon_table(np.array([[4.0, 3.0], [2.0, 1.0]]), ["A", "B"], ["hh", "pv"])
    assert np.array_equal(same[0], v) and list(same[1]) == list(idx)
    changed = e.canon_table(np.array([[4.0, 3.0], [2.0, 9.0]]), ["A", "B"], ["hh", "pv"])
    assert not np.array_equal(changed[0], v)
    s, i, _ = e.canon_table(np.array([2.0, 1.0]), ["B", "A"], None)   # a Series (lev)
    assert list(i) == ["A", "B"] and s.tolist() == [1.0, 2.0]


def test_spread_counts_mw_only_for_net_gross_and_pv():
    b = area(); b["cov"] = b["cov"] * 1000.0          # households, not MW
    worst, rows, others = e.spread(area(), b)
    assert worst == 0.0 and rows == 0 and others == ["cov"]


def test_equal_infinities_are_equal_and_nan_equals_nan():
    a, b = area(), area()
    a["pv"][0, 1] = b["pv"][0, 1] = np.inf
    a["pv"][1, 1] = b["pv"][1, 1] = np.nan
    assert e.first_difference({"X": a}, {"X": b}, HOURS) is None
    assert e.first_difference({"X": a}, {"X": b}, HOURS, tol=e.TOLERANCE) is None
    b["pv"][1, 1] = 0.0
    assert "pv" in e.first_difference({"X": a}, {"X": b}, HOURS, tol=e.TOLERANCE)


def test_spread_reports_the_largest_difference_and_names_other_fields():
    assert e.spread(area(), area()) == (0.0, 0, [])
    worst, rows, others = e.spread(area(), area(shift=(1, 2), by=4.3e-14))
    assert rows == 1 and 0 < worst < 1e-13 and others == []
    assert e.spread(area(), area(src=("z2", "z2")))[2] == ["src"]


def test_an_empty_area_cannot_be_compared():
    fin = {"net": 6, "gross": 6, "pv": 6}
    e.check_manifest({"areas": ["X"], "stats": {"X": {"stations": 2, "finite": fin}}}, "head")
    bads = [{"stations": 0, "finite": fin}] + [{"stations": 2, "finite": {**fin, f: 0}} for f in ("net", "gross", "pv")]
    for bad in bads:
        with pytest.raises(e.CannotCompare):
            e.check_manifest({"areas": ["X"], "stats": {"X": bad}}, "head")


def test_an_area_in_only_one_run_is_a_difference():
    assert e.first_difference({"X": area()}, {"Y": area()}, HOURS) == "X: present in only one run"


def test_station_lists_of_different_length_are_named_as_such():
    b = area(); b["stations"] = np.array(["A", "B", "C"])
    assert "stations has 2 entries against 3" in e.first_difference({"X": area()}, {"X": b}, HOURS)


def test_a_covered_difference_names_its_hour():
    d = e.first_difference({"X": area()}, {"X": area(covered=(True, True, True))}, HOURS)
    assert d.startswith("X, hour 2024-04-01 01:00:00: covered")


def test_a_self_test_that_does_not_bite_cannot_compare_rather_than_differs():
    assert e.self_test_verdict([("exact", "X: net ..."), ("within", "X: net ...")]) == 0
    with pytest.raises(e.CannotCompare):
        e.self_test_verdict([("exact", "X: net ..."), ("within", None)])


def _no_run(*_a, **_k):
    pytest.fail("a guard must stop the comparison before anything is exported or run")


def test_the_same_tree_exits_2_before_anything_runs(monkeypatch, capsys):
    # The must-fix guard: --base HEAD --head HEAD compares a commit with itself.
    monkeypatch.setattr(e, "dirty_watched", lambda: [])
    monkeypatch.setattr(e, "export", _no_run)
    monkeypatch.setattr(sys, "argv", ["engine_equivalence.py", "--base", "HEAD", "--head", "HEAD"])
    assert e.main() == 2
    assert "same tree" in capsys.readouterr().err


def test_a_dirty_tree_is_refused_whatever_names_the_checked_out_commit(monkeypatch, capsys):
    monkeypatch.setattr(e, "dirty_watched", lambda: ["dt/engine/estimate/v6_5/engine.py"])
    monkeypatch.setattr(e, "export", _no_run)
    for head in ("HEAD", "@", e.resolve("HEAD")):
        monkeypatch.setattr(sys, "argv", ["engine_equivalence.py", "--base", "HEAD", "--head", head])
        assert e.main() == 2, head
        assert "uncommitted changes" in capsys.readouterr().err, head


def test_an_unknown_revision_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(e, "export", _no_run)
    monkeypatch.setattr(sys, "argv", ["engine_equivalence.py", "--base", "no-such-revision-iwa102"])
    assert e.main() == 2
    assert "is not a commit here" in capsys.readouterr().err


def test_the_hours_are_compared(tmp_path):
    d = tmp_path / "a"; d.mkdir(); np.savez(d / "X.npz", **area())
    dig = {"X": {f: e.digest(v) for f, v in area().items()}}
    ma = {"areas": ["X"], "hours": HOURS, "digests": dig}
    mb = {"areas": ["X"], "hours": HOURS[:2] + ["2024-04-01 03:00:00"], "digests": dig}
    assert e.compare(ma, d, ma, d) is None
    assert "the hours differ" in e.compare(ma, d, mb, d)


def test_compare_locates_a_difference_and_honours_the_tolerance(tmp_path):
    runs = {"a": area(), "b": area(shift=(0, 1))}
    for name, a in runs.items():
        (tmp_path / name).mkdir(); np.savez(tmp_path / name / "TEPCO.npz", **a)
    man = {k: {"areas": ["TEPCO"], "hours": HOURS, "digests": {"TEPCO": {f: e.digest(v) for f, v in a.items()}}}
           for k, a in runs.items()}
    assert e.compare(man["a"], tmp_path / "a", man["a"], tmp_path / "a") is None
    assert e.compare(man["a"], tmp_path / "a", man["b"], tmp_path / "b").startswith("TEPCO, station A, hour 2024-04-01 01:00:00: net")
    assert e.compare(man["a"], tmp_path / "a", man["b"], tmp_path / "b", tol=e.TOLERANCE) is None


def test_the_digest_moves_with_any_field_and_only_then():
    base = area()
    assert e.digest(base["net"]) == e.digest(area()["net"])
    assert e.digest(base["net"]) != e.digest(area(shift=(1, 2))["net"])
    assert e.digest(base["net"]) != e.digest(base["net"].astype(np.float32))
    assert e.digest(base["net"]) != e.digest(base["net"].reshape(3, 2))


def test_revisions_are_resolved_before_anything_runs():
    assert len(e.resolve("HEAD")) == 40
    with pytest.raises(e.CannotCompare):
        e.resolve("no-such-revision-iwa102")


def _real_engine():
    return (e.ROOT / e.ENGINE).read_text(encoding="utf-8")


def test_part_a_catches_the_perturbation_in_a_stand_in_around_the_real_return(tmp_path):
    # No database: the stand-in runs through the real --dump child and comparison.
    caught = e.stand_in_self_test(_real_engine(), tmp_path)
    assert [m for m, d in caught if d] == ["exact", f"within {e.TOLERANCE:g} MW (the proof)"]
    assert all("net" in d for _, d in caught)
    assert e.self_test_verdict(caught) == 0


def test_part_a_reports_a_nudge_that_moves_nothing_as_a_check_that_does_not_bite(tmp_path, monkeypatch):
    monkeypatch.setattr(e, "_NUDGE", "    net = net * 1.0   # moves nothing\n")
    with pytest.raises(e.CannotCompare, match="does not bite"):
        e.self_test_verdict(e.stand_in_self_test(_real_engine(), tmp_path))


def test_the_stand_in_copies_the_real_return_verbatim():
    src = _real_engine()
    (first, last), names = e.final_return(src)
    assert set(names) == e.RESULT_KEYS
    ret = "".join(src.splitlines(keepends=True)[first - 1:last])
    assert ret.rstrip("\n") + "\n" in e.stand_in_engine(src)


def test_a_return_the_stand_in_cannot_copy_is_refused():
    keys = ", ".join(f"{k}={k}" for k in sorted(e.RESULT_KEYS))
    assert set(e.final_return(f"def compute_region(U):\n    return dict({keys})\n")[1]) == e.RESULT_KEYS
    for bad, why in ((f"def compute_region(U):\n    return dict({keys.replace('net=net', 'net=net * 2')})\n", "expression"),
                     ("def compute_region(U):\n    return dict(net=net)\n", "update RESULT_KEYS"),
                     ("def compute_region(U):\n    return {}\n", "does not end in"),
                     ("def other(U):\n    return dict(net=net)\n", "no module-level compute_region")):
        with pytest.raises(e.CannotCompare, match=why):
            e.final_return(bad)


def test_the_nudge_must_land_just_before_the_final_return():
    src = _real_engine()
    out = e.check_perturbation(src)
    assert out.replace(e._NUDGE, "", 1) == src
    ret = "    return dict(stations=common, net=net, gross=gross, pv=PVmat, src=src,\n                R=R)\n"
    with pytest.raises(e.CannotCompare, match="just before"):     # the anchored return is not the last statement
        e.check_perturbation("def compute_region(U):\n    x = 1\n" + ret + "    x = 2\n")


def test_only_a_declared_absence_of_the_database_skips_part_b(monkeypatch):
    for container, dsn, skipped in ((e.NO_DATABASE, "", True), (e.NO_DATABASE, None, True), (e.NO_DATABASE, "host=x", False),
                                    ("pgdt-db", "", False), (None, None, False)):
        for name, value in (("DT_DB_CONTAINER", container), ("DT_DSN", dsn)):
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        assert e.no_database() is skipped, (container, dsn)


def test_the_self_test_without_a_database_runs_part_a_and_no_engine(monkeypatch, capsys):
    monkeypatch.setenv("DT_DB_CONTAINER", e.NO_DATABASE)
    monkeypatch.setenv("DT_DSN", "")
    monkeypatch.setattr(e, "dirty_watched", lambda: [])

    def export(_rev, into):
        (into / e.ENGINE).parent.mkdir(parents=True)
        (into / e.ENGINE).write_text(_real_engine(), encoding="utf-8")
    monkeypatch.setattr(e, "export", export)
    seen = []
    monkeypatch.setattr(e, "stand_in_self_test", lambda src, work: seen.append(src) or [("exact", "d"), ("within", "d")])
    monkeypatch.setattr(e, "run", _no_run)
    monkeypatch.setattr(sys, "argv", ["engine_equivalence.py", "--self-test"])
    assert e.main() == 0 and seen == [_real_engine()]
    assert "part b did not run" in capsys.readouterr().out
    monkeypatch.setattr(e, "stand_in_self_test", lambda src, work: [("exact", "d"), ("within", None)])
    assert e.main() == 2
    assert "does not bite" in capsys.readouterr().err


def test_the_perturbation_is_far_above_the_tolerance():
    # One part in a million on values of 100 MW is 1e-4 MW, far beyond 1e-9 MW.
    assert "1e-6" in e._NUDGE


@pytest.mark.parametrize("ret", [
    "    return dict(stations=common, net=net, gross=gross, pv=PVmat, src=src,\n                R=R)\n",
    "    return dict(\n        stations=common,\n        net=net,\n        gross=gross,\n        pv=PVmat,\n        src=src,\n        R=R,\n    )\n",
], ids=["one line", "one key a line"])
def test_the_perturbation_lands_once_just_before_the_return(ret):
    head = "def compute_region(U):\n    x = 1\n"
    out = e.perturb(head + ret)
    assert out.count(e._NUDGE) == 1 and out == head + e._NUDGE + ret


def test_the_perturbation_refuses_when_the_return_has_moved():
    with pytest.raises(e.CannotCompare):
        e.perturb("def compute_region(U):\n    return {}\n")
    # The first five keys out of their order is a moved return too.
    with pytest.raises(e.CannotCompare):
        e.perturb("def compute_region(U):\n    return dict(stations=common, gross=gross, net=net, pv=PVmat, src=src)\n")


def _result():
    import pandas as pd
    idx = pd.date_range("2024-04-01", periods=3, freq="h")
    return {"stations": ["A"], "net": np.ones((1, 3)), "gross": np.ones((1, 3)), "pv": np.zeros((1, 3)),
            "src": np.array(["z2"]), "covered": np.array([True, True, True]), "f_src": "own",
            "R": pd.DataFrame([[1.0]] * 3, index=idx, columns=["A"]),
            "cov": pd.DataFrame([[1.0]], index=["A"], columns=["hh"]), "lev": pd.Series([1.0], index=["A"])}


def test_a_new_or_missing_key_from_compute_region_cannot_be_compared():
    assert set(e.fields_of(_result())) == set(e.FIELDS)
    extra = {**_result(), "shadow_price": np.ones(3)}
    with pytest.raises(e.CannotCompare, match="shadow_price"):
        e.fields_of(extra)
    missing = _result(); del missing["lev"]
    with pytest.raises(e.CannotCompare, match="lev"):
        e.fields_of(missing)


def test_the_real_engine_returns_exactly_the_compared_keys():
    # Read from the engine's own final return, so a key added there fails this test too.
    import re
    src = (e.ROOT / e.ENGINE).read_text(encoding="utf-8")
    start = e._RETURN.search(src).start()
    call = src[start:src.index(")", start) + 1]
    assert set(re.findall(r"(\w+)=", call)) == e.RESULT_KEYS


def test_the_real_engine_has_exactly_one_anchor():
    src = (e.ROOT / e.ENGINE).read_text(encoding="utf-8")
    assert len(e._RETURN.findall(src)) == 1
