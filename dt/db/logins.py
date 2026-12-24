"""Machine logins whose password the release step makes (#1973; the project lead's ruling of 2026-12-24 on #1482): no person types or sees it.

`governance/host_tasks.py migrate` calls apply() after every target's Flyway steps have passed. For each login of MACHINE_LOGINS whose target was
migrated it:

  1. finds the password file: the host setting the entry names (resolved by dt/paths.py, loaded by its file: dt.db imports nothing of dt), else
     the entry's default. No file, or an empty one: a folder made at 0700, secrets.token_urlsafe(32), written at 0600 through a temporary file
     and a rename, under umask 077. A file that exists is read and never replaced; a symlink, a file of another owner, or one that allows group
     or other access is refused (exit 2) and left untouched;
  2. sets it as pgdt_migrator over the target's DSN: the SCRAM-SHA-256 verifier is computed on the client (libpq's PQencryptPasswordConn), so the
     plaintext never reaches the server, its log or a command line. Every release sets it again: a restored dump carries no role password;
  3. connects as the login over the same address with that password and checks current_user and transaction_read_only. A refusal by pg_hba.conf
     is a warning naming the superuser's one-time step, not a failure.

It prints one line per login and never the password, the verifier or the file's contents.

Product: PostgreSQL's SCRAM-SHA-256 and CREATEROLE's ADMIN on the roles it creates, libpq's PQencryptPasswordConn (psycopg), Python secrets;
for the store, none fits (searched HashiCorp Vault and OpenBao's PostgreSQL database secrets engine, systemd-creds, SOPS with age):
  - Vault or OpenBao is a secret store, and PGDT has none on any account yet (docs/ARCHITECTURE.md, the Secrets row: one store for every
    account is the target). Adopting one is that platform decision: a server to run, unseal, back up and monitor beside the one warehouse
    host. Its database engine would also make the roles itself, which needs CREATEROLE for its connection, outside decision 0064's Flyway
    route. When the store exists, this module is replaced by its static-role rotation, and the login and its migration stay;
  - systemd-creds encrypts a secret for a unit's LoadCredentialEncrypted. It neither makes a password nor sets one on a role, and the
    consumer is an Airflow task's dbt run, which reads a file, as PGDT_DBT_PASSWORD_FILE already does;
  - SOPS with age keeps a secret that a person wrote, in git. This one is made on the host and is never shown to a person.
Pattern: automated machine-identity credentials, the pipeline making the secret next to its one consumer and re-applying it each release.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import secrets
import stat
import tempfile
from collections.abc import Callable
from typing import Any

MACHINE_LOGINS = {
    "pgdt_verify_ro": {
        "target": "warehouse",
        "setting": "PGDT_VERIFY_RO_PASSWORD_FILE",
        "default": "~/.config/pgdt/verify_ro/password",
    },
}
ADMIT_STEP = "~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record admit-tcp-roles"  # as pgdt-svc, once (RUNBOOK)
ADMIN_STEP = "GRANT {login} TO pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE"  # the superuser's, once: the stop rule
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class Refused(Exception):
    """The password file is not one this step may read or replace: exit 2, nothing changed."""


class Failed(Exception):
    """The password could not be set, or the login is not what it must be: exit 1."""


def _host_setting(name: str) -> str | None:
    spec = importlib.util.spec_from_file_location(
        "pgdt_logins_paths", pathlib.Path(__file__).resolve().parents[2] / "dt" / "paths.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.setting(name, required=False)


def password_file(login: str, setting: Callable[[str], str | None] = _host_setting) -> pathlib.Path:
    """The password file of `login`: its host setting's value, else the entry's default, with ~ expanded."""
    entry = MACHINE_LOGINS[login]
    return pathlib.Path(setting(entry["setting"]) or entry["default"]).expanduser()


def read_or_make(path: pathlib.Path) -> tuple[str, bool]:
    """(password, made): the file's password, or a new one written to it when it is missing or empty. Raises Refused."""
    if path.is_symlink():
        raise Refused(
            f"{path} is a symlink: the password file must be a regular file of this account"
        )
    if path.exists():
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise Refused(f"{path} is not a regular file owned by this account")
        if st.st_mode & 0o077:
            raise Refused(
                f"{path} allows group or other access (mode {stat.S_IMODE(st.st_mode):04o}): it must be 0600"
            )
        password = path.read_text(encoding="utf-8").strip()
        if password:
            return password, False
    old = os.umask(0o077)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        password = secrets.token_urlsafe(32)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".password-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(password + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            pathlib.Path(tmp).unlink(missing_ok=True)
            raise
    finally:
        os.umask(old)
    return password, True


def set_password(conn: Any, login: str, password: str) -> None:
    """ALTER ROLE `login` PASSWORD '<SCRAM verifier>', the verifier computed on the client over `conn`. Raises Failed on permission denied."""
    import psycopg

    if not _IDENT.match(login):
        raise ValueError(f"{login!r} is not a plain role name")
    verifier = conn.pgconn.encrypt_password(
        password.encode(), login.encode(), b"scram-sha-256"
    ).decode("ascii")
    if not verifier.startswith("SCRAM-SHA-256$") or "'" in verifier:
        raise Failed(f"libpq did not return a SCRAM-SHA-256 verifier for {login}")
    try:
        conn.execute(f"ALTER ROLE {login} PASSWORD '{verifier}'")
    except psycopg.Error as e:
        if getattr(e, "sqlstate", None) == "42501" or "permission denied" in str(e):
            raise Failed(
                f"pgdt_migrator may not set {login}'s password (permission denied): the superuser runs once, through the logged route, "
                f"{ADMIN_STEP.format(login=login)}; then the release again"
            ) from None
        raise Failed(f"setting {login}'s password failed: {type(e).__name__}") from None


def probe(dsn: str, login: str, password: str, connect: Callable[..., Any]) -> str:
    """A session as `login` over `dsn`'s address: 'passed', or a warning when pg_hba.conf refuses it. Raises Failed otherwise."""
    import psycopg

    try:
        with connect(dsn, user=login, password=password) as conn:
            who, read_only = conn.execute(
                "SELECT current_user, current_setting('transaction_read_only')"
            ).fetchone()
    except psycopg.OperationalError as e:
        if "pg_hba.conf" in str(e):
            return f"warning: pg_hba.conf refuses {login} over TCP; the Lead runs once, as pgdt-svc: {ADMIT_STEP}"
        raise Failed(
            f"the probe as {login} could not connect: {str(e).replace(password, '***').strip()[:300]}"
        ) from None
    if who != login or read_only != "on":
        raise Failed(
            f"the probe as {login} found current_user {who} and transaction_read_only {read_only}, not {login} and on"
        )
    return "probe passed (current_user, read-only)"


def apply(
    dsns: dict[str, str],
    connect: Callable[..., Any] | None = None,
    say: Callable[[str], None] = print,
    setting: Callable[[str], str | None] = _host_setting,
) -> int:
    """Each login of a migrated target (`dsns`: target -> pgdt_migrator's DSN): its file, its password set, the probe. 0, 1 (Failed) or 2 (Refused)."""
    import psycopg

    connect = connect or psycopg.connect
    for login, entry in MACHINE_LOGINS.items():
        dsn = dsns.get(entry["target"])
        if dsn is None:
            continue
        try:
            password, made = read_or_make(password_file(login, setting))
            with connect(dsn, autocommit=True) as conn:
                set_password(conn, login, password)
            outcome = probe(dsn, login, password, connect)
        except Refused as e:
            say(f"refused: {login}: {e}")
            return 2
        except Failed as e:
            say(f"failed: {login}: {e}")
            return 1
        except psycopg.Error as e:  # pgdt_migrator's own session; the message carries no password
            say(
                f"failed: {login}: the session as pgdt_migrator: {type(e).__name__}: {str(e).strip()[:300]}"
            )
            return 1
        say(
            f"{login}: password file {'made' if made else 'reused'}; password set as pgdt_migrator; {outcome}"
        )
    return 0
