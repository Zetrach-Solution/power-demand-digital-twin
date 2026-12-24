"""The seal of a publication run (dt/core/seal.py, db/pub/seal_run.py, dt/api/store.py): an unsealed run is invisible to every route; the seal is written only from the
Validator's acceptance file, which must cover every table of fill 1; and no loader writes into a sealed run. No database: psql is faked."""
import hashlib
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import hash_fill1  # noqa: E402
import seal_run  # noqa: E402
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core import seal  # noqa: E402
from dt.db import bind  # noqa: E402

RUN = "r1"


def good(**over):
    return {"run_id": RUN, "stage": "C", "result": "pass", "tables": list(seal.FILL_1_TABLES), "go": "Lead's GO, 2026-10-24"} | over


# ---- the acceptance file --------------------------------------------------------------------------------------------------------------------------------
def test_a_complete_passing_acceptance_for_this_run_has_no_problem():
    assert seal.check_acceptance(good(), RUN) == []


@pytest.mark.parametrize("doc, message", [
    (good(result="fail"), "not 'pass'"),
    (good(result="PASS"), "not 'pass'"),
    (good(run_id="r2"), "is for run 'r2'"),
    (good(stage="D"), "not one of"),
    (good(stage=None), "not one of"),
    (good(go=""), "where the Lead's GO"),
    (good(go="  "), "where the Lead's GO"),
    (good(tables=[]), "does not cover every table of fill 1"),
    (good(tables="all"), "list of schema.table names"),
    (good(tables=["drop table x"]), "list of schema.table names"),
    ({k: v for k, v in good().items() if k != "go"}, "must hold exactly"),
    (good() | {"extra": 1}, "must hold exactly"),
    ([], "not a JSON object"),
])
def test_an_acceptance_that_is_not_a_pass_for_this_run_covering_fill_1_is_refused(doc, message):
    assert any(message in p for p in seal.check_acceptance(doc, RUN)), seal.check_acceptance(doc, RUN)


@pytest.mark.parametrize("table", seal.FILL_1_TABLES)
def test_every_table_of_fill_1_is_required_and_product_copy_is_among_them(table):
    assert any(table in p for p in seal.check_acceptance(good(tables=[t for t in seal.FILL_1_TABLES if t != table]), RUN))
    assert "pub.product_copy" in seal.FILL_1_TABLES


def test_the_floor_is_a_list_in_code_and_the_two_tables_outside_fill_1_are_not_on_it():
    assert "pub.area_series" not in seal.FILL_1_TABLES and "metadata.metric_catalogue" not in seal.FILL_1_TABLES
    assert len(set(seal.FILL_1_TABLES)) == len(seal.FILL_1_TABLES)
    assert not any("tables" in a.dest for a in _parser_actions())                    # the script takes the list from seal, never from its caller


def _parser_actions():
    import argparse
    captured = []
    real = argparse.ArgumentParser.parse_args

    def spy(self, *a, **k):
        captured.extend(self._actions)
        raise SystemExit(0)
    argparse.ArgumentParser.parse_args = spy
    try:
        try:
            seal_run.main(["--run-id", "x"])
        except SystemExit:
            pass
    finally:
        argparse.ArgumentParser.parse_args = real
    return captured


# ---- the store: an unsealed run is invisible --------------------------------------------------------------------------------------------------------------
def test_the_store_resolves_only_sealed_runs_with_one_definition_that_names_the_run():
    for sql in (pubstore.LATEST_RUN, pubstore.KNOWN_RUN):
        assert "JOIN metadata.build_definition d ON d.run_id = i.run_id" in sql and f"d.name = '{seal.SEAL_NAME}'" in sql and "d.value = i.run_id" in sql
    assert pubstore.LATEST_RUN in pubstore.VERSION and "WHERE run_id = (" in pubstore.VERSION
    assert pubstore.SEAL_NAME == seal.SEAL_NAME == "run_sealed"


class NoRun:
    """A database whose only run is unsealed: the three resolving queries find nothing, and any other statement is a failure of the test."""

    def __init__(self):
        self.calls = []

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql in (pubstore.LATEST_RUN, pubstore.KNOWN_RUN, pubstore.VERSION):
            return []
        raise AssertionError(f"an unsealed run reached a data query: {sql}")


ROUTES = [("/v1/version", ""), ("/v1/stations", "q=a"), ("/v1/stations/A/1/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse"),
          ("/v1/service-areas", ""), ("/v1/service-areas/abc", ""), ("/v1/areas/frame", "hour=0&variable=net"), ("/v1/aggregate", "variable=net"),
          ("/v1/station-statistics", "variable=net&stat=max")]


@pytest.mark.parametrize("audience", ["partner", "internal"])
def test_an_unsealed_run_answers_every_route_as_no_run_at_all_and_no_data_query_is_made(audience):
    db = NoRun()
    app = api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)
    seen = {path: call(app, path, audience=audience, query=q) for path, q in ROUTES}
    version = json.loads(seen["/v1/version"]["body"])
    assert version == ({"buildId": None, "contractVersion": "0.4.1"} if audience == "internal" else {"contractVersion": "0.4.1"}), "a member's version holds no build id, whatever the run"
    for path, _ in ROUTES[1:]:
        assert seen[path]["status"] == 404 or (path == "/v1/stations" and seen[path]["status"] == 404), (path, seen[path])
    assert all(sql in (pubstore.LATEST_RUN, pubstore.KNOWN_RUN, pubstore.VERSION) for _, sql in db.calls)


# ---- the script -----------------------------------------------------------------------------------------------------------------------------------------
class Db:
    """psql for the seal script: tracks the seal row and answers the counts; records what was written."""

    def __init__(self, sealed=False, build=True, empty=(), unresolvable=False, no_definitions=(), history=0):
        self.sealed, self.build, self.empty, self.unresolvable, self.history = sealed, build, set(empty), unresolvable, history
        self.no_definitions = set(no_definitions)                 # which of the API's required definitions the run lacks
        self.writes, self.calls, self.scripts = [], [], []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                 # as apply_pub.psql binds: the statements below are the text the server receives
        self.calls.append(sql)
        if sql is None:                                                    # a script on stdin: one transaction
            text = data.decode("utf-8")
            assert text.startswith("BEGIN;\n") and text.endswith("COMMIT;\n"), text
            self.scripts.append(text)
            if "DELETE FROM metadata.build_definition" in text:
                self.sealed = False
            if "'run_sealed'" in text and "DELETE" not in text:
                self.sealed = True
            self.history += text.count("seal_history_")
            return ""
        if sql.startswith("SELECT count(*) FROM metadata.build_definition") and "seal\\_history\\_" in sql:
            return f"{self.history}\n"
        if sql.startswith("INSERT INTO metadata.build_definition"):
            self.writes.append(sql)
            self.sealed = True
            return ""
        if sql.startswith("DELETE FROM metadata.build_definition"):
            self.writes.append(sql)
            self.sealed = False
            return ""
        if f"name = '{seal.SEAL_NAME}'" in sql and sql.startswith("SELECT count(*)"):
            return "1\n" if self.sealed else "0\n"
        if sql.startswith("SELECT i.run_id FROM metadata.build_info i"):
            return f"{RUN}\n" if self.sealed and not self.unresolvable else ""
        if sql.startswith("SELECT name FROM metadata.build_definition"):
            return "".join(n + "\n" for n in seal_run.REQUIRED_DEFINITIONS if n not in self.no_definitions)
        if sql == f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{RUN}'":
            return "1\n" if self.build else "0\n"
        for table in seal.FILL_1_TABLES:
            if sql == f"SELECT count(*) FROM {table} WHERE run_id = '{RUN}'":
                return "0\n" if table in self.empty else "5\n"
        raise AssertionError(sql)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)

    def put(doc, db):
        monkeypatch.setattr(apply_pub, "psql", db)
        path = tmp_path / "acceptance.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return str(path)
    return put


def test_a_dry_run_checks_everything_and_writes_nothing(env, capsys):
    db = Db()
    assert seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db)]) == 0
    assert db.writes == [] and "would be sealed" in capsys.readouterr().out


def test_apply_writes_one_seal_row_naming_the_run_and_checks_the_api_would_resolve_it(env, capsys):
    db = Db()
    assert seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db), "--apply"]) == 0
    assert db.writes == [f"INSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES ('{RUN}', 'run_sealed', '{RUN}', NULL)"]
    assert "the API now serves it" in capsys.readouterr().out


def test_a_seal_the_api_cannot_resolve_is_reported_as_committed_with_the_way_back(env):
    with pytest.raises(SystemExit, match="COMMITTED, but run r1 does not read back .* --rollback"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), Db(unresolvable=True)), "--apply"])


@pytest.mark.parametrize("doc", [good(result="fail"), good(stage="X"), good(run_id="r2"), good(go=""), good(tables=[t for t in seal.FILL_1_TABLES if t != "pub.product_copy"])])
def test_sealing_early_or_without_a_passing_complete_acceptance_writes_nothing(env, doc):
    db = Db()
    with pytest.raises(SystemExit, match="not sealed. The acceptance file is refused"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(doc, db), "--apply"])
    assert db.writes == [] and db.calls == []


def test_an_acceptance_that_claims_every_table_does_not_seal_a_run_whose_tables_are_empty(env):
    db = Db(empty=("pub.product_copy",))
    with pytest.raises(SystemExit, match="holds no rows of run r1 in .*pub.product_copy"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db), "--apply"])
    assert db.writes == []


def test_no_acceptance_file_no_seal(env, tmp_path):
    db = Db()
    env(good(), db)
    with pytest.raises(SystemExit, match="--acceptance is required"):
        seal_run.main(["--run-id", RUN, "--apply"])
    with pytest.raises(SystemExit, match="is missing"):
        seal_run.main(["--run-id", RUN, "--acceptance", str(tmp_path / "none.json"), "--apply"])
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot be read as JSON"):
        seal_run.main(["--run-id", RUN, "--acceptance", str(tmp_path / "bad.json"), "--apply"])
    assert db.writes == []


def test_a_run_without_a_build_record_or_already_sealed_is_not_sealed_again(env):
    with pytest.raises(SystemExit, match="not in metadata.build_info"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), Db(build=False)), "--apply"])
    with pytest.raises(SystemExit, match="already sealed"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), Db(sealed=True)), "--apply"])


def test_writing_modes_need_the_opt_in_and_a_strict_run_id_and_a_pub_container(env, monkeypatch):
    path = env(good(), Db())
    monkeypatch.delenv("ALLOW_DB_WRITE")
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
            seal_run.main(["--run-id", RUN, "--acceptance", path, mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    with pytest.raises(SystemExit, match="refusing run id"):
        seal_run.main(["--run-id", "r1'; drop table x; --", "--acceptance", path, "--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt-db")
    with pytest.raises(SystemExit, match="refusing container"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply"])


REASON = "Add the legend scale and the headroom keys (#1050, #1008)"


def tiny_snapshot(extra=()):
    """A snapshot with every fill-1 table at one row, and the two row-level tables holding `extra` rows besides."""
    rows = {t: [hashlib.md5(t.encode()).hexdigest() + chr(9) + "n0"] + (list(extra) if t == "metadata.build_definition" else []) for t in hash_fill1.ROW_LEVEL}
    return {"run_id": RUN, "tables": {t: {"rows": 1, "md5": "m"} for t in seal.FILL_1_TABLES}, "rows": rows,
            "build_info_shas": [hash_fill1.key_file_sha(pathlib.Path(seal_run.__file__).resolve().parents[2] / "docs" / "key_numbers.json")],
            "key_shas": [hash_fill1.key_file_sha(pathlib.Path(seal_run.__file__).resolve().parents[2] / "docs" / "key_numbers.json")]}


@pytest.fixture
def snapshots(monkeypatch, tmp_path):
    """hash_fill1.snapshot returns the first answer, then the second; the files are in tmp_path."""
    answers = [tiny_snapshot(), tiny_snapshot([chr(97) * 32 + chr(9) + "legend_scale_mw"])]
    seen = []
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: seen.append(run) or answers[min(len(seen) - 1, 1)])
    return tmp_path / "before.json", seen


def test_the_rollback_removes_only_the_seal_writes_its_reason_in_the_same_transaction_and_the_run_stops_resolving(env, capsys, snapshots):
    db = Db(sealed=True)
    env(good(), db)
    before, seen = snapshots
    assert seal_run.main(["--run-id", RUN, "--rollback", "--reason", REASON, "--snapshot", str(before)]) == 0
    assert json.loads(before.read_text(encoding="utf-8"))["run_id"] == RUN and seen == [RUN]
    (script,) = db.scripts
    assert script.startswith(f"BEGIN;\nDELETE FROM metadata.build_definition WHERE run_id = '{RUN}' AND name = 'run_sealed' AND value = '{RUN}';\nINSERT INTO metadata.build_definition")
    assert "'seal_history_' || (count(*) + 1)" in script and "'rollback ' || to_char(now() AT TIME ZONE 'UTC'" in script and REASON in script and script.endswith("COMMIT;\n")
    assert db.writes == [] and "unsealed" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="is not sealed"):
        seal_run.main(["--run-id", RUN, "--rollback", "--reason", REASON, "--snapshot", str(before)])


def test_a_rollback_without_a_reason_a_snapshot_or_with_a_malformed_reason_writes_nothing(env, snapshots):
    db = Db(sealed=True)
    env(good(), db)
    before, _ = snapshots
    with pytest.raises(SystemExit, match="--reason is required"):
        seal_run.main(["--run-id", RUN, "--rollback", "--snapshot", str(before)])
    with pytest.raises(SystemExit, match="--snapshot is required"):
        seal_run.main(["--run-id", RUN, "--rollback", "--reason", REASON])
    before.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="a snapshot is never overwritten"):
        seal_run.main(["--run-id", RUN, "--rollback", "--reason", REASON, "--snapshot", str(before)])
    before.unlink()
    for bad in ("short", "it's a quote 1234567890", "back" + chr(92) + "slash 1234567890", "x" * 301, "line" + chr(10) + "break 1234567890", "caf" + chr(233) + " reason 1234567890"):
        with pytest.raises(SystemExit, match="the reason must be"):
            seal_run.main(["--run-id", RUN, "--rollback", "--reason", bad, "--snapshot", str(before)])
    assert db.scripts == [] and db.writes == [] and db.sealed


def test_the_reason_allowlist_still_refuses_a_quote_before_anything_is_bound():
    with pytest.raises(SystemExit, match="the reason must be"):
        seal_run.history_insert("r1", "rollback", "the Lead's GO, recorded on #345")


def test_sealing_a_run_that_was_reopened_needs_a_reason_and_records_it_with_the_seal(env, snapshots):
    before, _ = snapshots
    before.write_text(json.dumps(tiny_snapshot()), encoding="utf-8")
    with pytest.raises(SystemExit, match="has been unsealed before: --reason is required"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), Db(history=1)), "--apply", "--snapshot", str(before), "--added-keys", "none"])
    db = Db(history=1)
    assert seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db), "--apply", "--snapshot", str(before), "--added-keys", "none", "--reason", "Resealed after the acceptance (#1050)"]) == 0
    (script,) = db.scripts
    assert script.index("'run_sealed'") < script.index("seal_history_") and "'seal ' || to_char" in script and "Resealed after the acceptance (#1050)" in script


def test_a_reopened_run_is_not_resealed_without_its_snapshot_or_when_the_proof_fails(env, snapshots, monkeypatch, capsys):
    before, _ = snapshots
    db = Db(history=1)
    path = env(good(), db)
    with pytest.raises(SystemExit, match="--snapshot with the file written at the rollback is required"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON])
    with pytest.raises(SystemExit, match="must exist"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"])
    before.write_text(json.dumps(tiny_snapshot()), encoding="utf-8")
    broken = tiny_snapshot()
    broken["tables"]["pub.station"] = {"rows": 2, "md5": "different"}                      # a table other than the two changed
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: broken)
    with pytest.raises(SystemExit, match="(?s)not the additive change.*pub.station: changed"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"])
    assert db.scripts == [] and db.writes == []
    removed = tiny_snapshot()
    removed["rows"]["pub.key_number"] = []                                                  # a key-number row gone
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: removed)
    with pytest.raises(SystemExit, match="key_number: 1 row"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"])
    assert db.scripts == []


def test_a_dry_run_of_a_reseal_runs_the_proof_and_names_the_added_rows(env, snapshots, monkeypatch, capsys):
    before, _ = snapshots
    before.write_text(json.dumps(tiny_snapshot()), encoding="utf-8")
    after = tiny_snapshot([chr(97) * 32 + chr(9) + "legend_scale_mw"])
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: after)
    db = Db(history=1)
    assert seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db), "--snapshot", str(before), "--added-keys", "none"]) == 0
    out = capsys.readouterr().out
    assert "hash proof: " in out and "legend_scale_mw" in out and "would be sealed" in out and db.scripts == [] and db.writes == []


def test_the_run_must_record_everything_the_bundle_needs_before_it_is_sealed():
    assert "legend_scale_mw" in seal_run.REQUIRED_DEFINITIONS and "service_area_content_hash" in seal_run.REQUIRED_DEFINITIONS


# ---- the loaders refuse a sealed run ---------------------------------------------------------------------------------------------------------------------
# load_check_results.py is not a run-keyed loader: the check-result table (metadata.check_result) is append-only and keyed by result id, a row's run_id is only the run it is about, and a sealed run
# is not rewritten by an append. Its protection is the trigger that refuses UPDATE, DELETE and TRUNCATE (migrate_pub_011).
NOT_RUN_KEYED = {"load_check_results.py"}
LOADERS = sorted(p for p in (REPO / "db" / "pub").glob("load_*.py") if p.name not in NOT_RUN_KEYED)
# Every run-keyed loader went to dbt, the build record last (#1395); a loader added again must refuse a sealed run, and so does the run's discard.
WRITERS = [(p.stem, m) for p in LOADERS for m in ("--apply", "--rollback")] + [("seal_run", "--discard")]


def test_every_loader_calls_the_guard_before_it_writes_or_rolls_back_so_a_new_loader_must_too():
    assert LOADERS == []                                                        # the service areas (#1580) to the headroom (#1671) and the record (#1395) are dbt's
    for path in [*LOADERS, REPO / "db" / "pub" / "seal_run.py"]:
        assert "apply_pub.refuse_if_sealed(args.run_id)" in path.read_text(encoding="utf-8"), f"{path.name} does not refuse a sealed run"


@pytest.mark.parametrize("stem, mode", WRITERS, ids=lambda x: x)
def test_a_loader_stops_on_a_sealed_run_before_it_reads_its_input_or_writes_anything(stem, mode, monkeypatch):
    import importlib
    module = importlib.import_module(stem)
    seen = []

    def psql(name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        seen.append(sql)
        assert sql and "run_sealed" in sql, f"{stem} asked something else first: {sql}"
        return "1\n"
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)
    monkeypatch.setattr(apply_pub, "psql", psql)
    with pytest.raises(SystemExit, match=r"is sealed: it is the run the API serves"):
        module.main(["--run-id", RUN, mode])
    assert len(seen) == 1


# ---- the run's discard (--discard): the build record's rollback, moved here with the record's loader gone (#1395) ----------------------------------
class Discard:
    """Answers the discard's questions: the tables of pub and pub_internal with a run_id column off its list, and which of them hold rows of the run."""

    OWN = ("pub\tarea\npub\tfinding\npub\tframes\npub\tlens_frame\npub\tlens_unit\npub\tservice_area\npub_internal\tfinding\npub\tstation_mean\npub\tstation_rank\n"
           "pub\tstation_series\npub\tstation_typical\npub_internal\tstation_rank_strict\npub\tstation_headroom\npub\theadroom_load\npub\theadroom_flags\n")

    def __init__(self, busy=()):
        self.busy, self.scripts = list(busy), []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            return ""
        if "run_sealed" in sql:
            return "0\n"
        if "information_schema.columns" in sql:
            listed = ("AND table_name NOT IN ('area', 'service_area', 'frames', 'finding', 'lens_frame', 'lens_unit', 'station_rank', 'station_rank_strict',"
                      " 'station_typical', 'station_mean', 'station_series', 'station_headroom', 'headroom_load', 'headroom_flags')" in sql)   # it deletes these itself
            return ("" if listed else self.OWN) + "pub\tstation\n"
        if sql.startswith("SELECT count(*)"):
            return ("1" if any('"' + b.replace(".", '"."') + '"' in sql for b in self.busy) else "0") + "\n"      # the table as a quoted identifier
        raise AssertionError(sql)


def test_the_discard_is_refused_while_any_other_table_of_the_run_holds_rows_and_removes_the_rest_in_one_transaction(monkeypatch, capsys):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    busy = Discard(busy=["pub.station"])                                          # the roster's rows hold the discard
    monkeypatch.setattr(apply_pub, "psql", busy)
    with pytest.raises(SystemExit, match=r"refusing the discard: .*\(pub\.station\).*removes the record, the run's headroom \(pub\.station_headroom, "
                                         r"pub\.headroom_load, pub\.headroom_flags\), its areas \(pub\.area\), its service areas \(pub\.service_area\), its frames "
                                         r"\(pub\.frames\), its findings \(pub\.finding, pub_internal\.finding\), its lenses \(pub\.lens_frame, pub\.lens_unit\), its ranks "
                                         r"\(pub\.station_rank, pub_internal\.station_rank_strict\), its typical days \(pub\.station_typical\) and its series "
                                         r"\(pub\.station_mean, pub\.station_series\)"):
        seal_run.main(["--run-id", RUN, "--discard"])
    assert not busy.scripts
    free = Discard(busy=[t.replace("\t", ".") for t in Discard.OWN.splitlines()])      # not busy: pub_build_w deletes none, so the discard removes them
    monkeypatch.setattr(apply_pub, "psql", free)
    assert seal_run.main(["--run-id", RUN, "--discard"]) == 0 and "the build record, the run's headroom" in capsys.readouterr().out
    (script,) = free.scripts
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;") and script.count("DELETE FROM") == 17
    order = ["pub.station_headroom", "pub.headroom_load", "pub.headroom_flags", "pub.station_rank", "pub_internal.station_rank_strict", "pub.station_typical",
             "pub.station_mean", "pub.station_series", "pub.lens_frame", "pub.lens_unit", "pub.finding", "pub_internal.finding", "pub.frames", "pub.service_area",
             "pub.area", "metadata.build_definition", "metadata.build_info"]
    assert [script.index(f"DELETE FROM {t} WHERE run_id = '{RUN}';") for t in order] == sorted(script.index(f"DELETE FROM {t} WHERE run_id = '{RUN}';") for t in order)
    monkeypatch.delenv("ALLOW_DB_WRITE")
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        seal_run.main(["--run-id", RUN, "--discard"])
    for other in ("--apply", "--rollback"):
        with pytest.raises(SystemExit):
            seal_run.main(["--run-id", RUN, "--discard", other])                      # one mode at a time


def test_a_dry_run_may_read_a_sealed_run_and_an_unsealed_run_is_not_refused(monkeypatch):
    monkeypatch.setattr(apply_pub, "psql", lambda name, sql=None, **k: "0\n")
    apply_pub.refuse_if_sealed(RUN)
    monkeypatch.setattr(apply_pub, "psql", lambda name, sql=None, **k: "1\n")
    with pytest.raises(SystemExit, match="is sealed"):
        apply_pub.refuse_if_sealed(RUN)
    with pytest.raises(SystemExit, match="refusing run id"):
        apply_pub.refuse_if_sealed("r1' OR '1'='1")


@pytest.mark.parametrize("absent", seal_run.REQUIRED_DEFINITIONS)
def test_a_run_with_stations_and_no_map_scale_or_gridlines_is_not_sealed(env, absent):
    db = Db(no_definitions=[absent])
    with pytest.raises(SystemExit, match=f"records no {absent}"):
        seal_run.main(["--run-id", RUN, "--acceptance", env(good(), db), "--apply"])
    assert db.writes == []


def test_a_reopened_run_is_not_resealed_without_naming_the_key_numbers_it_adds_or_with_other_keys(env, snapshots, monkeypatch):
    before, _ = snapshots
    before.write_text(json.dumps(tiny_snapshot()), encoding="utf-8")
    path = env(good(), Db(history=1))
    with pytest.raises(SystemExit, match="--added-keys is required"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before)])
    gained = tiny_snapshot()
    gained["rows"]["pub.key_number"].append(hashlib.md5(b"x").hexdigest() + chr(9) + "headroom.n_no_value")
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: gained)
    with pytest.raises(SystemExit, match="the added keys are .*headroom.n_no_value.*not the"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"])
    wrong = tiny_snapshot()
    wrong["key_shas"] = ["f" * 64]
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: wrong)
    with pytest.raises(SystemExit, match="file_sha256 is"):
        seal_run.main(["--run-id", RUN, "--acceptance", path, "--apply", "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"])


def test_a_reload_of_the_product_text_is_sealed_only_when_the_copy_table_is_named_as_expected_to_change(env, snapshots, monkeypatch, capsys):
    before, _ = snapshots
    before.write_text(json.dumps(tiny_snapshot()), encoding="utf-8")
    path = env(good(), Db(history=1))
    reloaded = tiny_snapshot()
    reloaded["tables"]["pub.product_copy"] = {"rows": 2, "md5": "reloaded"}
    monkeypatch.setattr(hash_fill1, "snapshot", lambda name, run, read=None: reloaded)
    args = ["--run-id", RUN, "--acceptance", path, "--reason", REASON, "--snapshot", str(before), "--added-keys", "none"]
    with pytest.raises(SystemExit, match="pub.product_copy: changed"):
        seal_run.main(args)                                                                     # not named: a violation as before
    with pytest.raises(SystemExit, match="may name only"):
        seal_run.main(args + ["--expect-changed", "pub.finding"])
    assert seal_run.main(args + ["--expect-changed", "pub.product_copy"]) == 0
    assert "expected to change, pub.product_copy: 1 rows before, 2 after" in capsys.readouterr().out
