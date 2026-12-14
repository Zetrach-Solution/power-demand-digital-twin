"""The lineage view's compose file (orchestration/lineage/docker-compose.yml): Marquez has no login, so it is reachable on this host only, from images
approved by digest, in a project of its own. File-only: nothing here starts Docker."""
import pathlib
import re

import yaml

LINEAGE = pathlib.Path(__file__).resolve().parents[2] / "orchestration" / "lineage"
COMPOSE = yaml.safe_load((LINEAGE / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]


def test_every_published_port_is_bound_to_loopback_and_the_database_publishes_none():
    published = [(name, p) for name, s in SERVICES.items() for p in s.get("ports", [])]
    assert published, "the API and the graph must be reachable from this host"
    for name, port in published:
        assert re.fullmatch(r"127\.0\.0\.1:\d+:\d+", str(port)), f"{name} publishes {port}: only 127.0.0.1:<host>:<container> is allowed"
    assert "ports" not in SERVICES["db"] and "expose" not in SERVICES["db"]
    assert {p.split(":")[1] for _, p in published} == {"15000", "15001", "13000"}


def test_every_image_is_pinned_by_digest():
    for name, s in SERVICES.items():
        assert re.search(r"@sha256:[0-9a-f]{64}$", s["image"].split("#")[0].strip()), f"{name}: {s['image']} is not pinned by digest"


def test_the_project_is_separate_from_everything_else_on_the_host():
    assert COMPOSE["name"] == "pgdt_lineage"
    assert set(COMPOSE["volumes"]) == {"marquez_db"}
    for name, s in SERVICES.items():
        assert s.get("network_mode") != "host" and not s.get("privileged") and "pid" not in s, name
        for v in s.get("volumes", []):
            assert v.startswith("marquez_db:") or v == "./marquez.yml:/etc/marquez/marquez.yml:ro", f"{name} mounts {v}"
        assert "networks" not in s, f"{name} joins a network other than the project's own"


def test_no_password_is_written_in_the_repository():
    # Every environment value whose name says it is a secret must be a ${...} reference to the password file, never a literal.
    for name, s in SERVICES.items():
        for key, value in (s.get("environment") or {}).items():
            if re.search(r"PASSWORD|SECRET|TOKEN", key, re.I):
                assert str(value).startswith("${MARQUEZ_DB_PASSWORD"), f"{name}: {key} is a literal, not a reference to the password file"
    assert SERVICES["db"]["environment"]["POSTGRES_PASSWORD"].startswith("${MARQUEZ_DB_PASSWORD:?")      # no default: it fails rather than start with an empty or invented password
    assert SERVICES["api"]["environment"]["MARQUEZ_DB_PASSWORD"].startswith("${MARQUEZ_DB_PASSWORD:?")
    text = (LINEAGE / "docker-compose.yml").read_text(encoding="utf-8") + (LINEAGE / "marquez.yml").read_text(encoding="utf-8")
    assert "password: marquez" not in text
    cfg = yaml.safe_load((LINEAGE / "marquez.yml").read_text(encoding="utf-8"))
    assert cfg["db"]["password"] == "${MARQUEZ_DB_PASSWORD}" and cfg["search"]["enabled"] is False


def _assignment(text, variable):
    """The right-hand side of the first `$variable = ...` line in a PowerShell script."""
    m = re.search(r"^\$" + variable + r"\s*=\s*(.*)$", text, re.M)
    assert m, f"${variable} is not assigned in start.ps1"
    return m.group(1)


def test_the_start_script_keeps_the_password_outside_the_repository_and_uses_no_absolute_path():
    text = (LINEAGE / "start.ps1").read_text(encoding="utf-8")
    # The password file lives under the state folder, which is beside the checkout or named by PGDT_STATE_DIR: never under $repo or $here.
    state, directory, env_file = _assignment(text, "state"), _assignment(text, "dir"), _assignment(text, "envFile")
    assert "$env:PGDT_STATE_DIR" in state and "Split-Path -Parent $repo" in state and "PGDT_state" in state
    assert "$state" in directory and "control_plane" in directory and "lineage" in directory
    assert "$dir" in env_file and ".env" in env_file
    for line in (directory, env_file):
        assert not re.search(r"\$(here|repo|PSScriptRoot|PSCommandPath)\b", line), f"the password file's path is built from the repository: {line}"
    assert "$repo" + chr(92) + ".env" not in text and "$here" + chr(92) + ".env" not in text
    assert not re.search(r"[A-Za-z]:\\?Users", text) and "C:" + "/Users" not in text


def test_a_password_file_could_never_be_committed():
    gitignore = (LINEAGE.parents[1] / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in [ln.strip() for ln in gitignore]
