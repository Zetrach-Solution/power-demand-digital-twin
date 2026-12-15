"""The key-number loader (db/pub/load_key_numbers.py): the rows it takes from docs/key_numbers.json, the comparison it makes, its guards. The SQL is run on a real Postgres by
PGDT_state/platform/key_numbers_rehearse.py; here the database is a recorder."""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_key_numbers as loader  # noqa: E402
import restore_check  # noqa: E402

from dt.db import bind  # noqa: E402

TAB = chr(9)
DOC = {"_provenance": {"x": 1}, "stations": {"headline": 5968, "decision_layer": 5964, "estimated": 6270, "registry_daicho": 6378}, "regions": 10,
       "capture_fy2024": {"within_10pct": 0.25, "note": "a b'q", "in_band_102_108": True}, "tiers": {"register": {"total": {"T1": 1278}, "by_area": {"TEPCO": {"T1": 1249}}, "basis": "register stations with an estimate"}}, "valid_tiers": {"T1_measured": 1}, "src_layers": {"z1": 1378}}


@pytest.fixture
def kn(tmp_path, monkeypatch):
    path = tmp_path / "kn.json"
    path.write_text(json.dumps(DOC), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    return path


class Db:
    def __init__(self, path, build=True, stray=(), tamper=None):
        rows, _ = loader.rows_of(path)
        self.rows, self.build, self.stray, self.tamper, self.scripts = rows, build, list(stray), tamper, []
        self.table = [[r["key"], r["value"], "\\N", r["file_sha256"]] for r in rows]                # before any script: the table as a correct earlier load left it

    def stored(self):
        """What the table holds: the rows of the COPY block of the last script that was sent (so a fault in what is sent shows in the read-back), with any tamper."""
        lines = []
        for key, value, _unit, sha in self.table:
            value = self.tamper.get(key, value) if self.tamper else value
            lines.append(f"stored\t{key}\t{value}\t{sha}")
        return "\n".join(lines) + "\n"

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                          # apply_pub.psql binds the same way
        if data is not None:
            text = data.decode("utf-8")
            self.scripts.append(text)
            if "FROM STDIN;" in text:
                self.table = [line.split("\t") for line in text.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0].split("\n") if line]
            return self.stored()
        if "FROM metadata.build_info" in sql:
            return "1\n" if self.build else "0\n"
        if "SELECT key FROM pub.key_number" in sql:
            return "\n".join(self.stray) + "\n"
        if "'stored'" in sql:
            return self.stored()
        raise AssertionError(sql)


def test_the_rows_are_the_flattened_leaves_as_text_in_byte_order_with_the_files_hash_and_provenance_left_out(kn):
    rows, flat = loader.rows_of(kn)
    assert [r["key"] for r in rows] == ["capture_fy2024.in_band_102_108", "capture_fy2024.within_10pct", "regions", "stations.decision_layer", "stations.headline", "tiers.register.by_area.TEPCO.T1", "tiers.register.total.T1"]
    assert {r["key"]: r["value"] for r in rows} == {"capture_fy2024.in_band_102_108": "True", "capture_fy2024.within_10pct": "0.25", "regions": "10",
                                                    "stations.decision_layer": "5964", "stations.headline": "5968", "tiers.register.by_area.TEPCO.T1": "1249", "tiers.register.total.T1": "1278"}
    assert {r["file_sha256"] for r in rows} == {loader.hashlib.sha256(kn.read_bytes()).hexdigest()} and "_provenance.x" not in flat


def test_a_null_or_a_list_leaf_stops(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"regions": None}), encoding="utf-8")
    with pytest.raises(SystemExit, match="not a number or a boolean"):
        loader.rows_of(path)
    path.write_text(json.dumps({"regions": "x\ty"}), encoding="utf-8")
    with pytest.raises(SystemExit, match="is text"):
        loader.rows_of(path)


def test_the_real_file_loads_every_published_leaf_and_the_comparison_of_restore_check_finds_nothing():
    rows, flat = loader.rows_of(REPO / "docs" / "key_numbers.json")
    stored = {r["key"]: r["value"] for r in rows}
    assert len(rows) == len(flat) > 20 and restore_check.compare(flat, stored) == ([], [], [])
    assert loader.problems(flat, rows, stored, {rows[0]["file_sha256"]}) == []


def test_the_dry_run_rehearses_and_rolls_back_and_the_apply_commits_and_reads_the_committed_table(kn, monkeypatch, capsys):
    db = Db(kn)
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--key-numbers", str(kn)]) == 0
    (script,) = db.scripts
    assert script.rstrip().endswith("ROLLBACK;") and "COPY kn_in" in script and script.startswith("BEGIN;")
    assert "dry run: nothing was written" in capsys.readouterr().out
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db2 = Db(kn)
    monkeypatch.setattr(apply_pub, "psql", db2)
    assert loader.main(["--run-id", "r1", "--key-numbers", str(kn), "--apply"]) == 0
    assert [s.rstrip().endswith(x) for s, x in zip(db2.scripts, ("ROLLBACK;", "COMMIT;"), strict=False)] == [True, True]
    assert "committed 7 key numbers" in capsys.readouterr().out


def test_a_value_that_differs_in_the_rehearsal_or_after_the_commit_stops(kn, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(kn, tamper={"stations.headline": "5967"}))
    with pytest.raises(SystemExit, match="(?s)rehearsal read back.*differs: stations.headline"):
        loader.main(["--run-id", "r1", "--key-numbers", str(kn), "--apply"])
    calls = {"n": 0}
    good, bad = Db(kn), Db(kn, tamper={"stations.headline": "5967"})

    def fake(name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            calls["n"] += 1
            return good.stored()
        return bad(name, sql, data, params=params) if (sql and "'stored'" in sql) else good(name, sql, data, params=params)
    monkeypatch.setattr(apply_pub, "psql", fake)
    with pytest.raises(SystemExit, match="COMMITTED, but"):
        loader.main(["--run-id", "r1", "--key-numbers", str(kn), "--apply"])


def test_no_build_record_or_a_stray_key_stops_before_any_write(kn, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for kwargs, message in (({"build": False}, "metadata.build_info"), ({"stray": ["old.key"]}, "not in the file")):
        db = Db(kn, **kwargs)
        monkeypatch.setattr(apply_pub, "psql", db)
        with pytest.raises(SystemExit, match=message):
            loader.main(["--run-id", "r1", "--key-numbers", str(kn), "--apply"])
        assert not db.scripts


def test_writing_modes_need_the_opt_in_the_container_and_a_strict_run_id_and_the_rollback_deletes_the_run(kn, monkeypatch):
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(["--run-id", "r1", mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(["--run-id", "r1", "--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run])
    db = Db(kn)
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert "DELETE FROM pub.key_number WHERE run_id = 'r1'" in script and script.rstrip().endswith("COMMIT;")


def test_the_held_back_figures_are_never_rows_and_a_key_in_neither_list_stops_the_load(kn, tmp_path):
    rows, flat = loader.rows_of(kn)
    keys = {r["key"] for r in rows}
    assert keys == set(flat) and not any(k.startswith(("stations.estimated", "stations.registry_daicho", "tiers.register.basis", "valid_tiers", "src_layers")) for k in keys)
    other = tmp_path / "new.json"
    other.write_text(json.dumps({**DOC, "brand_new": {"count": 1}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="neither KEY_NUMBERS_PUBLISHED nor KEY_NUMBERS_HELD_BACK.*'brand_new.count'"):
        loader.rows_of(other)


def test_the_two_lists_cover_the_real_file_and_nothing_held_back_is_published():
    from dt.core import disclosure_rules as dr
    _, flat = loader.rows_of(REPO / "docs" / "key_numbers.json")
    every = restore_check.flatten(json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8")))
    assert set(flat) == {k for k in every if dr.key_number_listed(k, dr.KEY_NUMBERS_PUBLISHED)} and 0 < len(flat) < len(every)
    assert not set(dr.KEY_NUMBERS_PUBLISHED) & set(dr.KEY_NUMBERS_HELD_BACK)
    assert {"stations.estimated", "stations.registry_daicho"} <= set(dr.KEY_NUMBERS_HELD_BACK) and not any(k.startswith(("valid_tiers.", "src_layers.", "stations.estimated", "stations.registry_daicho", "tiers.register.basis")) for k in flat)


def test_a_value_changed_in_what_is_sent_stops_the_rehearsal(kn, monkeypatch):
    real = loader.roster_loader.copy_block
    monkeypatch.setattr(loader.roster_loader, "copy_block", lambda rows, cols: real([{**r, "value": "0" if r["key"] == "stations.headline" else r["value"]} for r in rows], cols))
    monkeypatch.setattr(apply_pub, "psql", Db(kn))
    with pytest.raises(SystemExit, match="differs: stations.headline"):
        loader.main(["--run-id", "r1", "--key-numbers", str(kn)])


def test_no_string_leaf_of_the_real_file_is_a_row_and_the_maintainer_note_is_held_back():
    rows, flat = loader.rows_of(REPO / "docs" / "key_numbers.json")
    assert not [r for r in rows if not isinstance(flat[r["key"]], (int, float, bool))] and "capture_fy2024.note" not in flat
    every = restore_check.flatten(json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8")))
    assert isinstance(every["capture_fy2024.note"], str)                                                   # the note exists in the file, so the hold-back is doing something


def test_step_5_of_restore_check_compares_with_the_published_keys_only_so_a_correct_load_restores_clean():
    """Run with restore_check's own functions: the keys of the file that are held back are not in the table, and must not be reported missing."""
    path = REPO / "docs" / "key_numbers.json"
    rows, _ = loader.rows_of(path)
    stored = {r["key"]: r["value"] for r in rows}
    published = restore_check.published_leaves(path)
    assert restore_check.compare(published, stored) == ([], [], []) and 0 < len(published) < len(restore_check.flatten(json.loads(path.read_text(encoding="utf-8"))))
    missing, _, _ = restore_check.compare(restore_check.flatten(json.loads(path.read_text(encoding="utf-8"))), stored)
    assert missing                                                                              # the whole file would have failed it: the held-back keys are what is missing


def test_the_rows_carry_the_digest_of_the_lf_form_whether_the_checkout_is_crlf_or_lf(tmp_path):
    lf, crlf = tmp_path / "lf.json", tmp_path / "crlf.json"
    text = json.dumps(DOC, indent=2) + "\n"
    lf.write_bytes(text.encode("utf-8"))
    crlf.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    want = loader.hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert {r["file_sha256"] for r in loader.rows_of(lf)[0]} == {want} == {r["file_sha256"] for r in loader.rows_of(crlf)[0]}


def test_every_tier_placeholder_of_the_copy_is_a_published_row_of_the_real_file_and_the_basis_text_is_not():
    """22 `{kn:tiers...}` placeholders could not be filled while `tiers` was held back (the Validator's interim acceptance, 2026-10-28)."""
    import re
    rows, flat = loader.rows_of(REPO / "docs" / "key_numbers.json")
    keys = {r["key"] for r in rows}
    wanted = {m for f in (REPO / "docs" / "product" / "copy").glob("*.md") for m in re.findall(r"\{kn:(tiers\.[^}]+)\}", f.read_text(encoding="utf-8"))}
    assert wanted and wanted <= keys, sorted(wanted - keys)
    assert "tiers.register.basis" not in keys and not any(k.startswith("valid_tiers") for k in keys)
    assert sum(1 for k in keys if k.startswith("tiers.register.")) == 4 + 4 * len(flat_areas(flat))


def flat_areas(flat):
    return {k.split(".")[3] for k in flat if k.startswith("tiers.register.by_area.")}


def test_a_new_key_under_tiers_stops_the_load_and_the_held_back_list_lost_only_the_tier_counts(tmp_path):
    """Validator's conditions (2026-10-28): a key under `tiers` outside the two published prefixes and the basis still stops the load; nothing else left KEY_NUMBERS_HELD_BACK until the accuracy panel's unit and basis words were added (2026-11-07)."""
    from dt.core import disclosure_rules as dr
    other = tmp_path / "new.json"
    other.write_text(json.dumps({"regions": 10, "tiers": {"register": {"total": {"T1": 1}, "by_area": {"TEPCO": {"T1": 1}}, "basis": "words", "new_split": {"T1": 1}}}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="neither KEY_NUMBERS_PUBLISHED nor KEY_NUMBERS_HELD_BACK.*'tiers.register.new_split.T1'"):
        loader.rows_of(other)
    assert set(dr.KEY_NUMBERS_HELD_BACK) == {"stations.estimated", "stations.registry_daicho", "tiers.register.basis", "valid_tiers", "capture_fy2024.note", "src_layers",
                                              "validation_panel.units", "validation_panel.basis",
                                              "validation_panel.station_values",      # the accuracy panel's text keys (the unit and the three bases) and the few-comparison station scores, added with the panel rows
                                              "freshness"}      # the data-freshness rows, held until the Validator rules on the keys and the band edges
    assert {"tiers.register.total", "tiers.register.by_area"} <= set(dr.KEY_NUMBERS_PUBLISHED)
