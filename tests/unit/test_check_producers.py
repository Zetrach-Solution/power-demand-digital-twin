"""The producers of check-result rows: freshness_rows.main, restore_check's --results-jsonl and the pipeline hand-back's callable (no database, no Docker); and the
copy rows that give the first two's text in Japanese."""
import ast
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db" / "pub"))

from dt.publish import check_result, freshness_rows  # noqa: E402


def test_producer_names_a_script_and_never_a_person():
    who = check_result.producer("freshness_rows")
    assert who.split("@")[0] == "freshness_rows"
    assert " " not in who


def test_freshness_main_writes_one_row_per_utility(tmp_path, monkeypatch):
    block = {"tepco": {"published_through": "2026-09-30", "status": "ok"}}
    monkeypatch.setattr(freshness_rows, "load", lambda *a, **k: (block, None))
    seen = {}

    def fake(rows, who, run_id):
        seen["args"] = (rows, who, run_id)
        return [check_result.result("freshness.tepco", "flow_measured", "pass", who, "freshness")]

    monkeypatch.setattr(check_result, "freshness_results", fake)
    out = tmp_path / "f.jsonl"
    assert freshness_rows.main(["--results-jsonl", str(out), "--run-id", "r1"]) == 0
    assert seen["args"][0] == block and seen["args"][2] == "r1"
    rows = check_result.loads(out.read_text(encoding="utf-8"))
    assert len(rows) == 1 and rows[0]["source"] == "freshness"


@pytest.mark.parametrize("worst, code", [(4, 1), (3, 0), (0, 0)])
def test_freshness_main_writes_every_row_then_exits_1_on_a_fail_row(tmp_path, monkeypatch, capsys, worst, code):
    block = {"KYUSHU": {"status": 1, "loaded_through_fy": 2024, "published_through_fy": 2024}, "TEPCO": {"status": worst, "loaded_through_fy": 2024}}
    monkeypatch.setattr(freshness_rows, "load", lambda *a, **k: (block, None))
    out = tmp_path / "f.jsonl"
    assert freshness_rows.main(["--results-jsonl", str(out)]) == code
    rows = check_result.loads(out.read_text(encoding="utf-8"))
    assert sorted(r["scope"]["area"] for r in rows) == ["KYUSHU", "TEPCO"]       # every row lands, a fail one too
    err = capsys.readouterr().err
    assert ("TEPCO" in err and "KYUSHU" not in err) if code else err == ""


def test_freshness_main_requires_the_output_path():
    with pytest.raises(SystemExit):
        freshness_rows.main([])


def test_the_hand_back_callable_writes_one_row_the_loader_reads(tmp_path):
    out = tmp_path / "rows.jsonl"
    patch = "pgdt_pipeline/20261202T221500Z_7dca0c0.patch"
    assert check_result.write_hand_back(["--results-jsonl", str(out), "--outcome", "kept", "--files", "3", "--patch", patch, "--run-id", "r1"]) == 0
    [row] = check_result.loads(out.read_text(encoding="utf-8"))
    assert (row["check_id"], row["status"], row["measured"], row["run_id"]) == (check_result.HAND_BACK_CHECK, "warn", "changed files: 3", "r1")
    assert row["detail"].startswith(patch) and row["producer"].split("@")[0] == "pgdt_pipeline.hand_back"
    assert check_result.write_hand_back(["--results-jsonl", str(out), "--outcome", "clean", "--files", "0", "--run-id", ""]) == 0
    [row] = check_result.loads(out.read_text(encoding="utf-8"))
    assert (row["status"], row["run_id"]) == ("pass", None)                       # an empty run id is no run id


@pytest.mark.parametrize("argv", [[], ["--outcome", "kept"], ["--outcome", "lost", "--results-jsonl", "x.jsonl"]])
def test_the_hand_back_callable_requires_its_file_and_a_known_outcome(argv, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    with pytest.raises(SystemExit):
        check_result.write_hand_back(argv)
    assert list(work.iterdir()) == []


def _restore_module():
    import restore_check
    return restore_check


class FakeHost:
    """Docker and psql for restore_check's real `_run`: every docker call succeeds, the throwaway reports itself ready, and psql answers from `answers`
    (the first key found in the statement wins). Nothing runs; git still runs, for the producer name."""

    def __init__(self, answers):
        self.answers, self.statements = answers, []

    def run(self, cmd, **kw):
        self.commands = getattr(self, "commands", []) + [cmd]
        return b"image:1" if cmd[:2] == ["docker", "inspect"] else b"dump-bytes"

    def psql_in(self, container, sql=None, data=None, variables=None):
        self.statements.append((container, sql, dict(variables or {})))
        return next((v for k, v in self.answers.items() if k in (sql or "")), "")

    def subprocess_run(self, real):
        def fake(cmd, **kw):
            if cmd and cmd[0] == "docker":
                return subprocess.CompletedProcess(cmd, 0, stdout=b"ready to accept connections\nready to accept connections\n", stderr=b"")
            return real(cmd, **kw)
        return fake


def _real_restore(tmp_path, monkeypatch, answers, published, argv=(), history=None):
    """restore_check.main with its own `_run` and `_write`, on a fake host; (exit code or the SystemExit, the rows written, the fake host)."""
    rc = _restore_module()
    host = FakeHost(answers)
    monkeypatch.setattr(rc, "run", host.run)
    monkeypatch.setattr(rc, "psql_in", host.psql_in)
    monkeypatch.setattr(rc.subprocess, "run", host.subprocess_run(subprocess.run))
    monkeypatch.setattr(rc.time, "sleep", lambda s: None)
    monkeypatch.setattr(rc.apply_pub, "container", lambda: "pgdt_pub")
    monkeypatch.setattr(rc.apply_pub, "history", history or (lambda name: ["011|BASELINE|"]))
    monkeypatch.setattr(rc, "published_leaves", lambda path: dict(published))
    out = tmp_path / "r.jsonl"
    try:
        code = rc.main(["--results-jsonl", str(out), *argv])
    except SystemExit as stop:
        code = stop
    return code, check_result.loads(out.read_text(encoding="utf-8")), host


GRANTS = "pub_api_ro|pub.station|SELECT\n"


def test_restore_real_run_writes_a_failed_key_numbers_row_when_a_figure_differs(tmp_path, monkeypatch):
    answers = {"information_schema.role_table_grants": GRANTS, "FROM metadata.build_info": "r7\n", "FROM pub.key_number WHERE run_id": "a|1\nb|2\nc|9\n"}
    code, rows, host = _real_restore(tmp_path, monkeypatch, answers, {"a": 1, "b": 3, "d": 4})
    assert code == 1
    assert [r["check_id"] for r in rows] == ["restore.dump", "restore.restored", "restore.migrations_and_privileges", "restore.key_numbers"]
    last = rows[-1]
    assert last["status"] == "fail" and last["run_id"] == "r7" and last["detail"] == "3 published, 3 stored; missing 1, differing 1, extra 1"
    assert {r["status"] for r in rows[:-1]} == {"pass"} and {r["run_id"] for r in rows[:-1]} == {None}
    assert {r["subject"] for r in rows} == {"publication"} and {r["source"] for r in rows} == {"restore"}
    assert ("pgdt_pub_restore_check", "SELECT key || '|' || value FROM pub.key_number WHERE run_id = :'run'", {"run": "r7"}) in host.statements


def test_restore_real_run_writes_a_successful_key_numbers_row_when_every_figure_agrees(tmp_path, monkeypatch):
    answers = {"information_schema.role_table_grants": GRANTS, "FROM metadata.build_info": "r7\n", "FROM pub.key_number WHERE run_id": "a|1\nb|2.0\n"}
    code, rows, _ = _real_restore(tmp_path, monkeypatch, answers, {"a": 1, "b": 2})
    assert code == 0 and rows[-1]["check_id"] == "restore.key_numbers" and rows[-1]["status"] == "pass" and len(rows) == 4


def test_the_throwaway_has_no_network_and_publishes_no_port(tmp_path, monkeypatch):
    answers = {"information_schema.role_table_grants": GRANTS, "FROM metadata.build_info": "r7\n", "FROM pub.key_number WHERE run_id": "a|1\n"}
    _, _, host = _real_restore(tmp_path, monkeypatch, answers, {"a": 1})
    [start] = [c for c in host.commands if c[:2] == ["docker", "run"]]
    assert start[start.index("--network") + 1] == "none" and "-p" not in start and "--publish" not in start and not any("127.0.0.1" in a for a in start)
    assert not hasattr(_restore_module(), "PORT")


def test_key_numbers_source_compares_the_restored_copy_with_the_source_not_the_file(tmp_path, monkeypatch):
    """The production unit's mode: the clone's docs/key_numbers.json follows main, so the reference is the source container's rows for the same run."""
    class Both(FakeHost):
        def psql_in(self, container, sql=None, data=None, variables=None):
            if "FROM pub.key_number WHERE run_id" in (sql or ""):
                self.statements.append((container, sql, dict(variables or {})))
                return {"pgdt_pub": "a|1\nb|2\n", "pgdt_pub_restore_check": "a|1\nb|3\n"}[container]
            return super().psql_in(container, sql, data, variables)

    answers = {"information_schema.role_table_grants": GRANTS, "FROM metadata.build_info": "r7\n"}
    rc = _restore_module()
    host = Both(answers)
    monkeypatch.setattr(rc, "run", host.run)
    monkeypatch.setattr(rc, "psql_in", host.psql_in)
    monkeypatch.setattr(rc.subprocess, "run", host.subprocess_run(subprocess.run))
    monkeypatch.setattr(rc.time, "sleep", lambda s: None)
    monkeypatch.setattr(rc.apply_pub, "container", lambda: "pgdt_pub")
    monkeypatch.setattr(rc.apply_pub, "history", lambda name: ["011|BASELINE|"])
    monkeypatch.setattr(rc, "published_leaves", lambda path: pytest.fail("--key-numbers source never reads docs/key_numbers.json"))
    out = tmp_path / "r.jsonl"
    assert rc.main(["--results-jsonl", str(out), "--key-numbers", "source"]) == 1
    last = check_result.loads(out.read_text(encoding="utf-8"))[-1]
    assert last["check_id"] == "restore.key_numbers" and last["status"] == "fail" and last["run_id"] == "r7"
    assert last["detail"] == "2 published, 2 stored; missing 0, differing 1, extra 0"
    read = {c for c, sql, v in host.statements if "FROM pub.key_number WHERE run_id" in sql and v == {"run": "r7"}}
    assert read == {"pgdt_pub", "pgdt_pub_restore_check"}                               # both sides read for the same run


def test_restore_real_run_records_an_empty_key_number_table_as_skipped_or_failed_when_required(tmp_path, monkeypatch):
    answers = {"information_schema.role_table_grants": GRANTS}
    code, rows, _ = _real_restore(tmp_path, monkeypatch, answers, {"a": 1})
    assert code == 0 and rows[-1]["check_id"] == "restore.key_numbers" and rows[-1]["status"] == "skipped" and rows[-1]["run_id"] is None
    code, rows, _ = _real_restore(tmp_path, monkeypatch, answers, {"a": 1}, ["--require-key-numbers"])
    assert code == 1 and rows[-1]["status"] == "fail"


def test_restore_real_run_records_the_step_that_stopped_it(tmp_path, monkeypatch):
    answers = {"information_schema.role_table_grants": GRANTS}
    calls = iter([["011|BASELINE|"], ["011|BASELINE|", "202612152201|SQL|7"]])  # the restored copy's Flyway history is not the source's
    code, rows, _ = _real_restore(tmp_path, monkeypatch, answers, {}, history=lambda name: next(calls))
    assert isinstance(code, SystemExit)
    assert [r["check_id"] for r in rows] == ["restore.dump", "restore.restored", "restore.stopped"] and rows[-1]["status"] == "fail"
    assert "other migrations" in rows[-1]["detail"]


def test_restore_writes_rows_for_each_step(tmp_path, monkeypatch):
    rc = _restore_module()

    def fake_run(args, steps):
        steps.append(("dump", "pass", "dumped 1 bytes", None))
        steps.append(("key_numbers", "pass", "ok", "r1"))
        return 0

    monkeypatch.setattr(rc, "_run", fake_run)
    out = tmp_path / "r.jsonl"
    assert rc.main(["--results-jsonl", str(out)]) == 0
    rows = check_result.loads(out.read_text(encoding="utf-8"))
    assert [r["check_id"] for r in rows] == ["restore.dump", "restore.key_numbers"]
    assert {r["subject"] for r in rows} == {"publication"} and {r["source"] for r in rows} == {"restore"}


def test_restore_records_a_stopped_run_and_still_exits(tmp_path, monkeypatch):
    rc = _restore_module()

    def fake_run(args, steps):
        steps.append(("dump", "pass", "dumped", None))
        raise SystemExit("the throwaway container did not come up")

    monkeypatch.setattr(rc, "_run", fake_run)
    out = tmp_path / "r.jsonl"
    with pytest.raises(SystemExit):
        rc.main(["--results-jsonl", str(out)])
    rows = check_result.loads(out.read_text(encoding="utf-8"))
    assert rows[-1]["check_id"] == "restore.stopped" and rows[-1]["status"] == "fail"
    assert "did not come up" in rows[-1]["detail"]


def test_restore_without_the_flag_writes_nothing(tmp_path, monkeypatch):
    rc = _restore_module()
    monkeypatch.setattr(rc, "_run", lambda a, r: 0)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert rc.main([]) == 0
    assert list(work.iterdir()) == []


# The producers' text and the copy rows that give it in the page's language (docs/product/copy/workbench.md, "Monitoring, check text"; #352). Each English row is a producer's
# text verbatim, with a placeholder where the producer fills in a figure, and the page reads the served text against it (web/src/lib/monitoring.ts, checkText). A producer text
# with no row, or a row no producer writes, fails here, so the producer and its rows change in the same pull request.
CHECK_TEXT = "Monitoring, check text, "
PLACEHOLDER = re.compile(r"\{([A-Za-z_]+)\}")
FIGURE = r"(\d+(?:,\d{3})*)"                                                       # the page's rule for a placeholder: digits, with commas between groups


def _check_text_rows():
    """{key: English row} of the check-text rows, as the one copy reader reads them."""
    from dt.publish import product_text
    copy = product_text.load(ROOT / "docs" / "product" / "copy" / "workbench.md")
    return {k: v for k, v in copy.en.items() if k.startswith(CHECK_TEXT)}


def _rows_giving(rows, check_id, field, text):
    """The keys of the rows of that check and field that give the text, by the page's rule."""
    head = f"{CHECK_TEXT}{check_id}, {field}"
    hits = []
    for key, row in rows.items():
        if key != head and not key.startswith(head + ", "):
            continue
        pattern = "".join(re.escape(part) if i % 2 == 0 else FIGURE for i, part in enumerate(PLACEHOLDER.split(row)))
        if re.fullmatch(pattern, text):
            hits.append(key)
    return hits


WHOLE_FY2024 = {"utility": "TEPCO", "fiscal_year": 2024, "n_rows": 8760, "n_devices": 1, "min_ts": "2024-04-01 00:00", "max_ts": "2025-03-31 23:00", "loaded_at": "2026-10-01 12:00"}
# Every way a year can be missing, through freshness_rows.rows() itself: (coverage rows, None when the view was not read; the hand-kept record; outcome; measured text).
MISSING_YEAR = [
    (None, {"published_through": 2024}, 0, "no loaded year on record, published through FY2024"),           # the view was not read
    ([], {"published_through": 2024}, 4, "no loaded year on record, published through FY2024"),             # the view holds no row for the utility
    ([WHOLE_FY2024], {}, 0, "loaded through FY2024, no published year on record"),                           # the record lists no published year
    ([], {}, 0, "no loaded year and no published year on record"),
    (None, {}, 0, "no loaded year and no published year on record"),
]


def _freshness_row(raw, record):
    [row] = check_result.freshness_results(freshness_rows.rows(raw, {"TEPCO": record}, "2026-10-20", 2024), "freshness_rows")
    return row


@pytest.mark.parametrize("raw,record,code,measured", MISSING_YEAR)
def test_a_missing_year_is_named_in_words_and_has_one_copy_row(raw, record, code, measured):
    row = _freshness_row(raw, record)
    assert row["measured"] == measured and "None" not in row["measured"]
    assert row["detail"] == check_result.FRESHNESS_WORDS[code] and row["status"] == check_result.FRESHNESS_STATUS[code]
    assert len(_rows_giving(_check_text_rows(), row["check_id"], "measured", row["measured"])) == 1, row["measured"]


def test_the_measured_text_with_both_years_is_unchanged():
    row = _freshness_row([WHOLE_FY2024], {"published_through": 2024})
    assert (row["measured"], row["status"], row["scope"]) == ("loaded through FY2024, published through FY2024", "pass", {"area": "TEPCO", "fy": 2024})
    assert _rows_giving(_check_text_rows(), row["check_id"], "measured", row["measured"]) == [f"{CHECK_TEXT}{check_result.FRESHNESS_CHECK}, measured"]


def test_every_freshness_text_has_one_copy_row_and_every_freshness_row_is_written():
    rows = _check_text_rows()
    used = set()
    for code, words in check_result.FRESHNESS_WORDS.items():
        [row] = check_result.freshness_results({"TEPCO": {"status": code, "loaded_through_fy": 2024, "published_through_fy": 2025}}, "freshness_rows")
        assert row["detail"] == words
        assert _rows_giving(rows, row["check_id"], "detail", row["detail"]) == [f"{CHECK_TEXT}{check_result.FRESHNESS_CHECK}, detail, {code}"]
        measured = _rows_giving(rows, row["check_id"], "measured", row["measured"])
        assert len(measured) == 1, row["measured"]
        used.update(measured + [f"{CHECK_TEXT}{check_result.FRESHNESS_CHECK}, detail, {code}"])
    for raw, record, _code, _measured in MISSING_YEAR:
        row = _freshness_row(raw, record)
        used.update(_rows_giving(rows, row["check_id"], "measured", row["measured"]))
    assert {k for k in rows if k.startswith(f"{CHECK_TEXT}{check_result.FRESHNESS_CHECK}, ")} == used


def _shape(node):
    """A text as the producer writes it, each field of an f-string as `{}`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    assert isinstance(node, ast.JoinedStr), ast.dump(node)[:120]
    return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)


def _restore_texts():
    """{(check_id, text shape)} of every text restore_check._run writes: each step's detail, and each message it stops with (the row restore.stopped)."""
    tree = ast.parse((ROOT / "db" / "pub" / "restore_check.py").read_text(encoding="utf-8"))
    run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_run")
    out = set()
    for node in ast.walk(run):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)):
            continue
        if (node.func.value.id, node.func.attr) == ("steps", "append"):
            check, _status, detail, _run_id = node.args[0].elts
            out.add((f"restore.{check.value}", _shape(detail)))
        elif (node.func.value.id, node.func.attr) == ("sys", "exit"):
            out.add(("restore.stopped", _shape(node.args[0])))
    return out


def test_every_restore_text_has_a_copy_row_and_every_restore_row_is_written():
    texts = _restore_texts()
    assert len(texts) == 8 and {c for c, _ in texts} == {"restore.dump", "restore.restored", "restore.migrations_and_privileges", "restore.key_numbers", "restore.stopped"}
    rows = {(k[len(CHECK_TEXT):].split(", ")[0], PLACEHOLDER.sub("{}", v)) for k, v in _check_text_rows().items() if k.startswith(CHECK_TEXT + "restore.")}
    assert {k.split(", ")[3] for k in _check_text_rows() if k.startswith(CHECK_TEXT + "restore.")} == {"detail"}
    assert rows == texts


def test_the_rows_a_real_restore_run_writes_each_have_one_copy_row(tmp_path, monkeypatch):
    rows = _check_text_rows()
    answers = {"information_schema.role_table_grants": GRANTS, "FROM metadata.build_info": "r7\n", "FROM pub.key_number WHERE run_id": "a|1\nb|2\nc|9\n"}
    _, written, _ = _real_restore(tmp_path, monkeypatch, answers, {"a": 1, "b": 3, "d": 4})
    _, empty, _ = _real_restore(tmp_path, monkeypatch, {"information_schema.role_table_grants": GRANTS}, {"a": 1})
    calls = iter([["011|BASELINE|"], ["011|BASELINE|", "202612152201|SQL|7"]])
    _, stopped, _ = _real_restore(tmp_path, monkeypatch, {"information_schema.role_table_grants": GRANTS}, {}, history=lambda name: next(calls))
    for row in written + empty[-1:] + stopped[-1:]:
        assert len(_rows_giving(rows, row["check_id"], "detail", row["detail"])) == 1, (row["check_id"], row["detail"])


def test_a_stop_on_a_failed_command_has_no_copy_row_and_is_shown_as_served():
    """A value that is not a figure has no row, so a text the producer no longer writes, such as an FYNone row the append-only table may still hold, is shown as served."""
    rows = _check_text_rows()
    assert _rows_giving(rows, "restore.stopped", "detail", "failed: docker exec -i pgdt_pub psql ...\nERROR: permission denied") == []
    assert _rows_giving(rows, check_result.FRESHNESS_CHECK, "measured", "loaded through FYNone, published through FY2025") == []
