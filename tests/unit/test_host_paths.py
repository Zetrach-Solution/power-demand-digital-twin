"""Host settings (Zetrach-Solution/power-grid-dt-history#1841): dt/paths.py and conf/deploy/host_env.sh.

A folder outside the repository is asked for by the name of its setting and comes from the environment or the host env file, never
from a literal. The pre-commit hook no-host-path keeps literals out (#880); tests/unit/test_precommit_hooks.py plants each form of one.
"""
import os
import pathlib
import subprocess
import sys

import pytest
from bash_support import usable_bash

REPO = pathlib.Path(__file__).resolve().parents[2]
from dt import paths  # noqa: E402

# ---- dt/paths.py: the environment, then the host env file, then a refusal ------------------------------------------------------------

def test_every_setting_the_code_asks_for_is_in_the_template_with_a_meaning():
    text = paths.TEMPLATE.read_text(encoding="utf-8")
    names = paths.names()
    assert len(names) == len(set(names)) >= 10
    for line in text.splitlines():
        if line.split("=", 1)[0] in names:
            name, rest = line.split("=", 1)
            assert rest.split("#", 1)[0].strip() == "", f"{name}: the template holds names only, never a value"
            assert len(rest.split("#", 1)[1].strip()) > 40, f"{name}: no meaning given"


def test_the_environment_wins_then_the_host_env_file_then_a_refusal_that_names_the_setting(tmp_path):
    host_env = tmp_path / "host.env"
    host_env.write_text("\ufeff# this host\r\nDT_BACKUP_DIR = ignored, not NAME=value\r\nDT_KEYCLOAK_BACKUP_DIR=E:\\keycloak\\backup   # a comment\r\n"
                        "DT_PUB_BACKUP_DIR=   # empty is unset\r\nDT_WATCHDOG_DIR=/srv/first\nDT_WATCHDOG_DIR=/srv/last\n", encoding="utf-8")
    env = {"PGDT_HOST_ENV": str(host_env), "DT_KEYCLOAK_BACKUP_DIR": "", "PGDT_RELEASE_DIR": "/srv/releases"}
    assert paths.setting("PGDT_RELEASE_DIR", environ=env) == "/srv/releases"                # the environment
    assert paths.setting("DT_KEYCLOAK_BACKUP_DIR", environ=env) == "E:\\keycloak\\backup"                 # the file, backslashes kept, comment cut; an empty variable is unset
    assert paths.setting("DT_WATCHDOG_DIR", environ=env) == "/srv/last"                     # the last line wins
    for name in ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR"):
        with pytest.raises(paths.Unset, match=f"{name} is not set.*{host_env.name}"):
            paths.setting(name, environ=env)
        assert paths.setting(name, required=False, environ=env) is None


def test_a_missing_host_env_file_is_unset_and_the_default_file_is_in_the_home_folder(tmp_path):
    env = {"PGDT_HOST_ENV": str(tmp_path / "absent.env")}
    with pytest.raises(paths.Unset):
        paths.setting("DT_BACKUP_DIR", environ=env)
    assert paths.host_env_file({}) == pathlib.Path.home() / ".config" / "pgdt" / "host.env"


def test_a_renamed_setting_is_read_by_its_new_name_then_by_its_retired_name_until_the_cut_over(tmp_path):
    from dt.db import retired_names
    new, old = next(iter(retired_names.SETTINGS.items()))
    assert new in paths.names() and old not in paths.names()                                    # the template lists the new name only
    host_env = tmp_path / "host.env"
    host_env.write_text(f"{old}=/srv/stack_from_file\n", encoding="utf-8")
    env = {"PGDT_HOST_ENV": str(host_env)}
    assert paths.setting(new, environ=env) == "/srv/stack_from_file"                           # the retired name, from the file
    assert paths.setting(new, environ={**env, old: "/srv/stack_from_env"}) == "/srv/stack_from_env"
    host_env.write_text(f"{old}=/srv/old\n{new}=/srv/new\n", encoding="utf-8")
    assert paths.setting(new, environ={**env, old: "/srv/old_env"}) == "/srv/new"             # the new name anywhere wins over the old one
    assert paths.setting(new, environ={**env, new: "/srv/new_env"}) == "/srv/new_env"          # and the environment over the file
    host_env.write_text("", encoding="utf-8")
    assert paths.setting(new, required=False, environ=env) is None
    with pytest.raises(ValueError, match="host.env.template"):
        paths.setting(old, environ={old: "/srv/x"})                                              # the retired name is no setting of its own


def test_a_name_the_template_does_not_list_is_refused_even_when_it_is_set():
    with pytest.raises(ValueError, match="host.env.template"):
        paths.setting("PGDT_SOMETHING_NEW", environ={"PGDT_SOMETHING_NEW": "/srv/x"})


def test_the_command_line_prints_a_value_or_says_why_there_is_none(tmp_path):
    host_env = tmp_path / "host.env"
    host_env.write_text("DT_WATCHDOG_DIR=/srv/watchdog\n", encoding="utf-8")
    env = {**os.environ, "PGDT_HOST_ENV": str(host_env)}
    env.pop("DT_WATCHDOG_DIR", None)
    env.pop("DT_BACKUP_DIR", None)
    run = lambda *a: subprocess.run([sys.executable, "-I", str(REPO / "dt" / "paths.py"), *a], capture_output=True, text=True, env=env, timeout=60)  # noqa: E731
    ok, unset, bad = run("DT_WATCHDOG_DIR"), run("DT_BACKUP_DIR"), run("not-a-name")
    assert (ok.returncode, ok.stdout.strip()) == (0, "/srv/watchdog")
    assert unset.returncode == 1 and "DT_BACKUP_DIR is not set" in unset.stderr and not unset.stdout
    assert bad.returncode == 2 and "usage" in bad.stderr


@pytest.mark.skipif(usable_bash() is None, reason="no bash")
def test_the_shell_reads_the_host_env_file_as_python_does(tmp_path):
    host_env = tmp_path / "host.env"
    host_env.write_bytes("\ufeffDT_KEYCLOAK_BACKUP_DIR=E:\\keycloak\\backup   # a comment\r\nDT_WATCHDOG_DIR=/srv/first\nDT_WATCHDOG_DIR=/srv/last\n"
                         "  PGDT_RELEASE_DIR=  /srv/releases  \nDT_PUB_BACKUP_DIR=\n".encode("utf-8"))
    expected = {"DT_KEYCLOAK_BACKUP_DIR": "E:\\keycloak\\backup", "DT_WATCHDOG_DIR": "/srv/last", "PGDT_RELEASE_DIR": "/srv/releases",
                "DT_PUB_BACKUP_DIR": "", "PGDT_REHEARSAL_DIR": "", "DT_BACKUP_DIR": "/srv/from_env"}
    env = {k: v for k, v in os.environ.items() if k not in expected}
    env.update(PGDT_HOST_ENV=host_env.as_posix(), DT_BACKUP_DIR="/srv/from_env")
    helper = (REPO / "conf" / "deploy" / "host_env.sh").as_posix()
    for name, want in expected.items():
        p = subprocess.run([usable_bash(), "-c", f". '{helper}'; pgdt_setting {name}"], capture_output=True, text=True, env=env, timeout=60)
        assert (p.returncode, p.stdout) == (0, want), name
        assert (paths.setting(name, required=False, environ=env) or "") == want, name

