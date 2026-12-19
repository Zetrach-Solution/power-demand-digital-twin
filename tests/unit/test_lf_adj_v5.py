"""The consistency check of the frozen lf_adj (IWA-119 row 2). No database.

It pins the two results the check reports, and that the check can fail: a plausible error
in the formula must push an area outside its bound."""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "dt" / "training" / "lf_adj_v5.py"
FILE = ROOT / "artifacts" / "out" / "national_verdict_v5.csv"


def _module():
    spec = importlib.util.spec_from_file_location("lf_adj_v5", SRC)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)          # importing runs no check and writes nothing
    return m


def _rows(m):
    return m.load(FILE.read_bytes())


def test_the_recorded_formula_is_consistent_but_not_exact():
    m = _module()
    results = m.rebuild(_rows(m))
    exact, inside = m.verdict(results)
    assert (exact, inside) == (9, 10)
    assert [r["u"] for r in results if not r["exact"]] == ["HOKKAIDO"]      # the rounding-boundary case
    hk = next(r for r in results if r["u"] == "HOKKAIDO")
    assert abs(hk["boundary"] - 0.3405) < 1e-12 and abs(hk["to_boundary"] - 0.0002) < 0.00001
    # inside its bound only because of the anchor's own rounding
    assert hk["bound"] - hk["anchor_term"] < hk["diff"] <= hk["bound"]


def test_the_bound_comes_from_the_recorded_precision():
    m = _module()
    assert m.half_unit(["0.126", "0.09"]) == 0.0005
    assert m.half_unit(["319.3", "224"]) == 0.05
    rows = _rows(m)
    assert max(r["bound"] for r in m.rebuild(rows)) < 0.0011


def test_a_plausible_error_in_the_formula_fails_the_check():
    """A 4% error in the household coefficient must put an area outside its bound."""
    m = _module()
    wrong = dict(m.RECORDED, hh=m.RECORDED["hh"] * 0.96)
    _, inside = m.verdict(m.rebuild(_rows(m), wrong))
    assert inside < 10


def test_main_exits_0_when_consistent_and_1_when_not(monkeypatch, capsys):
    """The exit status is the check's verdict: 0 for the recorded formula, 1 when a 4% error
    in the household coefficient puts an area outside its bound."""
    m = _module()
    assert m.main() == 0
    out = capsys.readouterr().out
    assert "HOKKAIDO" in out and "The smallest change in each coefficient" in out
    monkeypatch.setattr(m, "RECORDED", dict(m.RECORDED, hh=m.RECORDED["hh"] * 0.96))
    assert m.main() == 1
    out = capsys.readouterr().out
    assert "NOT consistent" in out and "OUTSIDE its bound" in out
    # the sensitivity table means nothing once areas are outside their bound
    assert "The smallest change in each coefficient" not in out and "Sensitivity table not printed" in out
    # An area outside its bound is never described as inside it (review of Zetrach-Solution/power-grid-dt-history#66).
    for line in out.splitlines():
        if "OUTSIDE its bound" in line:
            assert "inside its bound" not in line, line


def test_the_script_never_writes_and_reads_no_examiner_statistic():
    txt = SRC.read_text(encoding="utf-8")
    for forbidden in ("to_csv", "write_text", "write_bytes", "open(", "area_demand_by_voltage", "qdf(", "psql"):
        assert forbidden not in txt, forbidden
    assert 'NATIONAL_VERDICT_V5 = pathlib.Path(ROOT) / "artifacts" / "out" / "national_verdict_v5.csv"' in txt
