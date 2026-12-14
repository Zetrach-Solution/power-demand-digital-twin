"""eccodes and psycopg in one process (Linux). Each brings its own OpenLDAP: eccodes -> eckitlib -> libcurl bundles libldap 2.4, and psycopg's libpq
bundles libldap 2.6. Up to findlibs 0.1.2 the loader eccodes uses preloaded eckitlib's libraries with RTLD_GLOBAL, so libldap 2.4's symbols sat in the
process's global scope and a libpq loaded after them bound to them: eccodes imported before psycopg segfaulted at interpreter exit (rc 139, the Linux
pgdt_verify of 2026-10-27; findings: PGDT_state/control_plane/linux_verify_segfault_20261027.md). findlibs 0.1.5, in the lock since the bump of
5da277da, preloads them with RTLD_LOCAL on Linux, and the Linux pgdt_verify of 2026-11-27 (6dd731a0) saw the raw order exit 0.

That is one observation, so the guard stays: dt.core.eccodes_import is still the one place eccodes is imported (psycopg first), until repeated
Linux runs of these tests confirm the raw order is clean; retiring it is a change of its own. The tests here state what the lock gives today: the
raw order exits 0, the choke point exits 0, and on Linux eckitlib's libldap stays out of the global scope. The crash happens at exit, so it can
only be seen as the exit code of a fresh interpreter."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
NEEDS = pytest.mark.skipif(not (importlib.util.find_spec("eccodes") and importlib.util.find_spec("psycopg")), reason="eccodes or psycopg is not installed here")
LINUX = pytest.mark.skipif(sys.platform != "linux", reason="eckitlib and its bundled libldap are Linux-only wheels")

# Run in a fresh interpreter: is eckitlib's libldap mapped, can the global scope see its symbol, and (the probe's own check) can it once that copy is
# loaded with RTLD_GLOBAL on purpose.
_PROBE = """
import ctypes, json, re
import eccodes
maps = open('/proc/self/maps').read()
ldap = sorted(set(re.findall(r'\\S*eckitlib\\.libs/libldap[^\\s/]*', maps)))
def visible():
    try:
        ctypes.CDLL(None).ldap_initialize
        return True
    except AttributeError:
        return False
out = {'ldap': ldap, 'global': visible()}
if ldap:
    ctypes.CDLL(ldap[0], mode=ctypes.RTLD_GLOBAL)
    out['global_after_forcing'] = visible()
print(json.dumps(out))
"""


def _no_core():
    """No core file if the crash comes back: this suppresses the dump only; the exit code is read as before. The hard limit is never
    raised, since a process may not raise it: where it is already 0 (pgdt-svc on ESI), core files are off and nothing is set."""
    import resource
    _, hard = resource.getrlimit(resource.RLIMIT_CORE)
    if hard == 0:
        return
    resource.setrlimit(resource.RLIMIT_CORE, (1, hard))   # 1, not 0: with a piped core_pattern (WSL) a limit of 0 is ignored and a dump is still written; 1 suppresses it (checked)


@pytest.mark.parametrize("hard, expected", [(0, []), (-1, [(1, -1)]), (5, [(1, 5)])])
def test_no_core_never_raises_the_hard_limit(monkeypatch, hard, expected):
    """A stand-in for resource that refuses, as the kernel does, a hard limit above the current one (-1 is RLIM_INFINITY): with a hard
    limit of 0 the earlier (1, 1) raised ValueError in the child, and subprocess reported it as an exception in preexec_fn."""
    calls = []

    def setrlimit(which, limits):
        if hard != -1 and (limits[1] == -1 or limits[1] > hard):
            raise ValueError("not allowed to raise maximum limit")
        calls.append(limits)

    fake = types.SimpleNamespace(RLIMIT_CORE=4, RLIM_INFINITY=-1, getrlimit=lambda which: (hard, hard), setrlimit=setrlimit)
    monkeypatch.setitem(sys.modules, "resource", fake)
    _no_core()
    assert calls == expected


def _run(code):
    kw = {"preexec_fn": _no_core} if sys.platform == "linux" else {}
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120, **kw)


@NEEDS
def test_the_raw_order_eccodes_then_psycopg_exits_cleanly_with_the_locked_findlibs():
    r = _run("import eccodes, psycopg")
    assert r.returncode == 0, (r.returncode, r.stderr[-300:], "the raw order crashes again: the choke point in dt/core/eccodes_import.py is what "
                               "keeps production clean; find the findlibs or eccodes change that made the preload global")


@NEEDS
@LINUX
def test_eckitlibs_libldap_is_loaded_but_kept_out_of_the_global_scope():
    r = _run(_PROBE)
    assert r.returncode == 0, (r.returncode, r.stderr[-300:])
    seen = json.loads(r.stdout.strip().splitlines()[-1])
    if not seen["ldap"]:
        pytest.skip("eccodes no longer loads a libldap from eckitlib: there is no second copy to clash with")
    if not seen["global_after_forcing"]:
        pytest.skip(f"the probe cannot see a libldap loaded globally on purpose, so its answer would prove nothing: {seen}")
    assert not seen["global"], f"eckitlib's libldap is in the global scope again ({seen['ldap']}): the raw import order will segfault at exit (rc 139)"


@NEEDS
def test_the_choke_point_then_psycopg_exits_cleanly():
    r = _run("from dt.core import eccodes_import; import psycopg")
    assert r.returncode == 0, (r.returncode, r.stderr[-300:])


@NEEDS
def test_the_choke_point_re_exports_the_real_eccodes():
    r = _run("from dt.core import eccodes_import as m; import eccodes; assert m.eccodes is eccodes and hasattr(m.eccodes, 'codes_grib_multi_support_on')")
    assert r.returncode == 0, (r.returncode, r.stderr[-300:])
