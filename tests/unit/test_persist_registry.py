"""Persist's tracked runs, target and record rules (IWA-79; decision 0082 point 2, #1241). No database and no MLflow: a fake database
records every statement and a fake run every step, so the tests check what persist would send, in what order."""
import ast
import contextlib
import importlib.util
import pathlib
import re
import types

import numpy as np
import pandas as pd
import pytest

from dt.db import bind

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "pipelines" / "persist_stage2_fy2024.py"
# The write pattern of contract C23, so "writes" here means what the contract means.
WRITE = re.compile(r"(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|COPY|CREATE\s+(?:TABLE|VIEW|MATERIALIZED\s+VIEW)"
                   r"|TRUNCATE|DROP\s+TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]+)\.([a-z_0-9]+)", re.I)


def _load():
    spec = importlib.util.spec_from_file_location("persist_stage2_fy2024", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def persist():
    return _load()


@pytest.fixture(autouse=True)
def _tracking_server(monkeypatch):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "sqlite:///never-opened.db")  # the fake run below never opens it


class FakeDB:
    """Records statements in order. Answers the few questions persist asks."""

    def __init__(self, idx_len, stations=2):
        self.log, self.calls, self.stdin, self.expected = [], [], [], str(stations * idx_len)

    def psql(self, args, input=None, **kw):
        """Logs each -c command in order; `calls` keeps each call's arguments whole, and
        `stdin` what each call was fed on stdin."""
        self.calls.append(list(args))
        fh = kw.get("stdin")
        self.stdin.append(fh.read() if fh is not None else None)
        commands = [args[i + 1] for i, a in enumerate(args) if a == "-c" and i + 1 < len(args)]
        for c in commands or ["<script on stdin>"]:
            self.log.append(("SQL", c))
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    def text(self, sql, params=None):
        sql = sql if params is None else bind(sql, params)     # as dt.db binds: the statement the server receives
        if "current_user" in sql:
            return "pgdt_estimation"
        if "count(*)" in sql:
            return self.expected
        if "information_schema.columns" in sql:
            return "run_id text, utility text"      # the same shape for both tables
        return ""                                    # no champion

    def copy_from_csv(self, table_and_columns, path):
        self.log.append(("COPY", table_and_columns))

    def describe(self):
        return {"route": "fake"}

    def writes(self):
        out = []
        for kind, s in self.log:
            text = f"COPY {s}" if kind == "COPY" else s
            out += [f"{a}.{b}".lower() for a, b in WRITE.findall(text)]
        return out


def _row_write(entry):
    """A logged step that deletes or loads estimate rows."""
    kind, s = entry
    return kind == "COPY" or s.startswith("DELETE") or s.lower().startswith("\\copy")


def _compute(idx_len):
    def compute(u, blend=True):
        ones = np.ones((2, idx_len))
        return dict(stations=np.array(["a", "b"]), net=ones, gross=ones, pv=ones * 0,
                    src=np.array(["z1", "z2"]), f_src="test")
    return compute


class FakeRun:
    """dt/registry/tracking.py EstimateRun's surface: the KPIs copied, then ready() before the first write."""

    def __init__(self, db, name, refuse):
        self.db, self.name, self.refuse = db, name, refuse

    def log_kpis_from(self, run_id):
        self.db.log.append(("KPIS", run_id))

    def ready(self):
        if self.refuse:
            from dt.registry.tracking import MissingField
            raise MissingField(f"run {self.name} cannot record: KPIs")
        self.db.log.append(("READY", self.name))
        return f"mlflow-{self.name}"


def _track(db, refuse_on=None):
    @contextlib.contextmanager
    def track(*, engine, run_name, params, inputs, context, derived):
        db.log.append(("RUN", run_name))
        db.opened.append(dict(engine=engine, params=params, inputs=inputs, derived=derived))
        yield FakeRun(db, run_name, run_name.endswith(refuse_on or "\0"))
    db.opened = []
    return track


def _run(persist, areas, db, compute=None, refuse_on=None, context=None):
    from dt.registry import tracking
    return persist.main(areas, db=db, compute=compute or _compute(len(persist.IDX)), track=_track(db, refuse_on),
                        inputs=[tracking.Input("artifacts/x.csv", "sha256:" + "ab" * 32, "artifacts/x.csv")],
                        context=context or tracking.Context(git_sha="c" * 40), kpi_run_id="baseline-run")


def test_params_come_from_config_and_carry_no_typed_numbers(persist):
    from dt import config
    p = persist.build_params("OKINAWA", persist.TRIAL_TABLE)
    assert p["z1_gate"] == list(config.model("v6_5")["level"]["z1_gate"])
    assert p["engine"] == persist.ENGINE_ID and "metrics" not in p
    # A number standing on its own: 0.406, .406, 13.7%, 150. Digits inside a name (fy2024,
    # v6_5) are not numbers someone typed.
    typed = re.compile(r"(?<![\w.])\.?\d+(?:\.\d+)?%?")
    assert all(typed.search(s) for s in ("LF 0.406", "LF .406", "13.7% phantom", "cap > 150"))
    assert not typed.search("public_data.pv_curtailment_fy2024, model v6_5")
    for k in ("level", "shape", "pv", "inputs_not_read"):
        assert not typed.search(p[k]), f"{k} carries a typed number: {p[k]!r}"
    assert "lab_data.pv_regional_gen" in p["pv"] and "pv1" not in p["pv"]


def test_target_rules(persist, monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit):
        persist.target_for(persist.DEFAULT_PREFIX)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert persist.target_for(persist.DEFAULT_PREFIX) == (persist.PUBLISHED_TABLE, True)
    assert persist.target_for("trial_0911_") == ("exp_estimation.estimated_demand", False)
    with pytest.raises(SystemExit):
        persist.target_for("stage2_pvaware_trial_")
    assert persist.ordered(["OKINAWA", "TEPCO"]) == ["TEPCO", "OKINAWA"]
    with pytest.raises(SystemExit):
        persist.ordered(["ATLANTIS"])


def test_a_trial_run_is_ready_before_its_rows_and_writes_only_the_experiment_schema(persist, monkeypatch):
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    db = FakeDB(len(persist.IDX))
    _run(persist, ["OKINAWA", "HOKURIKU"], db)
    kinds = [k for k, _ in db.log]
    first_ready = kinds.index("READY")
    first_row_write = next(i for i, e in enumerate(db.log) if _row_write(e))
    assert kinds.count("RUN") == 2 and kinds.count("KPIS") == 2 and first_ready < first_row_write
    assert set(db.writes()) == {"exp_estimation.estimated_demand"}
    opened = db.opened[0]
    assert opened["engine"] == persist.ENGINE_NAME and set(opened["derived"]) == {"LF_REAL", "PLOAD_SCALE"}


def test_a_run_that_cannot_record_a_field_writes_nothing_of_its_area(persist, monkeypatch):
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    db = FakeDB(len(persist.IDX))
    from dt.registry.tracking import MissingField
    with pytest.raises(MissingField):
        _run(persist, ["TEPCO", "OKINAWA"], db, refuse_on="okinawa")
    deletes = [s for k, s in db.log if k == "SQL" and s.startswith("DELETE")]
    assert len(deletes) == 1 and "'TEPCO'" in deletes[0]        # the area before it was written; OKINAWA was not


def test_a_missing_field_known_at_the_start_stops_before_anything_is_computed(persist, monkeypatch):
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    db = FakeDB(len(persist.IDX))
    from dt.registry import tracking
    computed = []

    def compute(u, blend=True):
        computed.append(u)
        return _compute(len(persist.IDX))(u, blend)
    with pytest.raises(tracking.MissingField, match="git sha"):
        _run(persist, ["TEPCO", "OKINAWA"], db, compute=compute, context=tracking.Context(git_sha=None))
    assert computed == [] and not any(k == "RUN" for k, _ in db.log) and not any(_row_write(e) for e in db.log)


def test_published_rerun_retires_the_old_metrics(persist):
    row = dict(run_id="stage2_pvaware_fy2024_tepco", utility="TEPCO", z1=1, f_src="test", record=dict(fiscal_year=2024, stations=1, rows=1, by_src={"z1": [["TEPCO", "a"]]}))
    sql = persist.slot_sql(row, "mlflow-run", persist.build_params("TEPCO", persist.PUBLISHED_TABLE), "abcdef1234")
    assert "mlflow_run_id = EXCLUDED.mlflow_run_id" in sql and "'mlflow-run')" in sql
    # A new record starts with empty metrics; a re-run moves the existing ones under
    # 'superseded' and never copies metrics in from the insert.
    assert "'{}'::jsonb, 'fullyear'" in sql
    assert re.search(r"metrics = CASE WHEN lab_data\.estimation_run\.metrics = '\{\}'::jsonb", sql)
    assert "jsonb_build_object('superseded', lab_data.estimation_run.metrics" in sql
    assert "EXCLUDED.metrics" not in sql
    assert "current_user" in sql and "'abcdef1'" in sql


def test_summary_keeps_the_areas_not_rerun(persist, tmp_path, monkeypatch):
    f = tmp_path / "summary.csv"
    pd.DataFrame([dict(utility=u, stations=1, rows=1, z1=0, net_mw=1, gross_mw=1, pv_mw=0, f_src="old")
                  for u in ("KANSAI", "TEPCO")]).to_csv(f, index=False, encoding="utf-8-sig")
    monkeypatch.setattr(persist, "SUMMARY", f)
    persist.write_summary([dict(utility="KANSAI", run_id="x", stations=2, rows=2, z1=1, net_mw=2,
                                gross_mw=2, pv_mw=0, f_src="new")], True, tmp_path)
    out = pd.read_csv(f, encoding="utf-8-sig")
    assert list(out.utility) == ["TEPCO", "KANSAI"]
    assert out.set_index("utility").at["KANSAI", "f_src"] == "new"
    assert out.set_index("utility").at["TEPCO", "f_src"] == "old"


def test_every_written_table_is_spelled_out_for_c23():
    txt = SRC.read_text(encoding="utf-8")
    found = {f"{a}.{b}".lower() for a, b in WRITE.findall(txt)}
    assert {"lab_data.estimated_demand", "lab_data.estimation_run",
            "exp_estimation.estimated_demand"} <= found


def test_persist_no_longer_reads_the_stale_monthly_file():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not any("stage2_monthly_blind" in c for c in consts)


def test_published_run_writes_only_the_published_tables_and_the_record_last(persist, monkeypatch, tmp_path):
    """The published branch (review S5 of Zetrach-Solution/power-grid-dt-history#27): with ALLOW_DB_WRITE=1 and the default
    prefix, persist writes lab_data.estimated_demand and lab_data.estimation_run and
    nothing else. The run is ready before any row write, and each area's run record
    comes after that area's rows."""
    monkeypatch.delenv("DT_RUN_PREFIX", raising=False)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(persist, "SUMMARY", tmp_path / "summary.csv")
    db = FakeDB(len(persist.IDX))
    _run(persist, ["OKINAWA"], db)
    assert set(db.writes()) == {"lab_data.estimated_demand", "lab_data.estimation_run"}
    copy = next(i for i, (k, s) in enumerate(db.log) if s.lower().startswith("\\copy"))
    record = next(i for i, (k, s) in enumerate(db.log) if k == "SQL" and "lab_data.estimation_run" in s)
    ready = next(i for i, (k, _) in enumerate(db.log) if k == "READY")
    assert ready < copy < record
    assert "'mlflow-stage2_pvaware_fy2024_okinawa')" in db.log[record][1]       # the record carries its MLflow run
    assert (tmp_path / "summary.csv").exists()
    # no DDL (#807): the published table is Flyway's, and pgdt_engine creates nothing; migrate_008 used to be run here as a script on stdin
    assert not [s for k, s in db.log if k == "SQL" and (s == "<script on stdin>" or re.search(r"\b(CREATE|ALTER|COMMENT)\b", s))]


def test_the_replace_is_one_transaction(persist, monkeypatch):
    """Review S3 of Zetrach-Solution/power-grid-dt-history#27: the DELETE and the load go to psql in one call, under -1 and
    ON_ERROR_STOP, the load reading the CSV from psql's stdin. A failed load then leaves
    the previous rows in place. The separate, self-committing load is gone."""
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    db = FakeDB(len(persist.IDX))
    _run(persist, ["OKINAWA"], db)
    replace = [a for a in db.calls if any(str(x).startswith("DELETE") for x in a)]
    assert len(replace) == 1
    a = replace[0]
    assert "-1" in a and "ON_ERROR_STOP=1" in a
    commands = [a[i + 1] for i, x in enumerate(a) if x == "-c"]
    assert commands[0].startswith("DELETE FROM exp_estimation.estimated_demand WHERE")
    assert commands[1].startswith("\\copy exp_estimation.estimated_demand(") and "FROM pstdin" in commands[1]
    # IWA-131: the row count is checked inside the transaction; a trial writes no run record
    assert len(commands) == 3 and commands[2].startswith("DO $$") and "RAISE EXCEPTION" in commands[2]
    assert not any(k == "COPY" for k, _ in db.log)
    # the CSV really goes to psql on stdin: one line per station-hour
    csv_in = db.stdin[db.calls.index(a)]
    assert csv_in is not None and len(csv_in.splitlines()) == 2 * len(persist.IDX)


def test_the_published_record_shares_the_rows_transaction(persist, monkeypatch, tmp_path):
    """IWA-131: for a published run the DELETE, the load, the count check and the run record
    go to psql in one -1 call, the record last, so a failed record rolls the rows back. Every
    command stays ASCII even when the record carries Japanese text: on the DSN route dt/db
    checks only the first -c for non-ASCII text, so a later one would go out in cp932."""
    monkeypatch.delenv("DT_RUN_PREFIX", raising=False)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(persist, "SUMMARY", tmp_path / "summary.csv")
    db = FakeDB(len(persist.IDX))
    def compute(u, blend=True):
        out = _compute(len(persist.IDX))(u, blend)
        out["f_src"] = "自区域(43局·覆蓋100%)"  # cjk-ok: data
        return out
    _run(persist, ["OKINAWA"], db, compute=compute)
    replace = [a for a in db.calls if any(str(x).startswith("DELETE") for x in a)]
    assert len(replace) == 1
    a = replace[0]
    assert "-1" in a and "ON_ERROR_STOP=1" in a
    commands = [a[i + 1] for i, x in enumerate(a) if x == "-c"]
    assert [c.split()[0] for c in commands] == ["DELETE", "\\copy", "DO", "INSERT"]
    assert "lab_data.estimation_run" in commands[3]
    assert all(c.isascii() for c in commands), [c for c in commands if not c.isascii()]
    # no separate statement writes the record any more
    assert sum("lab_data.estimation_run" in s for _, s in db.log) == 1


def test_the_record_params_round_trip_through_the_ascii_literal(persist):
    """Review S2 of Zetrach-Solution/power-grid-dt-history#68: the params literal decodes to exactly the slot, for text with
    Japanese, a quote, a double quote and a backslash. isascii() alone would also pass on
    JSON escaped twice."""
    import json
    tricky = "自区域(43局) it's \"quoted\" back\\slash"  # cjk-ok: data
    row = dict(run_id="stage2_pvaware_fy2024_tepco", utility="TEPCO", z1=1, f_src=tricky, record=dict(fiscal_year=2024, stations=1, rows=1, by_src={}))
    params = persist.build_params("TEPCO", persist.PUBLISHED_TABLE)
    sql = persist.slot_sql(row, "mlflow-run", params, "abcdef1234")
    assert sql.isascii()
    # The JSON holds backslashes (its \uXXXX escapes), so the bound literal is an E'' string with each backslash doubled (#345 slice 2):
    # other text than the hand-quoted '...' it replaced, the same value.
    m = re.search(r"( E)?'((?:[^']|'')*)'::jsonb", sql)
    assert m.group(1) == " E"
    literal = m.group(2).replace("''", "'").replace("\\\\", "\\")
    back = json.loads(literal)
    assert back["sector_curve_source"] == tricky
    assert back == json.loads(json.dumps({**params, "z1_stations": 1,
                                          "sector_curve_source": tricky}, default=str))


def test_a_failed_area_stops_the_run(persist, monkeypatch):
    """Review S3 of Zetrach-Solution/power-grid-dt-history#68: when the first area's transaction fails, no call is made for the
    second; the first area's MLflow run ends FAILED with the block."""
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    class Failing(FakeDB):
        def psql(self, args, input=None, **kw):
            out = super().psql(args, input=input, **kw)
            if any(str(x).startswith("DELETE") for x in args):
                raise SystemExit("[db] psql failed (exit 3): simulated")
            return out
    db = Failing(len(persist.IDX))
    first, second = persist.ordered(["OKINAWA", "HOKURIKU"])
    with pytest.raises(SystemExit):
        _run(persist, [first, second], db)
    replaces = [a for a in db.calls if any(str(x).startswith("DELETE") for x in a)]
    assert len(replaces) == 1 and first.lower() in " ".join(replaces[0])
    assert [n for k, n in db.log if k == "RUN"] == [f"trial_test_{first.lower()}"]


def test_a_trial_table_of_another_shape_is_refused(persist):
    """The shape-drift refusal (review S5 of Zetrach-Solution/power-grid-dt-history#27): an exp_estimation table whose columns
    no longer match the published table stops the run before any row is written."""
    class Drifted(FakeDB):
        def text(self, sql, params=None):
            sql = sql if params is None else bind(sql, params)
            if "information_schema.columns" in sql and "'exp_estimation'" in sql:
                return "run_id text"
            return super().text(sql)
    db = Drifted(len(persist.IDX))
    with pytest.raises(SystemExit):
        persist.prepare_trial_table(db)
    assert not any(_row_write(e) for e in db.log)


def _scratch_dirs():
    import tempfile
    return sorted(pathlib.Path(tempfile.tempdir).glob("persist_stage2_*"))      # the per-test temp dir (conftest)


def test_a_trial_run_leaves_no_scratch_directory_behind(persist, monkeypatch, capsys):
    """Each run used to leave a persist_stage2_* directory in the temp directory (52 from one reviewer)."""
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    assert _scratch_dirs() == []
    db = FakeDB(len(persist.IDX))
    _run(persist, ["OKINAWA"], db)
    assert _scratch_dirs() == []
    out = capsys.readouterr().out
    assert "[trial summary] (not kept)" in out and "printed above, not kept" in out   # the summary is shown, not filed


def test_a_run_that_fails_leaves_no_scratch_directory_behind(persist, monkeypatch):
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")

    class Failing(FakeDB):
        def psql(self, args, input=None, **kw):
            out = super().psql(args, input=input, **kw)
            if any(str(x).startswith("DELETE") for x in args):
                raise SystemExit("[db] psql failed (exit 3): simulated")
            return out
    db = Failing(len(persist.IDX))
    with pytest.raises(SystemExit):
        _run(persist, ["OKINAWA"], db)
    assert _scratch_dirs() == []


def test_two_runs_at_once_get_different_scratch_directories(persist, monkeypatch):
    seen = []
    real = persist._main

    def spy(argv, db, compute, track, scratch, *rest):
        seen.append(scratch)
        return real(argv, db, compute, track, scratch, *rest)
    monkeypatch.setattr(persist, "_main", spy)
    monkeypatch.setenv("DT_RUN_PREFIX", "trial_test_")
    for _ in range(2):
        db = FakeDB(len(persist.IDX))
        _run(persist, ["OKINAWA"], db)
    assert len(set(seen)) == 2 and all(not d.exists() for d in seen)
