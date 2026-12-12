"""Give the running staging Keycloak its dev-only browser client `pgdt-web-dev` (the UI inner loop: the front end on http://127.0.0.1:18950 against staging's API).

    sops exec-env --same-process ~/.config/pgdt/staging.sops.env 'PYTHONPATH=conf/gateway python -c "import sys, staging_client; sys.exit(staging_client.main(sys.argv[1:]))" staging [--check]'

This module has no `__main__` guard on purpose: the entry-point hook (`no-new-entry-point` in .pre-commit-config.yaml) admits no new runnable script, so the launcher above calls `main`.

Why a script: `start --import-realm` skips a realm that already exists, so a new client in a realm file reaches an empty store only. The client is in realm-pgdt.staging.json, a
Keycloak partial import (`ifResourceExists: SKIP`) that no compose file mounts: the members' site (`lan`) imports realm-pgdt.json alone and never holds a localhost address
(tests/unit/test_gateway_staging_client.py). This script posts that file through the admin REST API (kcadm's `create partialImport`, inside the staging Keycloak container).

It refuses any identity other than `staging`. The admin pair, KEYCLOAK_ADMIN and KEYCLOAK_ADMIN_PASSWORD, comes from the environment `sops exec-env` makes from the staging secrets
file; it reaches the container by name (`docker exec -e NAME`), never as an argument, and nothing secret is printed. An existing client is skipped, so a second run changes nothing.
The Lead runs it once after the merge (RUNBOOK, "The UI inner loop's sign-in client").
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ONLY_IDENTITY = "staging"
REALM = "pgdt"
CLIENT = "pgdt-web-dev"
PARTIAL = HERE / "realm-pgdt.staging.json"
SERVER = "http://localhost:8080/auth"
KCADM = "/opt/keycloak/bin/kcadm.sh"
ADMIN_NAMES = ("KEYCLOAK_ADMIN", "KEYCLOAK_ADMIN_PASSWORD")


class Failed(Exception):
    """A step failed or was refused. The text never holds a secret."""


def container_name(identity):
    """`<GATEWAY_PROJECT>-keycloak-1` of the identity's committed env file."""
    for line in (HERE / "env" / f"{identity}.env").read_text(encoding="utf-8").splitlines():
        if line.startswith("GATEWAY_PROJECT="):
            return f"{line.split('=', 1)[1].strip()}-keycloak-1"
    raise Failed(f"env/{identity}.env names no GATEWAY_PROJECT")


class Container:
    """`docker exec` into the Keycloak container. The admin pair is passed by name (`-e NAME`) from this process's environment. Injected in the tests."""

    def __init__(self, name, env=None):
        self.name, self.env = name, env if env is not None else os.environ

    def run(self, script, stdin=None):
        argv = ["docker", "exec", "-i", *[x for n in ADMIN_NAMES for x in ("-e", n)], self.name, "bash", "-c", script]
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, env=dict(self.env), timeout=120)
        if r.returncode != 0:
            last = r.stderr.strip().splitlines()[-1][:160] if r.stderr.strip() else "no message"
            raise Failed(f"kcadm failed (exit {r.returncode}): {last}")
        return r.stdout.replace("\r", "")


def apply(box, partial, check_only=False):
    """True when the client was created (or would be, on --check); False when it was there already."""
    try:
        box.run(f'KC_CLI_PASSWORD="$KEYCLOAK_ADMIN_PASSWORD" {KCADM} config credentials --server {SERVER} --realm master --user "$KEYCLOAK_ADMIN"')
        found = box.run(f"{KCADM} get clients -r {REALM} -q clientId={CLIENT} --fields clientId --format csv --noquotes").strip()
        if found:
            return False
        if check_only:
            return True
        box.run(f"{KCADM} create partialImport -r {REALM} -f -", json.dumps(partial))
        if not box.run(f"{KCADM} get clients -r {REALM} -q clientId={CLIENT} --fields clientId --format csv --noquotes").strip():
            raise Failed(f"after the partial import the client {CLIENT} is still missing")
        return True
    finally:
        try:
            box.run("rm -rf ~/.keycloak")
        except Failed:
            pass


def main(argv=None, box=None, env=None):
    ap = argparse.ArgumentParser(description="Add the dev-only client pgdt-web-dev to the running staging realm.")
    ap.add_argument("identity")
    ap.add_argument("--check", action="store_true", help="report only; change nothing")
    a = ap.parse_args(argv)
    env = os.environ if env is None else env
    try:
        if a.identity != ONLY_IDENTITY:
            raise Failed(f"refused: the dev client belongs to {ONLY_IDENTITY} only, not {a.identity!r}")
        missing = [n for n in ADMIN_NAMES if not env.get(n)]
        if missing:
            raise Failed(f"{', '.join(missing)} not in the environment: run this under `sops exec-env --same-process` on the staging secrets file")
        partial = json.loads(PARTIAL.read_text(encoding="utf-8"))
        made = apply(box or Container(container_name(a.identity), env), partial, a.check)
    except (Failed, OSError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 2
    if not made:
        print(f"client {CLIENT}: already in realm {REALM}; nothing changed")
    elif a.check:
        print(f"client {CLIENT}: missing from realm {REALM}; --check changed nothing")
        return 1
    else:
        print(f"client {CLIENT}: created in realm {REALM}")
    return 0
