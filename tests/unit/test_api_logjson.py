"""dt/api/logjson.py: one JSON object per log line, a cut exception, extra fields, and a configure that is safe to repeat."""

import io
import json
import logging

from dt.api import logjson


def _line(record_args, stream=None, **kw):
    logger = logging.getLogger("dt.api.test_logjson")
    rec = logger.makeRecord("dt.api.test_logjson", record_args[0], "f.py", 1, record_args[1], (), kw.get("exc_info"), extra=kw.get("extra"))
    return json.loads(logjson.JsonFormatter().format(rec))


def test_a_record_is_one_json_object_with_the_five_keys():
    got = _line((logging.WARNING, "publication database connect failed (OperationalError); trying once more"))
    assert set(got) == {"ts", "level", "logger", "msg"}
    assert got["level"] == "WARNING" and got["logger"] == "dt.api.test_logjson" and got["msg"].startswith("publication database connect failed")
    assert got["ts"].endswith("Z") and len(got["ts"]) == 24


def test_an_exception_adds_its_type_and_a_cut_message_and_never_a_traceback_or_a_line_break():
    try:
        raise KeyError("kid" + chr(10) + "x" * 500)
    except KeyError:
        import sys
        got = _line((logging.ERROR, "boom"), exc_info=sys.exc_info())
    assert got["exc"].startswith("KeyError: ") and len(got["exc"]) <= len("KeyError: ") + 200
    assert chr(10) not in json.dumps(got)                                     # JSON escapes the break: the line stays one line


def test_extra_fields_are_added_under_their_own_names_and_never_overwrite_a_standard_key():
    got = _line((logging.INFO, "served"), extra={"fields": {"status": 200, "msg": "not this"}})
    assert got["status"] == 200 and got["msg"] == "served"


def test_the_request_id_is_written_inside_a_request_absent_outside_and_an_extra_cannot_overwrite_it():
    assert "request_id" not in _line((logging.INFO, "outside"))
    token = logjson.REQUEST_ID.set("6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c")
    try:
        got = _line((logging.INFO, "inside"), extra={"fields": {"request_id": "chosen-by-caller"}})
    finally:
        logjson.REQUEST_ID.reset(token)
    assert got["request_id"] == "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c"
    assert "request_id" not in _line((logging.INFO, "after"))


def test_configure_writes_json_to_the_stream_once_however_often_it_is_called():
    root = logging.getLogger()
    before = list(root.handlers), root.level
    earlier = [h for h in before[0] if getattr(h, "_pgdt_json", False)]  # an earlier test's create_app configured it: set aside, then put back
    try:
        for h in earlier:
            root.removeHandler(h)
        buf = io.StringIO()
        h1 = logjson.configure({"PGDT_LOG_LEVEL": "warning"}, stream=buf)
        h2 = logjson.configure({}, stream=io.StringIO())
        assert h1 is h2 and sum(1 for h in root.handlers if getattr(h, "_pgdt_json", False)) == 1
        logging.getLogger("dt.api.x").warning("hello")
        logging.getLogger("dt.api.x").info("not at this level")
        lines = buf.getvalue().strip().splitlines()
        assert len(lines) == 1 and json.loads(lines[0])["msg"] == "hello"
    finally:
        for h in list(root.handlers):
            if h not in before[0]:
                root.removeHandler(h)
        for h in earlier:
            root.addHandler(h)
        root.setLevel(before[1])
