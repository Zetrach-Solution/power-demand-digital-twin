"""IWA-109: the canonical roster build (canonical.haihen_roster) must not touch the
database unless asked to, and its tie rules must hold.

Before the change, build_canonical_roster.py ran at import and rewrote
canonical.haihen_roster, the register's source documents, correction_log and TEPCO rows of
lab_data.substation_master. The database client is replaced by one that fails if it
is called, so these tests need no database."""
import importlib
import sys

import pytest

import dt.db
import dt.db.client


def _refuse_db(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the database was called")

    monkeypatch.setattr(dt.db.client, "psql", refuse)
    monkeypatch.setattr(dt.db, "psql", refuse)


def _module():
    from dt.foundation import build_canonical_roster as m
    return m


def _row(m, **kw):
    r = {c: "" for c in m.COLS}
    r.update(utility="KANSAI", official_code="K-1", name="試験変電所", name_norm="試験", roster_no=1, national_id=60001)  # cjk-ok: data
    r.update(kw)
    return tuple(r[c] for c in m.COLS)


def test_importing_the_build_sends_nothing(monkeypatch):
    _refuse_db(monkeypatch)
    sys.modules.pop("dt.foundation.build_canonical_roster", None)
    m = importlib.import_module("dt.foundation.build_canonical_roster")
    assert callable(m.main)
    assert m.LIVE is False


def test_live_target_needs_the_write_flag(monkeypatch):
    import pathlib
    import runpy

    _refuse_db(monkeypatch)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    script = pathlib.Path(dt.db.__file__).resolve().parents[1] / "foundation" / "build_canonical_roster.py"
    monkeypatch.setattr(sys, "argv", [str(script), "--target", "live"])
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(script), run_name="__main__")
    assert "ALLOW_DB_WRITE=1" in str(e.value.code)


def test_dry_run_touches_only_the_file(monkeypatch, tmp_path):
    m = _module()
    _refuse_db(monkeypatch)
    out = tmp_path / "roster.tsv"
    monkeypatch.setattr(m, "LIVE", False)
    monkeypatch.setattr(m, "OUT", str(out))
    monkeypatch.setattr(m, "SKIPPED", [])
    stmt = "INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES ('a','b','c','" + "x" * 200 + "')"
    assert m.write(stmt) == []
    m.copy_rows([_row(m)])
    assert m.SKIPPED == [stmt]                      # held in full, not cut short
    lines = [l for l in out.read_text(encoding="utf-8").splitlines() if l]
    assert len(lines) == 1 and lines[0].split("\t")[:2] == ["KANSAI", "K-1"]


def test_live_write_needs_the_flag_where_it_happens(monkeypatch, tmp_path):
    m = _module()
    _refuse_db(monkeypatch)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(m, "LIVE", True)            # an importer setting LIVE by hand
    with pytest.raises(SystemExit):
        m.write("DELETE FROM lab_data.substation_master WHERE false")
    with pytest.raises(SystemExit):
        m.copy_rows([_row(m)])


def test_live_load_is_one_transaction(monkeypatch):
    import subprocess

    m = _module()
    sent = []

    def fake(args, options=None, strict=False, **run):
        sent.append((list(args), run.get("input")))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(dt.db.client, "psql", fake)
    monkeypatch.setattr(dt.db, "psql", fake)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(m, "LIVE", True)
    m.copy_rows([_row(m)])
    assert len(sent) == 1                           # one call: one transaction
    args, script = sent[0]
    assert "ON_ERROR_STOP=1" in args
    text = script.decode("utf-8")
    order = [text.index(s) for s in ("BEGIN;", "DELETE FROM canonical.haihen_roster",
                                     "COPY canonical.haihen_roster(", "\\.\n", "COMMIT;")]
    assert order == sorted(order)


def _first_by_name(rows):
    first = {}
    for sid, name, _lon, _lat in ((r[0], r[1], r[2], r[3]) for r in rows):
        first.setdefault(name, sid)
    return first


def test_master_tie_keeps_the_held_station_else_the_lowest():
    m = _module()
    rows = [("0400", "青森", "1", "1", 1), ("0393", "青森", "2", "2", 1),       # two intermediate entries; cjk-ok: data
            ("0600", "弘前", "5", "5", 1), ("0501", "弘前", "4", "4", 0),       # distribution beats intermediate; cjk-ok: data
            ("0500", "弘前", "3", "3", 0)]  # cjk-ok: data
    held = _first_by_name(m.order_master(rows, "TOHOKU", {("TOHOKU", "0400")}))
    assert held["青森"] == "0400"            # the legacy_sid in the canonical roster keeps the tie; cjk-ok: data
    assert held["弘前"] == "0500"            # none held: distribution first, then the lowest; cjk-ok: data
    empty = _first_by_name(m.order_master(rows, "TOHOKU", set()))
    assert empty["青森"] == "0393"           # an empty canonical roster falls back to the lowest id; cjk-ok: data
    other_area = _first_by_name(m.order_master(rows, "TOHOKU", {("KYUSHU", "0400")}))
    assert other_area["青森"] == "0393"      # a legacy_sid held in another area does not count; cjk-ok: data


def test_code_keeps_the_held_one_else_the_smallest():
    m = _module()
    codes = ["19-27(1)", "19-27(2)", "離島-28"]  # cjk-ok: data
    assert m.choose_code("KYUSHU", codes, {("KYUSHU", "離島-28")}) == "離島-28"  # cjk-ok: data
    assert m.choose_code("KYUSHU", codes, set()) == "19-27(1)"
    assert m.choose_code("KYUSHU", codes, {("KYUSHU", "19-27(1)"), ("KYUSHU", "離島-28")}) == "19-27(1)"  # cjk-ok: data
    assert m.choose_code("TOHOKU", ["", None], set()) is None
