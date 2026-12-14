"""The one place that imports `eccodes`: it imports `psycopg` first, then re-exports `eccodes`.

On Linux the `eckitlib` wheel that `eccodes` loads bundles its own libldap 2.4 (through libcurl), and libpq (through `psycopg`) brings libldap 2.6. With
findlibs 0.1.2, which preloaded eckitlib's libraries with RTLD_GLOBAL, importing `eccodes` before `psycopg` made the process segfault at interpreter exit
(rc 139, Control Plane's write-up: PGDT_state/control_plane/linux_verify_segfault_20261027.md); importing `psycopg` first exited cleanly. findlibs 0.1.5, in
the lock since 5da277da, preloads them with RTLD_LOCAL on Linux, and one Linux run (2026-11-27) saw the raw order exit 0. This module stays until repeated
Linux runs of tests/unit/test_eccodes_import_order.py confirm that; retiring it is a change of its own. Anything that needs GRIB decoding imports it from here:

    from dt.core import eccodes_import as ec

A direct `import eccodes` anywhere else is banned (ruff TID251, pyproject.toml's banned-api).
"""

# The order below is the point of this module, and an import sorter would put eccodes first: the sorter is switched off around it.
# isort: off
import psycopg  # noqa: F401  (must come before eccodes: see the module docstring; the import is the point, nothing here uses the name)
import eccodes  # noqa: TID251  (the one allowed direct import)
# isort: on


def __getattr__(name):
    return getattr(eccodes, name)
