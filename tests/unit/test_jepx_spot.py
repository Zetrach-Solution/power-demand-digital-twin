"""dt/ingest/jepx_spot.py on files built here in the published layout, and on the pinned files where a checkout holds
them (DT_DATA_DIR, or this checkout's data/). No network and no database."""
import datetime as dt
import decimal
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dt.ingest import jepx_spot as j  # noqa: E402

SHA_23, SHA_24 = "a" * 64, "b" * 64


def _line(day, slot, prices=None, volumes=None):
    prices = prices or ["10.48"] + ["16.53"] * 9
    volumes = volumes or ["17694200", "15655300", "13346500", "4992400", "1315100", "1037200", "715100"]
    return ",".join([day.strftime("%Y/%m/%d"), str(slot), *volumes[:3], *prices, *volumes[3:]])


def _file(fy, edit=None):
    first, last = dt.date(fy, 4, 1), dt.date(fy + 1, 3, 31)
    lines = [j.HEADER] + [_line(first + dt.timedelta(days=d), s)
                          for d in range((last - first).days + 1) for s in range(1, j.SLOTS + 1)]
    if edit:
        lines = edit(lines)
    return ("\r\n".join(lines) + "\r\n").encode(j.ENCODING)


def test_a_fiscal_year_parses_into_every_slot_of_every_day():
    rows = j.parse(_file(2023), 2023)
    assert len(rows) == 366 * 48 and len(j.parse(_file(2024), 2024)) == 365 * 48
    day, slot, prices, volumes = rows[0]
    assert (day, slot) == (dt.date(2023, 4, 1), 1) and rows[-1][:2] == (dt.date(2024, 3, 31), 48)
    assert prices[0] == decimal.Decimal("10.48") and len(prices) == len(j.AREAS) and len(volumes) == len(j.VOLUMES)


@pytest.mark.parametrize("edit, says", [
    (lambda ls: [ls[0].replace("(kWh)", "", 1)] + ls[1:], "unexpected header"),
    (lambda ls: ls[:1] + [ls[1] + ",0"] + ls[2:], "not a date, a slot number"),
    (lambda ls: ls[:1] + [ls[1].replace("10.48", "", 1)] + ls[2:], "blank or not a number"),
    (lambda ls: ls[:1] + [ls[1].replace("10.48", "-1", 1)] + ls[2:], "blank or not a number"),
    (lambda ls: ls[:1] + [ls[1].replace("10.48", "0", 1)] + ls[2:], "not positive"),
    (lambda ls: ls[:1] + [ls[1].replace("17694200", "1.2e7", 1)] + ls[2:], "blank or not a number"),
    (lambda ls: ls[:-1], "slots where"),
    (lambda ls: ls[:1] + [ls[2], ls[1]] + ls[3:], "first difference at row 2"),
    (lambda ls: ls + [ls[-1]], "slots where"),
])
def test_a_file_that_is_not_as_profiled_is_refused(edit, says):
    with pytest.raises(j.Refused, match=says):
        j.parse(_file(2023, edit), 2023)


def test_a_file_is_read_as_the_fiscal_year_its_name_says():
    with pytest.raises(j.Refused, match="FY2024"):
        j.parse(_file(2023), 2024)


def test_not_cp932_is_refused():
    with pytest.raises(j.Refused, match="not cp932"):
        j.parse(j.HEADER.encode(j.ENCODING) + b"\r\n\x81", 2023)


def test_each_slot_becomes_one_row_per_area_with_volumes_on_the_system_row_only():
    rows = j.parse(_file(2023), 2023)[:1]
    out = list(j.long_rows(rows))
    assert [r[2] for r in out] == list(j.AREAS)
    assert out[0][:4] == ("2023-04-01", "1", "system", "10.48") and out[0][4:] == (
        "17694200", "15655300", "13346500", "4992400", "1315100", "1037200", "715100")
    assert all(r[4:] == ("",) * len(j.VOLUMES) for r in out[1:]) and out[1][3] == "16.53"
    assert len(j.COLUMNS_SQL) == len(out[0]) + 3


def test_the_load_replaces_one_fiscal_year_in_one_transaction_and_checks_its_count():
    rows = j.parse(_file(2023), 2023)
    sql = j.load_script(2023, rows, "spot_summary_2023.csv", SHA_23, 7)
    assert sql.startswith("BEGIN;\nDELETE FROM public_data.jepx_spot WHERE delivery_date BETWEEN '2023-04-01' AND '2024-03-31';")
    assert f"<> {len(rows) * 10} THEN" in sql and sql.rstrip().endswith("COMMIT;")
    assert f"SET rows_loaded = {len(rows) * 10}, status = 'success' WHERE ingestion_id = 7" in sql
    assert "2023-04-01,1,hokkaido,16.53,,,,,,,,spot_summary_2023.csv," + SHA_23 + ",7" in sql


@pytest.mark.parametrize("args", [
    (2023, None, "spot_summary_2023.csv", SHA_23, 7),
    (2023, "rows", "spot_summary_2023.csv;", SHA_23, 7),
    (2023, "rows", "spot_summary_2023.csv", "x" * 64, 7),
    ("2023", "rows", "spot_summary_2023.csv", SHA_23, 7),
])
def test_the_load_refuses_input_that_is_not_plain(args):
    rows = j.parse(_file(2023), 2023)[:2]
    fy, r, name, sha, b = args
    with pytest.raises(j.Refused):
        j.load_script(fy, rows if r else [], name, sha, b)
    with pytest.raises(j.Refused):
        j.load_script(2023, rows, "spot_summary_2023.csv", SHA_23, 7, target="public_data.jepx_spot; DROP")


def _files():
    return {"spot_summary_2023.csv": (SHA_23, 175680), "spot_summary_2024.csv": (SHA_24, 175200)}


def _batch(bid, name, sha, rows, status="success", landed=None):
    return (str(bid), status, f"{name} sha256={sha}", str(rows), str(rows if landed is None else landed))


def test_a_load_that_stopped_part_way_resumes_after_the_file_it_loaded():
    done, left = j.resume_plan(_files(), [_batch(60, "spot_summary_2023.csv", SHA_23, 175680),
                                          _batch(61, "spot_summary_2024.csv", SHA_24, 0, status="failed")], "175680")
    assert done == {"spot_summary_2023.csv": 60} and left == ["spot_summary_2024.csv"]
    assert j.resume_plan(_files(), [], "0") == ({}, ["spot_summary_2023.csv", "spot_summary_2024.csv"])


@pytest.mark.parametrize("batches, table_rows, says", [
    ([_batch(60, "spot_summary_2023.csv", SHA_23, 175680)], "175681", "success batches account for"),
    ([_batch(61, "spot_summary_2024.csv", SHA_24, 0, "failed", 5)], "5", "still hold rows"),
    ([_batch(60, "spot_summary_2023.csv", SHA_23, 175680, landed=175679),
      _batch(62, "spot_summary_2024.csv", SHA_24, 0, landed=1)], "175680", "rows carry it"),
    ([_batch(60, "spot_summary_2023.csv", SHA_23, 175680), _batch(61, "spot_summary_2023.csv", SHA_23, 175680)],
     "351360", "two success batches"),
    ([_batch(60, "spot_summary_2023.csv", SHA_24, 175680)], "175680", "the pinned file is"),
    ([_batch(60, "spot_summary_2023.csv", SHA_23, 175200)], "175200", "gives 175680"),
    ([_batch(60, "spot_summary_2022.csv", SHA_23, 175200)], "175200", "not a file read"),
    ([("60", "success", None, "3", "3")], "3", "not a file read"),
])
def test_a_resume_is_refused_when_the_table_and_the_batches_disagree(batches, table_rows, says):
    with pytest.raises(j.Refused, match=says):
        j.resume_plan(_files(), batches, table_rows)


def test_the_retrieval_log_must_record_each_file_once_with_its_sha256(tmp_path):
    d = tmp_path.joinpath("data", *j.RAW)
    d.mkdir(parents=True)
    rec = {"requested_at": "2026-10-27T08:56:55+00:00", "status": 200, "saved_as": "spot_summary_2023.csv", "sha256": SHA_23}
    d.joinpath(j.RETRIEVALS).write_text(json.dumps(rec) + "\n", encoding="utf-8")
    assert j.retrieval_dates(tmp_path, {"spot_summary_2023.csv": SHA_23}) == {"spot_summary_2023.csv": "2026-10-27"}
    with pytest.raises(j.Refused, match="another sha256"):
        j.retrieval_dates(tmp_path, {"spot_summary_2023.csv": SHA_24})
    with pytest.raises(j.Refused, match="0 record"):
        j.retrieval_dates(tmp_path, {"spot_summary_2024.csv": SHA_24})


def test_a_load_without_the_write_opt_in_stops_before_reading_anything(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(j, "pinned_files", lambda root: pytest.fail("read a file before the opt-in"))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        j.main(["--load"])


def test_the_batch_insert_goes_on_stdin_not_the_command_line():
    """A long -c command can pass Windows' command-line limit (fit_area_tables, 2026-10-29)."""
    src = pathlib.Path(j.__file__).read_text(encoding="utf-8")
    load = src[src.index("    for name in left:"):src.index('if __name__ == "__main__":')]
    assert "RAW_INGESTION_SQL" in load and "db.text(" not in load
    assert j.RAW_INGESTION_SQL.startswith("INSERT INTO metadata.raw_ingestion")


def test_the_catalogue_row_states_the_terms_the_source_and_the_link_rule():
    assert "Japan Electric Power Exchange (JEPX)" in j.LICENSE and "https://www.jepx.jp/disclaimer/" in j.LICENSE
    assert "deep links refused" in j.LICENSE and "values unchanged" in j.LICENSE


def _pinned():
    """The pinned files from data/MANIFEST.yaml and the checkout that holds them (DT_DATA_DIR, else this checkout)."""
    manifest = (ROOT / "data" / "MANIFEST.yaml").read_text(encoding="utf-8")
    pins = {line.strip().split(": [")[0]: line.split(", ")[1].rstrip("]\n ")
            for line in manifest.splitlines() if line.startswith("  jepx/spot_summary/spot_summary_")}
    assert len(pins) == 2, "data/MANIFEST.yaml pins FY2023 and FY2024"
    base = pathlib.Path(os.environ.get("DT_DATA_DIR") or ROOT) / "data"
    return {rel: (base / rel, sha) for rel, sha in pins.items()}


def test_the_pinned_files_parse_as_profiled():
    found = {rel: p for rel, (p, _) in _pinned().items() if p.is_file()}
    if not found:
        pytest.skip("no checkout with the pinned JEPX files (set DT_DATA_DIR)")
    for rel, p in found.items():
        fy = int(rel[-8:-4])
        rows = j.parse(p.read_bytes(), fy)
        assert len(rows) == (366 if fy == 2023 else 365) * 48
        assert j.sha256(p.read_bytes()) == _pinned()[rel][1]


def test_each_area_code_is_tied_to_its_own_column_of_the_header():
    """The area names as JEPX writes them (in English: Hokkaido, Tohoku, Tokyo, Chubu, Hokuriku, Kansai, Chugoku,
    Shikoku, Kyushu), escaped. AREAS takes its order from them and HEADER is built from them, so a swapped pair is a
    header the file does not have (Validator, Zetrach-Solution/power-grid-dt-history#932)."""
    assert j.AREA_NAMES_JA == {
        "hokkaido": "\u5317\u6d77\u9053",
        "tohoku": "\u6771\u5317",
        "tokyo": "\u6771\u4eac",
        "chubu": "\u4e2d\u90e8",
        "hokuriku": "\u5317\u9678",
        "kansai": "\u95a2\u897f",
        "chugoku": "\u4e2d\u56fd",
        "shikoku": "\u56db\u56fd",
        "kyushu": "\u4e5d\u5dde",
    }
    assert j.AREAS == ("system", "hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku",
                      "kyushu") == ("system", *j.AREA_NAMES_JA)      # a dict compares without order; the tuple does not
    cols = j.HEADER.split(",")
    assert all(j.AREA_NAMES_JA[a] in cols[5 + i] for i, a in enumerate(j.AREAS) if a != "system")


def test_a_known_slot_of_the_pinned_file_lands_on_its_areas():
    """FY2024, 2025-03-31 slot 48, as the file has it: the market split, so Tokyo and Chubu differ (Validator, Zetrach-Solution/power-grid-dt-history#932)."""
    p = _pinned()["jepx/spot_summary/spot_summary_2024.csv"][0]
    if not p.is_file():
        pytest.skip("no checkout with the pinned JEPX files (set DT_DATA_DIR)")
    last = {r[2]: r[3] for r in j.long_rows(j.parse(p.read_bytes(), 2024)[-1:])}
    assert last == {"system": "13.09", "hokkaido": "13.52", "tohoku": "13.52", "tokyo": "13.52", "chubu": "12.57",
                    "hokuriku": "12.57", "kansai": "12.57", "chugoku": "12.57", "shikoku": "8.57", "kyushu": "12.57"}


def test_the_catalogue_row_quotes_every_value_so_an_apostrophe_cannot_end_a_string():
    """The notes once sat in the SQL as a hand-written literal with "area's" in it, which ends the string (Validator,
    Zetrach-Solution/power-grid-dt-history#932). Every value is now bound (dt.db.bind); the VALUES list must split into exactly its sixteen SQL literals."""
    import re
    sql = j.catalogue_sql([2024, 2023], 2, "2026-10-27")
    assert "'" in j.NOTES and "'" + j.NOTES.replace("'", "''") + "'" in sql
    values = sql[sql.index("VALUES(") + len("VALUES("):sql.index(")\nON CONFLICT")]
    literals = re.findall(r"'(?:[^']|'')*'", values)
    assert len(literals) == 16 and re.fullmatch(r"(?:'(?:[^']|'')*', )*'(?:[^']|'')*'", values)
    assert "'FY2023-FY2024 (2023-04-01 to 2025-03-31)'" in literals and "'2 files'" in literals


def test_the_volume_columns_keep_their_names_and_each_is_tied_to_its_own_header_column():
    """The table's columns are named from VOLUMES, and Platform's migration will create them under these names, so a
    rename here that the migration does not follow fails the first load on a missing column (Validator, Zetrach-Solution/power-grid-dt-history#932). Each
    name is also tied to the file's header column it is read from, by the source terms for sell, buy, bid, cleared and
    block (code points, so no CJK character sits in the code)."""
    assert j.VOLUMES == ("sell_bid_kwh", "buy_bid_kwh", "cleared_kwh", "block_sell_bid_kwh", "block_sell_cleared_kwh",
                         "block_buy_bid_kwh", "block_buy_cleared_kwh")
    assert j.COLUMNS_SQL == ("delivery_date", "slot", "area", "price_yen_per_kwh", *j.VOLUMES,
                             "source_file", "source_sha256", "load_batch_id")
    cols = j.HEADER.split(",")
    volume_cols = cols[2:5] + cols[-4:]                    # the three after the slot number, and the four block columns
    assert all(c.endswith("(kWh)") for c in volume_cols)
    assert not any(c.endswith("(kWh)") for c in cols[:2] + cols[5:-4])   # the date, the slot and the ten prices
    term = {"sell": chr(0x58F2), "buy": chr(0x8CB7), "bid": chr(0x5165) + chr(0x672D),
            "cleared": chr(0x7D04) + chr(0x5B9A), "block": "".join(map(chr, (0x30D6, 0x30ED, 0x30C3, 0x30AF)))}
    for name, col in zip(j.VOLUMES, volume_cols, strict=False):
        assert {w for w in term if w in name.split("_")} == {w for w, s in term.items() if s in col}, (name, col)
