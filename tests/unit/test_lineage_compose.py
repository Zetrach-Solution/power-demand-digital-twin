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


def test_every_image_is_pinned_by_tag_and_digest():
    # name:tag@sha256:<digest>: the digest decides what runs, the tag lets Dependabot read the pin and propose its raise (#799).
    for name, s in SERVICES.items():
        assert re.fullmatch(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}", s["image"]), f"{name}: {s['image']} is not name:tag@sha256:<digest>"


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


def test_a_password_file_could_never_be_committed():
    gitignore = (LINEAGE.parents[1] / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in [ln.strip() for ln in gitignore]
