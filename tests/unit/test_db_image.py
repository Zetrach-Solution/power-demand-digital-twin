"""db/Dockerfile, one recipe for every PostgreSQL major chosen by PG_MAJOR, and db/build_image.py, the module that fills its base from db/base_images.json and
builds the upgrade rehearsal's images for db/pub/restore_drill.py --build (#786).
Nothing here runs Docker. A production image on an end-of-life Debian base fails here after the day recorded below (#1124)."""
import datetime
import importlib.util
import json
import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db"))
import build_image  # noqa: E402

_spec = importlib.util.spec_from_file_location("image_digests", REPO / "conf" / "deploy" / "image_digests.py")
idg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(idg)

DOCKERFILE = (REPO / "db" / "Dockerfile").read_text(encoding="utf-8")
TABLE = json.loads((REPO / "db" / "base_images.json").read_text(encoding="utf-8"))
PLACEHOLDER = re.compile(r"FILL-ON|TODO|PLACEHOLDER|XXX|sha256:0{64}", re.I)


@pytest.mark.parametrize("major", ["16", "18"])
def test_each_major_builds_on_a_real_digest_from_the_table(major):
    args = build_image.build_args(major)
    assert args[:2] == ["--build-arg", f"PG_MAJOR={major}"] and args[2] == "--build-arg"
    base = args[3].removeprefix("BASE_IMAGE=")
    assert re.fullmatch(r"postgis/postgis:" + major + r"-[0-9.]+@sha256:[0-9a-f]{64}", base)
    assert set(base.rsplit(":", 1)[1]) != {"0"}, "an all-zero digest is a placeholder"


def test_no_entry_of_the_table_is_a_placeholder():
    assert set(TABLE) == {"16", "18"}
    for entry in TABLE.values():
        assert not PLACEHOLDER.search(json.dumps(entry))
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", entry["digest"]) and set(entry["digest"][7:]) != {"0"}
    assert not PLACEHOLDER.search(DOCKERFILE)
    assert not PLACEHOLDER.search((REPO / "db" / "pgbackrest" / "Dockerfile").read_text(encoding="utf-8"))


def test_a_plain_build_is_the_16_image_of_the_table():
    """The Dockerfile's defaults are the table's 16 entry, so a plain build (build_bundle's pgdt-pubdb) and its recorded provenance stay 16."""
    defaults = dict(m.groups() for m in re.finditer(r"^ARG (\w+)=(\S+)$", DOCKERFILE.split("\nFROM ", 1)[0], re.M))
    assert defaults == {"PG_MAJOR": "16", "BASE_IMAGE": build_image.base_image("16")}
    assert idg.base_images(DOCKERFILE, "db/Dockerfile") == [build_image.base_image("16")]
    assert re.findall(r"^FROM\s+(.+)$", DOCKERFILE, re.M) == ["${BASE_IMAGE} AS server", "server AS upgrade", "server"]


def test_the_build_command_names_the_target_and_never_uses_the_cache():
    cmd = build_image.command("18", "pgdt-pg-upgrade:16-to-18", "upgrade")
    assert cmd[:3] == ["docker", "build", "--no-cache"]
    assert cmd[cmd.index("--target") + 1] == "upgrade" and cmd[cmd.index("-t") + 1] == "pgdt-pg-upgrade:16-to-18"
    assert cmd[-3:] == ["-f", str(REPO / "db" / "Dockerfile"), str(REPO / "db")]
    assert "--target" not in build_image.command("18", "t")


def test_a_major_the_table_does_not_have_or_a_placeholder_digest_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="no entry for PostgreSQL 17"):
        build_image.base_image("17")
    bad = tmp_path / "base_images.json"
    bad.write_text(json.dumps({"18": {"image": "postgis/postgis:18-3.7", "digest": "sha256:" + "0" * 64}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="not a real sha256 digest"):
        build_image.base_image("18", bad)
    bad.write_text(json.dumps({"18": {"image": "postgis/postgis:18-3.7", "digest": "sha256:abc"}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="not a real sha256 digest"):
        build_image.base_image("18", bad)


def test_the_rehearsal_builds_the_server_then_the_upgrade_target_then_pgbackrest_on_the_server():
    server, upgrade, pgbackrest = build_image.rehearsal_commands("18", "pgdt-pg-upgrade:16-to-18", "pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest2.60.0")
    assert server == build_image.command("18", "pgdt-postgis-h3:18-3.7-h3.4.2.3")
    assert upgrade == build_image.command("18", "pgdt-pg-upgrade:16-to-18", "upgrade")
    assert pgbackrest == ["docker", "build", "--no-cache", "--build-arg", "BASE=pgdt-postgis-h3:18-3.7-h3.4.2.3", "-t",
                          "pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest2.60.0", "-f", str(REPO / "db" / "pgbackrest" / "Dockerfile"), str(REPO / "db" / "pgbackrest")]
    for new_image in ("pgdt-postgis-h3:18-3.7-h3.4.2.3", "pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3", "pgbackrest2.60.0", "x:18-a-pgbackrest@sha256:ab"):
        with pytest.raises(SystemExit, match="is not <name>:18-<versions>-pgbackrest<v>"):
            build_image.rehearsal_commands("18", "pgdt-pg-upgrade:16-to-18", new_image)


def test_build_prints_and_runs_each_command_in_order_and_stops_at_the_first_failure(capsys, monkeypatch):
    ran = []
    monkeypatch.setattr(build_image.subprocess, "run", lambda cmd, **k: ran.append(cmd) or build_image.subprocess.CompletedProcess(cmd, 0))
    cmds = build_image.rehearsal_commands("18", "pgdt-pg-upgrade:16-to-18", "pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest2.60.0")
    build_image.build(cmds)
    assert ran == cmds
    out = capsys.readouterr().out
    assert out.count("$ docker build --no-cache") == 3 and "BASE_IMAGE=postgis/postgis:18-3.7@sha256:" in out
    ran.clear()
    monkeypatch.setattr(build_image.subprocess, "run", lambda cmd, **k: ran.append(cmd) or build_image.subprocess.CompletedProcess(cmd, 1 if "--target" in cmd else 0))
    with pytest.raises(SystemExit, match="docker build of pgdt-pg-upgrade:16-to-18 failed"):
        build_image.build(cmds)
    assert ran == cmds[:2]


# ---- no production image on an end-of-life Debian base (#1124)

# Debian releases whose support has ended, LTS included (https://wiki.debian.org/LTS, read 2026-12-15): buster's LTS ended 2024-06-30 and
# bullseye's 2026-08-31. A base on one of them receives no security patches.
END_OF_LIFE = {"buster": datetime.date(2024, 6, 30), "bullseye": datetime.date(2026, 8, 31)}
KNOWN_RELEASES = {*END_OF_LIFE, "bookworm", "trixie"}
# The last day a production image may still stand on an end-of-life base. bullseye carries the 16 image of the warehouse of record until the
# PostgreSQL 18 cut (RUNBOOK, "Upgrading the warehouse of record to PostgreSQL 18"). The project lead sets this date on merge; moving it
# later is the lead's decision, recorded in the pull request that moves it.
ALLOWED_UNTIL = {"bullseye": datetime.date(2027, 1, 31)}
PGBACKREST_DOCKERFILE = (REPO / "db" / "pgbackrest" / "Dockerfile").read_text(encoding="utf-8")


def end_of_life_bases(table, pgbackrest_dockerfile, today):
    """(where, release) of each production image base on an end-of-life Debian release past its allowed day: every entry of db/base_images.json
    (the images db/Dockerfile builds: 16 the record's, 18 the default of a new environment) and every release arm of db/pgbackrest/Dockerfile."""
    found = [(f"db/base_images.json {major}", entry["debian"]) for major, entry in sorted(table.items())]
    arms = sorted(set(re.findall(r"^\s+(\w+)\)", pgbackrest_dockerfile, re.M)) & KNOWN_RELEASES)   # each release once (the build and final stages)
    found += [("db/pgbackrest/Dockerfile", release) for release in arms]
    return [(where, r) for where, r in found if r in END_OF_LIFE and today > ALLOWED_UNTIL.get(r, END_OF_LIFE[r])]


def test_every_base_names_a_known_debian_release_and_the_pins_agree():
    assert {entry["debian"] for entry in TABLE.values()} <= KNOWN_RELEASES
    assert TABLE["16"]["debian"] == "bullseye" and "pgdg11" in DOCKERFILE, "the 16 pins are PGDG's Debian 11 builds"
    assert TABLE["18"]["debian"] == "trixie" and "postgis/postgis:18-3.7 on Debian 13 (trixie)" in DOCKERFILE
    assert {"bullseye", "trixie"} <= set(re.findall(r"^\s+(\w+)\)", PGBACKREST_DOCKERFILE, re.M))


def test_no_production_image_stands_on_an_end_of_life_base_past_its_allowed_day():
    """Fails on the day after ALLOWED_UNTIL while any production image still names an end-of-life base: the fix is the upgrade, then the
    16 entry and the bullseye arm removed, never a later date without the lead."""
    assert end_of_life_bases(TABLE, PGBACKREST_DOCKERFILE, datetime.date.today()) == []


def test_the_end_of_life_check_bites_the_day_after_the_allowed_day():
    last = ALLOWED_UNTIL["bullseye"]
    assert end_of_life_bases(TABLE, PGBACKREST_DOCKERFILE, last) == []
    assert end_of_life_bases(TABLE, PGBACKREST_DOCKERFILE, last + datetime.timedelta(days=1)) == [
        ("db/base_images.json 16", "bullseye"), ("db/pgbackrest/Dockerfile", "bullseye")]
    buster = {"15": {"debian": "buster"}, "18": {"debian": "trixie"}}
    assert end_of_life_bases(buster, "", datetime.date(2024, 7, 1)) == [("db/base_images.json 15", "buster")], "no allowance: its own end"
    assert end_of_life_bases({"18": {"debian": "trixie"}}, "      trixie) exit 0 ;; \\\n", last + datetime.timedelta(days=1)) == []


def test_build_image_is_a_module_and_the_restore_drill_is_its_entry_point():
    """No new runnable script (the entry-point hook's rule of 2026-11-30): the builds are reached through db/pub/restore_drill.py --build."""
    text = (REPO / "db" / "build_image.py").read_text(encoding="utf-8")
    assert "__main__" not in text and "argparse" not in text
    drill = (REPO / "db" / "pub" / "restore_drill.py").read_text(encoding="utf-8")
    assert "build_image.rehearsal_commands(" in drill and "build_image.build(" in drill and '"--build"' in drill
