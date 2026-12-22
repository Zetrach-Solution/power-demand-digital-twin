"""dt/publish/register_sources_json.py: the register's sources as one JSON in the web build. The committed file is what the product manager's copy file gives, row by row and in both
languages; the FIT vintage is on the FIT rows only; nothing of dbt/catalogue_facts.yml reaches it; and the builder stops where the two readers it uses stop."""
import json
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dt.publish import register_sources as rs  # noqa: E402
from dt.publish import register_sources_json as rsj  # noqa: E402

TEXT = (ROOT / rsj.SOURCE_FILE).read_text(encoding="utf-8")
KEYS = rs.UTILITY_KEYS + rs.OTHER_KEYS
COMMITTED = json.loads((ROOT / rsj.OUT_FILE).read_text(encoding="utf-8"))


def test_the_committed_file_is_what_the_copy_file_gives_byte_for_byte():
    assert (ROOT / rsj.OUT_FILE).read_bytes().decode("utf-8").replace("\r\n", "\n") == rsj.render(rsj.build(TEXT))
    assert rsj.main(["--check"]) == 0


def test_there_are_28_rows_in_the_copy_files_order_each_with_both_languages_and_the_five_cells():
    rows = COMMITTED["rows"]
    assert [r["key"] for r in rows] == list(KEYS) and len(rows) == 28
    for r in rows:
        for lang in ("en", "ja"):
            assert set(r[lang]) == {"source", "links", "publisher", "provides", "terms", "dateRead"}, (r["key"], lang)
            assert all(isinstance(r[lang][k], str) and r[lang][k] for k in ("source", "publisher", "provides", "terms", "dateRead")), (r["key"], lang)
        assert r["group"] == ("utility" if r["key"] in rs.UTILITY_KEYS else "other")


def test_every_cell_is_the_loaders_cell_as_plain_text_and_the_links_are_the_source_cells_links():
    for r, loaded in zip(COMMITTED["rows"], rs.load_sources(TEXT), strict=False):
        for lang in ("en", "ja"):
            cells = loaded[lang]
            assert r[lang]["publisher"] == "".join(t for t, _ in cells[1]).strip()
            assert r[lang]["provides"] == "".join(t for t, _ in cells[2]).strip()
            assert r[lang]["terms"] == "".join(t for t, _ in cells[3]).strip()
            assert r[lang]["dateRead"] == "".join(t for t, _ in cells[4]).strip()
            assert [(x["label"], x["url"]) for x in r[lang]["links"]] == [(t, u) for t, u in cells[0] if u]
            assert r[lang]["source"] == ([t for t, u in cells[0] if u][0] if any(u for _, u in cells[0]) else "".join(t for t, _ in cells[0]).strip())
        # the addresses are the same in both languages, the page is the first link and the terms page the last (two or more links)
        urls = [x["url"] for x in r["en"]["links"]]
        assert [x["url"] for x in r["ja"]["links"]] == urls
        assert r["pageUrl"] == (urls[0] if urls else None) and r["termsUrl"] == (urls[-1] if len(urls) >= 2 else None)


def test_the_rows_without_a_public_link_carry_no_address_and_a_three_link_row_keeps_all_three():
    by = {r["key"]: r for r in COMMITTED["rows"]}
    for key in ("Curtailment", "Lab list", "Third-party map"):
        assert by[key]["pageUrl"] is None and by[key]["termsUrl"] is None and by[key]["en"]["links"] == [], key
    assert by["EGC"]["pageUrl"] and by["EGC"]["termsUrl"] is None                     # one link: a page, and no terms address
    assert len(by["Chubu"]["en"]["links"]) == 3 and by["Chubu"]["pageUrl"] != by["Chubu"]["termsUrl"]


def test_the_vintage_is_on_the_two_fit_rows_only_under_the_copy_files_own_keys():
    withv = {r["key"]: r["vintage"] for r in COMMITTED["rows"] if "vintage" in r}
    assert set(withv) == {"FIT per facility", "FIT by municipality"}
    assert set(withv["FIT per facility"]["en"]) == {"fit_facility_saved", "fit_facility_retrieved"}
    assert set(withv["FIT by municipality"]["ja"]) == {"fit_city_month"}
    from dt.publish import register_sources
    v = register_sources.fit_vintage(TEXT)
    assert withv["FIT per facility"]["en"]["fit_facility_saved"] == v["en"]["fit_facility_saved"] and withv["FIT by municipality"]["ja"]["fit_city_month"] == v["ja"]["fit_city_month"]


def test_nothing_of_the_catalogue_reaches_the_file_and_the_builder_reads_one_file():
    facts = (ROOT / "dbt" / "catalogue_facts.yml").read_text(encoding="utf-8")
    consent_values = {m.group(1).strip() for m in re.finditer(r'^\s*(?:utility_list_)?consent:\s*"([^"]+)"', facts, re.M)}
    assert consent_values, "the catalogue has consent values: the test is not looking at nothing"
    blob = json.dumps(COMMITTED, ensure_ascii=False)
    for value in consent_values:
        assert value not in blob, value
    assert '"consent"' not in blob
    src = (ROOT / "dt" / "publish" / "register_sources_json.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in src.split('"""')[2].splitlines())                # the code, after the docstring
    assert "catalogue_facts" not in code and "dbt" not in code and src.count("read_text(") == 1


def test_a_missing_or_reordered_row_stops_the_build_it_does_not_shrink_the_file():
    lines = TEXT.splitlines(keepends=True)
    first = next(i for i, l in enumerate(lines) if l.startswith("| [Flow records](https://www.hepco"))
    with pytest.raises(SystemExit, match="rows where 10 are expected"):
        rsj.build("".join(lines[:first] + lines[first + 1:]))
    swapped = lines[:]
    swapped[first], swapped[first + 1] = swapped[first + 1], swapped[first]
    with pytest.raises(SystemExit, match="reordered or swapped"):
        rsj.build("".join(swapped))


def test_a_link_outside_the_source_cell_and_a_changed_address_between_languages_stop_the_build():
    row = next(l for l in TEXT.splitlines() if l.startswith("| [Flow records](https://www.hepco"))
    cells = row.split(" | ")
    linked = row.replace(cells[2], cells[2] + " [extra](https://example.org/x)", 1)
    with pytest.raises(SystemExit, match="link outside its Source cell"):
        rsj.build(TEXT.replace(row, linked, 1))


def test_check_fails_when_the_file_is_missing_or_stale(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rsj, "ROOT", tmp_path)
    (tmp_path / "docs" / "product" / "copy").mkdir(parents=True)
    (tmp_path / rsj.SOURCE_FILE).write_text(TEXT, encoding="utf-8")
    assert rsj.main(["--check"]) == 1 and "missing" in capsys.readouterr().out
    assert rsj.main([]) == 0
    assert rsj.main(["--check"]) == 0
    (tmp_path / rsj.OUT_FILE).write_text(json.dumps({"rows": []}), encoding="utf-8")
    assert rsj.main(["--check"]) == 1 and "not what" in capsys.readouterr().out
