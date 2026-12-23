"""jepx_spot --fetch (#1796): the hand-made page tests/fixtures/jepx_spot_page.html and files built by test_jepx_spot's
_file, served through an injected client, so no test reads the network or a database."""

import datetime
import hashlib
import json
import pathlib

import pytest
import yaml

from dt.ingest import jepx_spot as j
from tests.unit.test_jepx_spot import _file

PAGE = (pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "jepx_spot_page.html").read_text(
    encoding="utf-8"
)
NOW = datetime.datetime(2026, 12, 23, 1, 0, tzinfo=datetime.UTC)  # FY2025 has ended, FY2026 has not


class Client:
    def __init__(self, body=_file, fail=False, on_post=None):
        self.body, self.fail, self.on_post, self.posted = body, fail, on_post, []

    def get_page(self, url):
        assert url == j.OFFICIAL_URL
        if self.fail:
            raise RuntimeError(f"{url}: HTTP 503")
        return PAGE, {}

    def post_form(self, url, fields):
        assert url == j.FORM_URL and fields[j.DIR_FIELD] == j.FORM_DIR
        fy = int(j.FILE_NAME.fullmatch(fields[j.FILE_FIELD]).group(1))
        self.posted.append(fy)
        if self.on_post:
            self.on_post(fy)
        return self.body(fy), {"etag": '"abc"', "last-modified": "Mon, 21 Dec 2026 00:00:00 GMT"}


def _held(root, years=(2023, 2024)):
    """data/jepx/spot_summary with `years` held, their retrieval lines, and a data/MANIFEST.yaml pinning all of it."""
    folder = root.joinpath("data", *j.RAW)
    folder.mkdir(parents=True)
    lines = []
    for fy in years:
        body = _file(fy)
        folder.joinpath(f"spot_summary_{fy}.csv").write_bytes(body)
        lines.append(json.dumps({"requested_at": "2026-10-27T08:56:55+00:00", "status": 200,
                                 "saved_as": f"spot_summary_{fy}.csv", "sha256": j.sha256(body)}))
    folder.joinpath(j.RETRIEVALS).write_text("\n".join(lines) + "\n", encoding="utf-8")
    files = {p.relative_to(root / "data").as_posix(): [p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()]
             for p in sorted(folder.iterdir())}
    root.joinpath("data", "MANIFEST.yaml").write_text(yaml.safe_dump({"files": files}), encoding="utf-8")
    return folder


def test_the_page_lists_every_year_it_names():
    assert j.listed(PAGE) == [2023, 2024, 2025, 2026]
    assert j.DOWNLOAD_URL == "https://www.jepx.jp/_download.php (POST dir=spot_summary, file=spot_summary_<FY>.csv)"


def test_only_the_ended_year_after_the_newest_held_one_is_posted_and_logged(tmp_path, capsys):
    folder = _held(tmp_path)
    before = folder.joinpath(j.RETRIEVALS).read_text(encoding="utf-8")
    client = Client()
    assert j.main(["--fetch"], client=client, root=tmp_path, now=NOW) == 0
    assert client.posted == [2025]                                                  # never FY2026 (not ended), never a held year
    assert sorted(p.name for p in folder.glob("*.csv")) == [f"spot_summary_{y}.csv" for y in (2023, 2024, 2025)]
    log = folder.joinpath(j.RETRIEVALS).read_text(encoding="utf-8")
    assert log.startswith(before) and len(log.splitlines()) == 3                     # appended, no line rewritten
    rec = json.loads(log.splitlines()[-1])
    assert rec["saved_as"] == "spot_summary_2025.csv" and rec["status"] == 200 and rec["requested_at"] == "2026-12-23T01:00:00+00:00"
    assert rec["sha256"] == j.sha256(_file(2025)) and rec["size_bytes"] == len(_file(2025))
    assert rec["form"] == {"dir": "spot_summary", "file": "spot_summary_2025.csv"} and rec["method"] == "jepx_spot --fetch"
    assert (rec["url"], rec["page"], rec["etag"]) == (j.FORM_URL, j.OFFICIAL_URL, '"abc"')
    assert "landed spot_summary_2025.csv" in capsys.readouterr().out
    again = Client()
    assert j.main(["--fetch"], client=again, root=tmp_path, now=NOW) == 0 and again.posted == []   # a second run posts nothing


def test_no_year_before_the_newest_held_one_is_back_filled(tmp_path):
    _held(tmp_path, years=(2024,))
    client = Client()
    j.fetch(tmp_path, client, NOW)
    assert client.posted == [2025]                                                  # FY2023 is listed, not held, and not asked for
    assert j.fetch(tmp_path / "empty", Client(), NOW)[2]                            # nothing held: nothing to start from, a failure


@pytest.mark.parametrize("body", [
    lambda fy: b"<!DOCTYPE html><html>error</html>",
    lambda fy: _file(fy, lambda ls: ls[:-48]),                                     # a short year: its last day missing
])
def test_a_body_parse_refuses_writes_nothing(tmp_path, body, capsys):
    folder = _held(tmp_path)
    before = folder.joinpath(j.RETRIEVALS).read_bytes()
    assert j.main(["--fetch"], client=Client(body=body), root=tmp_path, now=NOW) == 1
    assert not folder.joinpath("spot_summary_2025.csv").exists() and folder.joinpath(j.RETRIEVALS).read_bytes() == before
    assert "FY2025 (spot_summary_2025.csv)" in capsys.readouterr().err


def test_an_existing_file_blocks_the_write(tmp_path):
    folder = _held(tmp_path)
    target = folder / "spot_summary_2025.csv"
    landed, refused, failed = j.fetch(tmp_path, Client(on_post=lambda fy: target.write_bytes(b"held")), NOW)
    assert landed == [] and failed == [] and "exists; nothing overwritten" in refused[0]
    assert target.read_bytes() == b"held" and len(folder.joinpath(j.RETRIEVALS).read_text().splitlines()) == 2


def test_a_failed_page_is_a_non_zero_exit(tmp_path):
    _held(tmp_path)
    assert j.main(["--fetch"], client=Client(fail=True), root=tmp_path, now=NOW) == 1


def test_a_landed_year_waits_for_its_pin_before_any_parse(tmp_path, monkeypatch):
    _held(tmp_path)
    j.fetch(tmp_path, Client(), NOW)
    monkeypatch.setattr(j, "parse", lambda *a: pytest.fail("parsed before the pin"))
    with pytest.raises(SystemExit) as e:
        j.main([], root=tmp_path)
    said = str(e.value)
    assert "jepx/spot_summary/spot_summary_2025.csv" in said and "jepx/spot_summary/retrievals.jsonl" in said
    assert "spot_summary_2024.csv" not in said and "governance/data_manifest.py --write" in said
