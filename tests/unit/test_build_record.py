"""The build record of the publication database (dt/publish/build_record.py) and its loader (db/pub/load_build_record.py).
The SQL is run on a real Postgres by PGDT_state/platform/record_rehearse.py; here the database is a recorder."""
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_build_record as loader  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import build_record as br  # noqa: E402

AREAS = ("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")
CHANGELOG = chr(10).join(["# Changelog: estimate", "", "## [Unreleased]", "", "### Run ids", "", "| area | run id |", "|---|---|"]
                         + [f"| {a} | `run_{a.lower()}` |" for a in AREAS]
                         + ["", "### Baseline", "the frozen database", "", "## [estimate-0.6.4] - 2026-06-01", "", "released", "", "## [estimate-0.6.5] - never released", "",
                            "held in the frozen database", ""])
SHA = "a" * 40
H64 = "b" * 64
VALUES = "# a comment\nBEGIN\nSET\nlong_feeder_radius_km|4|km\nlong_feeder_stations|5968|stations\nno_unit_row|7|\nROLLBACK\n"


def test_the_values_file_is_read_line_by_line_and_the_psql_chatter_is_skipped():
    assert br.parse_values(VALUES) == [("long_feeder_radius_km", "4", "km"), ("long_feeder_stations", "5968", "stations"), ("no_unit_row", "7", None)]


@pytest.mark.parametrize("text, message", [("a|1|u\nthis is not a value\n", "line 2"), ("a|1|u\na|2|u\n", "appears twice"), ("a||u\n", "line 1"), ("a|1\n", "line 1"),
                                           ("1bad|1|u\n", "line 1"), ("", "no build value"), ("# only a comment\nBEGIN\n", "no build value")])
def test_a_line_that_is_not_a_build_value_a_repeat_or_an_empty_file_stops(text, message):
    with pytest.raises(SystemExit, match=message):
        br.parse_values(text)


def test_the_operators_capture_footer_is_accepted_only_with_exit_code_zero():
    ok = "a|1|u\n\n--- stderr (NOTICE lines) ---\n\nrc 0\n"
    assert br.parse_values(ok) == [("a", "1", "u")]
    for bad in ("a|1|u\n--- stderr ---\nrc 3\n", "a|1|u\n--- stderr ---\n"):
        with pytest.raises(SystemExit, match="exit code"):
            br.parse_values(bad)


def test_the_recorded_values_file_of_the_operator_parses():
    rows = br.parse_values((REPO / "db" / "pub" / "build_values_out_2026-10-22.txt").read_text(encoding="utf-8"))
    names = {n for n, _, _ in rows}
    assert "long_feeder_stations" in names and "capacity_both_stations" in names and len(rows) == len(names) > 50


def test_the_definitions_add_the_named_choice_in_byte_order_and_a_name_in_both_stops():
    rows = br.definitions(br.parse_values(VALUES))
    assert [r["name"] for r in rows] == sorted(r["name"] for r in rows)
    assert {"name": "opening_finding_margin_pp", "value": "2", "unit": "percentage points"} in rows
    with pytest.raises(SystemExit, match="named definition"):
        br.definitions([("opening_finding_margin_pp", "3", "pp")])


VERSION = "national_estimate.3"  # what champion_provenance gives: the registered model's name and version


def test_the_info_checks_its_hashes_and_version():
    assert br.info("r1", SHA, VERSION, H64, H64)["main_sha"] == SHA
    for bad in (("r1", "abc", "v", H64, H64), ("r1", SHA, "v", "xyz", H64), ("r1", SHA, "v", H64, "z" * 64), ("r1", SHA, "bad version'", H64, H64)):
        with pytest.raises(SystemExit):
            br.info(*bad)


# ---- the loader ---------------------------------------------------------------------------------------------------------------------------------
class Db:
    """Answers the loader's questions; the read-back is whatever `lines` is (the rule's lines, or a tampered copy)."""

    def __init__(self, lines=None, existing=None, busy=(), defs=None):
        """`lines` None: the table holds what the last script sent (read from its COPY block and its info row), so a fault in what is sent shows in the read-back."""
        self.defs, self.echo = defs, lines is None
        self.lines, self.existing, self.busy, self.scripts = lines or [], existing, list(busy), []

    @staticmethod
    def sent(text):
        def block(table):
            body = text.split(f"COPY {table} ", 1)[1].split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
            return [line.split("\t") for line in body.split("\n") if line]
        info = text.split("VALUES (", 1)[1].split(", now())", 1)[0].replace("'", "").split(", ")
        return ["info\t" + "\t".join(info)] + ["definition\t" + "\t".join(r) for r in block("bd_in")]

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            if self.echo and "COPY bd_in" in self.scripts[-1]:
                self.lines = self.sent(self.scripts[-1])
            return "\n".join(self.lines) + "\n"
        if sql.startswith("SELECT concat_ws(chr(9), name, value"):
            held = self.defs or []                                   # a first load: the run holds no definitions yet
            return "\n".join(held) + "\n"
        if "name = ANY" in sql:
            return "\n".join(self.lines) + "\n"                             # the committed read-back
        if "FROM metadata.build_info WHERE" in sql:
            return (self.existing or "") + "\n"
        if "information_schema.columns" in sql:
            own = ("" if "AND table_name NOT IN ('area', 'service_area', 'frames', 'finding', 'lens_frame', 'lens_unit', 'station_rank', 'station_rank_strict',"
                   " 'station_typical', 'station_mean', 'station_series', 'station_headroom', 'headroom_load', 'headroom_flags')" in sql   # the rollback deletes
                   else "pub\tarea\npub\tfinding\npub\tframes\npub\tlens_frame\npub\tlens_unit\npub\tservice_area\npub_internal\tfinding\n"  # these itself (#1549 to #1671)
                        "pub\tstation_mean\npub\tstation_rank\npub\tstation_series\npub\tstation_typical\npub_internal\tstation_rank_strict\n"
                        "pub\tstation_headroom\npub\theadroom_load\npub\theadroom_flags\n")
            return own + "pub\tstation\n"
        if sql.startswith("SELECT count(*)"):
            return ("1" if any('"' + b.replace(".", '"."') + '"' in sql for b in self.busy) else "0") + "\n"      # the table as a quoted identifier
        raise AssertionError(sql)


@pytest.fixture
def files(tmp_path, monkeypatch):
    (tmp_path / "values.txt").write_text(VALUES, encoding="utf-8")
    (tmp_path / "tier.json").write_bytes(b"{\r\n}\r\n")             # CRLF on purpose: the key numbers must be hashed by their LF form, the tier notes as they sit
    (tmp_path / "kn.json").write_bytes(b"{\r\n}\r\n")
    (tmp_path / "changelog.md").write_text(CHANGELOG, encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(br, "champion_provenance", lambda engine, client=None: (SHA, VERSION) if engine == "national_estimate" else None)
    args = ["--run-id", "r1", "--values", str(tmp_path / "values.txt"), "--tier-notes", str(tmp_path / "tier.json"), "--key-numbers", str(tmp_path / "kn.json"),
            "--changelog", str(tmp_path / "changelog.md")]                    # the engine: the registry's champion, national_estimate
    info = br.info("r1", SHA, VERSION, br.file_sha256(tmp_path / "tier.json"), br.file_sha256(tmp_path / "kn.json", "lf"))
    want = loader.expected_lines(info, br.definitions(br.parse_values(VALUES), CHANGELOG))
    return args, info, want


def test_the_dry_run_rehearses_in_one_transaction_that_it_rolls_back(files, monkeypatch, capsys):
    args, _, want = files
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args) == 0
    (script,) = db.scripts
    assert script.rstrip().endswith("ROLLBACK;") and "COMMIT;\n" not in script.replace("ON COMMIT DROP;\n", "") and script.startswith("BEGIN;")
    assert "COPY bd_in (name, value, unit) FROM STDIN;" in script and "pub.area" not in script          # the areas are dbt's (#1549)
    out = capsys.readouterr().out
    assert "10 build definitions (5 named, 2 from the changelog), main" in out and "dry run: nothing was written" in out


def test_the_apply_commits_and_reads_the_committed_rows_back(files, monkeypatch, capsys):
    args, _, want = files
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args + ["--apply"]) == 0
    assert [s.rstrip().endswith(x) for s, x in zip(db.scripts, ("ROLLBACK;", "COMMIT;"), strict=False)] == [True, True]
    assert "committed the build record, read back equal" in capsys.readouterr().out


def test_a_read_back_that_differs_stops_in_the_rehearsal_and_after_the_commit(files, monkeypatch):
    args, _, want = files
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    tampered = [line.replace("long_feeder_stations\t5968", "long_feeder_stations\t5967") for line in want]
    monkeypatch.setattr(apply_pub, "psql", Db(tampered))
    with pytest.raises(SystemExit, match="rehearsal read back"):
        loader.main(args + ["--apply"])
    after = {"n": 0}

    def fake(name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            after["n"] += 1
            return "\n".join(want) + "\n"
        return Db(tampered)(name, sql, data, params=params)
    monkeypatch.setattr(apply_pub, "psql", fake)
    with pytest.raises(SystemExit, match="COMMITTED, but"):
        loader.main(args + ["--apply"])


def test_a_run_already_recorded_with_different_content_stops_before_any_write(files, monkeypatch):
    args, info, want = files
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    other = Db(None, existing="\t".join(["r1", "c" * 40, VERSION, info["tier_notes_sha256"], info["key_numbers_sha256"]]))
    monkeypatch.setattr(apply_pub, "psql", other)
    with pytest.raises(SystemExit, match="different content"):
        loader.main(args + ["--apply"])
    assert not other.scripts
    same = Db(None, existing="\t".join(info[c] for c in ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")))
    monkeypatch.setattr(apply_pub, "psql", same)
    assert loader.main(args + ["--apply"]) == 0


def test_writing_modes_need_the_opt_in_the_container_and_a_strict_run_id(files, monkeypatch):
    args, _, _ = files
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(args + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(args + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + args[2:])
    with pytest.raises(SystemExit, match="are required"):
        loader.main(["--run-id", "r1"])


def test_the_rollback_is_refused_while_any_other_table_of_the_run_holds_rows(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    busy = Db([], busy=["pub.station"])                                           # the roster's rows hold the rollback
    monkeypatch.setattr(apply_pub, "psql", busy)
    with pytest.raises(SystemExit, match=r"\(pub\.station\).*removes the record, the run's headroom \(pub\.station_headroom, pub\.headroom_load, pub\.headroom_flags\), "
                                         r"its areas \(pub\.area\), its service areas \(pub\.service_area\), its frames "
                                         r"\(pub\.frames\), its findings \(pub\.finding, pub_internal\.finding\), its lenses \(pub\.lens_frame, pub\.lens_unit\), its ranks "
                                         r"\(pub\.station_rank, pub_internal\.station_rank_strict\), its typical days \(pub\.station_typical\) and its series "
                                         r"\(pub\.station_mean, pub\.station_series\)"):
        loader.main(["--run-id", "r1", "--rollback"])
    assert not busy.scripts
    free = Db([], busy=["pub.area", "pub.service_area", "pub.frames", "pub.finding", "pub_internal.finding", "pub.lens_frame", "pub.lens_unit", "pub.station_rank",
                        "pub_internal.station_rank_strict", "pub.station_typical", "pub.station_mean", "pub.station_series", "pub.station_headroom",
                        "pub.headroom_load", "pub.headroom_flags"])               # not busy: pub_build_w deletes none, so this rollback removes them
    monkeypatch.setattr(apply_pub, "psql", free)                                  # (#1549, #1580, #1591, #1605, #1609, #1613, #1671)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = free.scripts
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;") and "DELETE FROM metadata.build_info WHERE run_id = 'r1'" in script
    assert (script.index("DELETE FROM pub.station_headroom WHERE run_id = 'r1'") < script.index("DELETE FROM pub.headroom_load WHERE run_id = 'r1'")  # built on the
            < script.index("DELETE FROM pub.headroom_flags WHERE run_id = 'r1'") < script.index("DELETE FROM pub.station_rank "))                         # roster: first
    assert (script.index("DELETE FROM pub.station_rank WHERE run_id = 'r1'") < script.index("DELETE FROM pub_internal.station_rank_strict WHERE run_id = 'r1'")  # built on
            < script.index("DELETE FROM pub.station_typical WHERE run_id = 'r1'") < script.index("DELETE FROM pub.station_mean WHERE run_id = 'r1'")     # the series,
            < script.index("DELETE FROM pub.station_series WHERE run_id = 'r1'") < script.index("DELETE FROM pub.lens_frame "))                          # so first
    assert script.index("DELETE FROM pub.lens_frame WHERE run_id = 'r1'") < script.index("DELETE FROM pub.lens_unit WHERE run_id = 'r1'") < script.index("DELETE FROM pub.finding ")
    assert script.index("DELETE FROM pub.finding WHERE run_id = 'r1'") < script.index("DELETE FROM pub_internal.finding WHERE run_id = 'r1'") < script.index("DELETE FROM pub.frames ")
    assert (script.index("DELETE FROM pub.frames WHERE run_id = 'r1'") < script.index("DELETE FROM pub.service_area WHERE run_id = 'r1'")    # the frames are built on the
            < script.index("DELETE FROM pub.area WHERE run_id = 'r1'") < script.index("DELETE FROM metadata.build_info"))                  # service areas' unit order


def test_a_re_run_that_would_leave_a_definition_the_new_values_lack_or_change_another_stops(files, monkeypatch):
    args, info, want = files
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    tab = chr(9)
    held = [line.split(tab, 1)[1] for line in want if line.startswith("definition" + tab)]
    first = held[0].split(tab)
    changed = tab.join([first[0], "999"] + first[2:])
    for defs, message in ((held + ["share_x" + tab + "1" + tab + chr(92) + "N"], r"1 that the new values do not have, first \['share_x'\]"),
                          ([changed] + held[1:], "1 with another value")):
        db = Db(None, existing=tab.join(info[c] for c in ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")), defs=defs)
        monkeypatch.setattr(apply_pub, "psql", db)
        with pytest.raises(SystemExit, match=message):
            loader.main(args + ["--apply"])
        assert not db.scripts


def test_a_definition_value_changed_in_what_is_sent_stops_the_rehearsal(files, monkeypatch):
    args, _, _ = files
    real = loader.apply_pub.copy_block
    monkeypatch.setattr(loader.apply_pub, "copy_block", lambda rows, cols: real([{**r, "value": "1"} if r.get("name") == "long_feeder_stations" else r for r in rows], cols))
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="rehearsal read back"):
        loader.main(args)


def test_definitions_the_later_loaders_wrote_into_the_run_do_not_stop_a_re_run(files, monkeypatch, capsys):
    args, info, want = files
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    tab = chr(9)
    held = [line.split(tab, 1)[1] for line in want if line.startswith("definition" + tab)]
    later = [n + tab + "1" + tab + chr(92) + "N" for n in ("frames_units", "frames_hourly_units", "station_primary_kv_nulls", "service_area_tolerance_deg")]
    db = Db(None, existing=tab.join(info[c] for c in ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")), defs=held + later)
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args + ["--apply"]) == 0
    assert "committed the build record" in capsys.readouterr().out


# ---- the champion's commit and version (decision 0082 point 2, #1241) ----------------------------------------------------------------------------
@pytest.fixture()
def registry(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    client = mlflow.MlflowClient(tracking_uri=uri, registry_uri=uri)
    exp = client.create_experiment("toy", artifact_location=(tmp_path / "artifacts").as_uri())

    def champion(name, git_sha=SHA):
        run = client.create_run(exp, tags={"mlflow.source.git.commit": git_sha} if git_sha else {})
        client.create_registered_model(name)
        version = client.create_model_version(name, f"runs:/{run.info.run_id}/model", run_id=run.info.run_id)
        client.set_registered_model_alias(name, "champion", version.version)
        return version

    yield client, champion
    mlflow.set_registry_uri(None)


def test_the_commit_and_the_version_are_the_champions_read_through_the_alias(registry):
    client, champion = registry
    champion("toy-engine")
    assert br.champion_provenance("toy-engine", client) == (SHA, "toy-engine.1")
    sha, version = br.champion_provenance("toy-engine", client)
    assert br.info("r1", sha, version, H64, H64)["estimate_version"] == "toy-engine.1"


def test_no_champion_or_a_champion_whose_run_records_no_commit_stops(registry):
    client, champion = registry
    with pytest.raises(SystemExit, match="does not resolve"):
        br.champion_provenance("nothing-registered", client)
    champion("no-commit", git_sha=None)
    with pytest.raises(SystemExit, match="records no full commit hash"):
        br.champion_provenance("no-commit", client)


def test_the_loader_records_the_champions_commit_and_version_and_takes_none_by_hand(files, monkeypatch):
    args, info, _ = files
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args) == 0
    sent = Db.sent(db.scripts[0])[0].split("\t")
    assert sent[2:4] == [SHA, VERSION]
    for gone in ("--main-sha", "--estimate-version"):
        with pytest.raises(SystemExit):
            loader.main(args + [gone, "x"])


def test_the_definitions_carry_the_run_ids_and_the_changelog_hash_derived_from_the_changelog():
    rows = {r["name"]: r for r in br.definitions(br.parse_values(VALUES), CHANGELOG)}
    ids = rows["estimate_run_ids"]["value"].split(";")
    assert ids == [f"{a}=run_{a.lower()}" for a in sorted(AREAS)] and len(ids) == 10
    import hashlib
    assert rows["estimate_changelog_sha256"]["value"] == hashlib.sha256(CHANGELOG.encode("utf-8")).hexdigest()
    assert rows["headroom_claim_id"]["value"] == "headroom-indicative" and "estimate-" not in rows["headroom_claim"]["value"]
    assert {n: rows[n]["value"] for n in ("opening_finding_margin_pp", "opening_finding_agreed", "share_below_zero_rule_agreed")} == {
        "opening_finding_margin_pp": "2", "opening_finding_agreed": "1", "share_below_zero_rule_agreed": "1"}
    with pytest.raises(SystemExit, match="named definition"):
        br.definitions([("estimate_run_ids", "x", None)], CHANGELOG)
    with pytest.raises(SystemExit):
        br.definitions(br.parse_values(VALUES), CHANGELOG.replace("| TEPCO | `run_tepco` |", "| TEPCO | `run_tepco` |" + chr(10) + "| TEPCO | `x` |"))        # an area twice stops in the changelog parser


def test_a_claim_text_that_names_an_estimate_tag_is_refused(monkeypatch):
    br.refuse_tag_in_text("headroom_claim", "A screening value built on this project's estimated hourly net flow.")
    for bad in ("Built on estimate-0.6.5.", "see estimate-1.0.0 for the basis"):
        with pytest.raises(SystemExit, match="names the estimate tag"):
            br.refuse_tag_in_text("headroom_claim", bad)
    monkeypatch.setitem(br.NAMED, "headroom_claim", ("Indicative headroom, as in estimate-0.6.5.", None))
    with pytest.raises(SystemExit, match="names the estimate tag"):
        br.definitions(br.parse_values(VALUES), CHANGELOG)


def test_the_claim_line_is_the_validators_amended_wording_word_for_word():
    # PGDT_state/validator/headroom_claim_text_2026-10-23.md, amended after Zetrach-Solution/power-grid-dt-history#850
    assert br.NAMED["headroom_claim"][0] == (
        "Indicative headroom is a screening value from each substation's operating capacity and this project's "
        "estimated hourly net flow; it is not an engineering study and not the available capacity a utility publishes.")


def test_a_crlf_checkout_and_the_lf_blob_have_one_file_digest_and_a_binary_file_is_hashed_as_it_is(tmp_path):
    lf, crlf, binary = tmp_path / "lf.json", tmp_path / "crlf.json", tmp_path / "b.bin"
    lf.write_bytes(b'{\n  "a": 1\n}\n')
    crlf.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')
    assert br.file_sha256(crlf, "lf") == br.file_sha256(lf, "lf") and br.file_sha256(crlf) != br.file_sha256(lf)      # the default is the bytes: the tier notes are not in git
    binary.write_bytes(b"\x00\r\n\x01")
    assert br.file_sha256(binary, "lf") ==__import__("hashlib").sha256(b"\x00\r\n\x01").hexdigest()


def test_the_loader_digests_the_key_numbers_by_their_lf_form_and_the_tier_notes_by_their_bytes(tmp_path):
    lf, crlf = tmp_path / "lf.json", tmp_path / "crlf.json"
    lf.write_bytes(b'{\n  "a": 1\n}\n')
    crlf.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')
    tier_lf, key_lf = loader.file_digests(lf, lf)
    tier_crlf, key_crlf = loader.file_digests(crlf, crlf)
    assert key_lf == key_crlf                                  # one key_numbers_sha256 from either checkout
    assert tier_lf != tier_crlf                                # the tier notes stay the bytes digest
    assert tier_crlf == br.file_sha256(crlf) and key_crlf == br.file_sha256(lf)


def test_the_info_the_loader_sends_carries_the_lf_digest_of_a_crlf_key_numbers_file(files, monkeypatch):
    args, info, _ = files
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args) == 0
    sent = Db.sent(db.scripts[0])[0].split("\t")
    assert sent[-1] == info["key_numbers_sha256"] and sent[-2] == info["tier_notes_sha256"] and sent[-1] != sent[-2]
