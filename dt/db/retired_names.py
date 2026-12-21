"""The one map from the pgdt names of live objects to the names they carry on the hosts until the cut-over (to-do row A11, stage 2).

The naming registry (the section `names` of docs/architecture/model.yaml) retires every person and academic name in PGDT. Stage 2 moves
configuration and code defaults to the new names while the running hosts keep the old ones: the container, its database and the host
settings are renamed only on the cut-over day (stage 3, to-do row B6), when the warehouse is restored with its new names. Until then:

  * code and configuration name an object by its pgdt name, and `live(name)` gives the name to hand to docker or psql today;
  * a retired name is still accepted where it was before (DT_DB_CONTAINER set to the container's name on the host keeps working),
    because `live()` returns any name it does not map unchanged;
  * a guard that refuses or allows an object by name asks `names_of(name)`, which holds both names, so it learns the new name before
    any object carries it;
  * a host setting is read by its new name, and its retired name is read when the new one is unset (`SETTINGS`, used by dt/paths.py).

Two kinds of retired name. One is written below, in the alias map (LIVE, SETTINGS); LIVE is empty since the warehouse database became
a host-named object (#1373). The other is given by the host, in the host setting HOST_NAMED names (conf/deploy/host.env.template; the
environment first, then the host env file, read by dt/paths.py): a name that carries a person's name never enters the tree, and the
warehouse database's name is a host setting until its rename (#1320), because the hosts rename it one by one. An object whose setting
is unset is taken to carry its pgdt name, which is what every host will say after the rename. RUNBOOK.md ("Host settings") says which
values this host sets.

Removed on the cut-over day (to-do row B6): when the objects carry their new names, LIVE, SETTINGS and HOST_NAMED become empty, the
retired names leave the guards with them, and this module goes once nothing imports it. Nothing else maps an old name to a new one.

This is the one place, besides the registry, where the retired names are written on purpose. The retired-names hook of
.pre-commit-config.yaml cannot scope a file to a block, so it excludes this file, and tests/unit/test_precommit_hooks.py enforces the
rule instead: a retired name only between the naming-aliases begin and end lines, and there only in the map's own strings. The same
test holds each pair to the registry: every key is the target the registry gives the value, and every setting of HOST_NAMED is the
one the registry names. It imports the standard library only
(and dt/paths.py by its file, which uses the standard library only), so dt/db stays a leaf of dt (import-linter's db-leaf contract)
and dt/paths.py can load it by its file.
"""

import importlib.util
import pathlib

# naming-aliases-begin
LIVE: dict[str, str] = {}
SETTINGS = {
    "PGDT_DB_STACK_DIR": "PGDT_LAB_DATABASE_DIR",  # the checkout the database stack's start scripts run from
}
# naming-aliases-end

# The objects whose name on the host is given by a host setting, never written here: pgdt name -> the setting.
HOST_NAMED = {
    "pgdt-db": "PGDT_DB_CONTAINER_NAME",  # the warehouse container
    "pgdt-db-data": "PGDT_DB_VOLUME_NAME",  # the warehouse's data volume
    "pgdt_db": "PGDT_DB_NAME",  # the warehouse database, until its rename (#1320)
}

_paths: list = []  # the loaded dt/paths.py module, once


def host_setting(name: str) -> str | None:
    """The value of host setting `name` on this host (dt/paths.py, loaded once by its file: the environment, then the host env file), or None."""
    if not _paths:
        spec = importlib.util.spec_from_file_location(
            "pgdt_paths_for_names", pathlib.Path(__file__).resolve().parents[2] / "dt" / "paths.py"
        )
        if spec is None or spec.loader is None:
            raise ImportError("dt/paths.py could not be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _paths.append(module)
    return _paths[0].setting(name, required=False)


def _pairs() -> dict[str, str]:
    """{pgdt name: the name its object carries on this host} for every mapped object whose name on this host differs from its pgdt name."""
    out = dict(LIVE)
    for new, setting in HOST_NAMED.items():
        old = host_setting(setting)
        if old and old != new:
            out[new] = old
    return out


def live(name: str) -> str:
    """The name the object `name` carries on the hosts today: its retired name for a mapped pgdt name, otherwise `name` itself."""
    if name in LIVE:
        return LIVE[name]
    if name in HOST_NAMED:
        return host_setting(HOST_NAMED[name]) or name
    return name


def names_of(name: str) -> frozenset[str]:
    """Every name the object `name` answers to until the cut-over: its pgdt name and its retired name, from either one."""
    for new, old in _pairs().items():
        if name in (new, old):
            return frozenset((new, old))
    return frozenset((name,))


def setting_names(name: str) -> tuple[str, ...]:
    """The names a host setting is read by, in order: its own, then the retired name it replaces, if any."""
    return (name, SETTINGS[name]) if name in SETTINGS else (name,)
