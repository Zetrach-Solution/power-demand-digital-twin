"""The database volume is external in docker-compose.yml: Compose never removes an external volume, so `docker compose down -v`
cannot delete the 76 GB database (the Reviewer's safety item, 2026-10-08). That guarantee is Compose's documented rule (the
`docker compose down` reference: external volumes are never removed); this test holds our side of it, the `external: true` declaration."""
import pathlib

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
VOLUME = "pgdt-db-data"
# The volume's name on the host is not written in the repository: compose takes it from .env and refuses to start without it.
NAMED_BY_HOST = "${PGDT_DB_VOLUME_NAME:?set in .env to the warehouse volume's name on this host}"


def problems(compose):
    """What is wrong with how a compose mapping declares the database volume, as a list of sentences."""
    out = []
    vol = (compose.get("volumes") or {}).get(VOLUME)
    if vol is None:
        out.append(f"the volume {VOLUME} is not declared")
    else:
        if vol.get("external") is not True:
            out.append(f"{VOLUME} is not external: `docker compose down -v` would delete it")
        if vol.get("name") not in (VOLUME, NAMED_BY_HOST):
            out.append(f"{VOLUME} does not name its volume explicitly (name: {NAMED_BY_HOST}, the host's name from .env)")
    mounted = [m for svc in (compose.get("services") or {}).values() for m in (svc.get("volumes") or [])
               if isinstance(m, str) and m.startswith(VOLUME + ":")]
    if not mounted:
        out.append(f"no service mounts {VOLUME}")
    return out


def test_the_repository_compose_file_declares_the_database_volume_external():
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    assert problems(compose) == []


def test_the_check_bites_on_a_volume_that_compose_would_delete():
    base = {"services": {"db": {"volumes": [f"{VOLUME}:/var/lib/postgresql/data"]}}}
    assert problems({**base, "volumes": {VOLUME: {"name": VOLUME, "external": True}}}) == []
    assert problems({**base, "volumes": {VOLUME: {"name": NAMED_BY_HOST, "external": True}}}) == []
    assert any("name its volume" in p for p in problems({**base, "volumes": {VOLUME: {"name": "${PGDT_DB_VOLUME_NAME:-x}", "external": True}}}))
    assert any("not external" in p for p in problems({**base, "volumes": {VOLUME: {"name": VOLUME}}}))
    assert any("not external" in p for p in problems({**base, "volumes": {VOLUME: {"name": VOLUME, "external": False}}}))
    assert any("not declared" in p for p in problems(base))
    assert any("name its volume" in p for p in problems({**base, "volumes": {VOLUME: {"external": True}}}))
    assert any("no service mounts" in p for p in problems({"volumes": {VOLUME: {"name": VOLUME, "external": True}}, "services": {"db": {}}}))


def test_the_new_host_step_is_written_where_a_new_host_looks():
    for rel in ("db/BOOTSTRAP.md", "PORTABILITY.md"):
        assert f"docker volume create {VOLUME}" in (REPO / rel).read_text(encoding="utf-8"), rel
