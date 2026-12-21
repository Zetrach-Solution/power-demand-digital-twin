"""db/Dockerfile, one recipe for every PostgreSQL major chosen by PG_MAJOR, and db/build_image.py, the module that fills its base from db/base_images.json and
builds the upgrade rehearsal's images for db/pub/restore_drill.py --build (#786).
Nothing here runs Docker."""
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


def test_a_plain_build_is_the_18_image_of_the_table():
    """The Dockerfile's defaults are the table's 18 entry, so a plain build (build_bundle's pgdt-pubdb) and its recorded provenance are 18 (#1357)."""
    defaults = dict(m.groups() for m in re.finditer(r"^ARG (\w+)=(\S+)$", DOCKERFILE.split("\nFROM ", 1)[0], re.M))
    assert defaults == {"PG_MAJOR": "18", "BASE_IMAGE": build_image.base_image("18")}
    assert idg.base_images(DOCKERFILE, "db/Dockerfile") == [build_image.base_image("18")]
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


def test_build_image_is_a_module_and_the_restore_drill_is_its_entry_point():
    """No new runnable script (the entry-point hook's rule of 2026-11-30): the builds are reached through db/pub/restore_drill.py --build."""
    text = (REPO / "db" / "build_image.py").read_text(encoding="utf-8")
    assert "__main__" not in text and "argparse" not in text
    drill = (REPO / "db" / "pub" / "restore_drill.py").read_text(encoding="utf-8")
    assert "build_image.rehearsal_commands(" in drill and "build_image.build(" in drill and '"--build"' in drill
