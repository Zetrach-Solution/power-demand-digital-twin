"""The one place that knows how to reach the database.

Ninety-two files currently spell out `docker exec -i <container> psql ...` by hand,
with twenty-eight private copies of a `psql()` helper and twenty-six copies of the
container resolver. That is not only repetition: the resolver contains the
fail-closed rule that stops a frozen bundle from writing to the development
database, and a safety rule that exists in twenty-six copies is a safety rule that
will be fixed in twenty-five places and missed in one.

It also blocks portability. `docker exec` requires the container to sit on the same
host as the code, so the database cannot move to another machine or to a managed
service. `docs/ARCHITECTURE.md` lists this as obstacle number one.

This module offers both routes behind one surface:

    DT_DB_ROLE a role of DSN_FILE_ROLES -> the driver, connected to that role's DSN, read from the file its environment variable
                    names (`read_only_dsn()`): pgdt_ci_ro, the read-only role, from PGDT_CI_RO_DSN_FILE; pgdt_engine, the
                    estimate's writer, from PGDT_ENGINE_DSN_FILE. Never DT_DSN, never docker exec
    DT_DSN set   -> the driver (psycopg's libpq binding), connected to that DSN; no subprocess
    otherwise    -> docker exec psql as the default role `pgdt_platform` (not the superuser:
                    `user()`, `DT_DB_ROLE`, `DT_DB_SUPERUSER=1`)

Call sites do not choose. They ask for text, rows or a frame, and get the same
answer either way, because on both routes the answer is laid out as `psql -tA`
prints it. The DSN route once built its output from psycopg's Python values, and
they differed: a boolean came back as `True` rather than `t`, and json as a Python
repr that `json.loads` rejects. A check such as `text(...) == "t"` then went quietly
false depending on how the session connected (IWA-84). The route then ran the local
psql client; it is on the driver again (#345), and what keeps the routes in step is
that no value is converted: every cell is the bytes the server sent (libpq's text
result, NULL as empty), joined with `|`, and a command prints its tag where psql
prints one (`_render`). frame() reads `COPY ... TO STDOUT WITH CSV`, the server's
own CSV, on both routes, and copy_from_csv() feeds `COPY ... FROM STDIN WITH CSV` the
file's bytes on both, answering with the tag psql prints (`COPY n`).

The docker route still runs psql inside the container: the login roles of migrate_018
have no password, so nothing outside the container can connect as them, and giving
them one is a credential decision for the project lead. With `psql()` below it is
what is left of #345 in this package.

Values never enter SQL as hand-quoted text. Every shape takes `params`, a sequence
for `%s` placeholders or a mapping for `%(name)s`, bound by psycopg's client-side
binding (`psycopg.sql.Literal`, the adapters `ClientCursor` uses), so both routes
send the server the same statement. Identifiers are composed with `psycopg.sql`
(`sql.Identifier`, `sql.SQL`); every shape also takes such a composed query.
The `psql-shell-out` hook of `.pre-commit-config.yaml` and ruff's S608 keep the rest of the
repository from adding a psql shell-out or SQL built by string formatting.

Three shapes, matching what the code already does:

    text(sql, params=)               one scalar or a short answer
    rows(sql, params=)               list of split fields, for counts and small tables
    frame(sql, names, num, params=)  DataFrame, for anything that feeds a computation

`bind(sql, params)` gives the bound statement as text, for the publication
database's tools, which this package has no route to yet (db/pub/apply_pub.py),

and one escape hatch:

    psql(args, **run)         the psql client itself, CompletedProcess back

`psql` exists for the call sites the three shapes do not reproduce exactly: a
script on stdin, COPY FROM STDIN with inline data, a tab separator, a caller that
reads the return code itself. Moving those onto `text` or `rows` would change
what they do on error, and the damage would surface as a number. Through `psql`
their argument lists stay verbatim and only the target moves into this layer.

Nothing here caches or retries. Both belong in a job layer, not in a call that a
person is waiting on.
"""

import datetime
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import IO, TYPE_CHECKING, Any, NoReturn, TypeAlias

# dt/db's own leaf, which imports nothing: dt/db imports nothing more of dt
from dt.db import retired_names

if TYPE_CHECKING:
    import pandas as pd
    from psycopg.pq.abc import PGconn, PGresult
    from psycopg.sql import Composable

# What every shape takes: a query (a str or a psycopg.sql composition) and its params (a sequence for %s, a mapping for %(name)s).
Query: TypeAlias = "str | Composable"
Params: TypeAlias = Sequence[Any] | Mapping[str, Any] | None

# The warehouse by its pgdt names; retired_names.live() gives the names it carries on the hosts until the cut-over (to-do row B6):
# the database's comes from the host setting PGDT_DB_NAME until its rename (#1320), and is pgdt_db where it is unset.
DEFAULT_CONTAINER = "pgdt-db"
DEFAULT_DB = retired_names.live("pgdt_db")
# The estimates schema keeps its physical name until its rename to `estimates` (#1320, slice 2; the registry's `retired`). Code that must name the schema itself, as an allowlist of schemas does
# (db/dev_database.py), takes it from here, so the name is written once.
ESTIMATES_SCHEMA = "lab_data"
SUPERUSER = "postgres"
DEFAULT_USER = "pgdt_platform"
# The login roles a docker-exec session may take with DT_DB_ROLE (db/migrate_018_agent_roles.sql).
# pgdt_service_ro is a NOLOGIN group role and is not here. pgdt_projection is the canonical projection's login (db/migrate_202612181600):
# pgdt_pipeline's sync_canonical and publish_capture run as it. pgdt_ops_ro is the read layer's docker exec login, read-only by its session
# default (db/migrate_202612181620): the production jobs that only read and the publication extracts run as it.
ROLES = ("pgdt_platform", "pgdt_estimation", "pgdt_projection", "pgdt_ops_ro")
# The read-only role (db/migrate_072_ci_ro_role.sql): the CI contracts job and agent sessions that only read. A session asks for it with
# DT_DB_ROLE=pgdt_ci_ro and then connects over the DSN in the file the environment variable below names, and over nothing else.
READ_ONLY_ROLE = "pgdt_ci_ro"
READ_ONLY_DSN_SETTING = "PGDT_CI_RO_DSN_FILE"
# The estimate's writer (db/migrate_080_engine_role.sql): pipelines/persist_stage2_fy2024.py as pgdt_pipeline's estimate task runs it.
ENGINE_ROLE = "pgdt_engine"
ENGINE_DSN_SETTING = "PGDT_ENGINE_DSN_FILE"
# The publication database's record retention (db/pub/migrate_pub_202612242100_retention_role.sql): dt/publish/retention.py as the DAG
# pgdt_record_retention runs it.
RETENTION_ROLE = "pub_retention"
RETENTION_DSN_SETTING = "PGDT_PUB_RETENTION_DSN_FILE"
# The login roles that connect only over the DSN in a file, {role: the environment variable that names the file}: with DT_DB_ROLE set to one
# of them, dsn() is that DSN and docker exec is refused. One route for all of them, `read_only_dsn()`.
DSN_FILE_ROLES = {
    READ_ONLY_ROLE: READ_ONLY_DSN_SETTING,
    ENGINE_ROLE: ENGINE_DSN_SETTING,
    RETENTION_ROLE: RETENTION_DSN_SETTING,
}
SUPERUSER_ENV = "DT_DB_SUPERUSER"
SUPERUSER_LOG = ("logs", "db_superuser.jsonl")
_logged_superuser: set[str] = set()
WRITE_OPT_INS = ("ALLOW_DB_WRITE", SUPERUSER_ENV)


def container() -> str:
    """Resolve the target container, refusing to guess inside a frozen bundle.

    A frozen bundle is a published release copy. If someone runs a script there without
    naming the target, the safe outcome is to stop, not to fall back to the
    development database and start issuing DELETEs against it. That rule lived in
    twenty-six copies; this is the only one.

    The answer is the name the container carries on the host today: a pgdt name (DT_DB_CONTAINER=pgdt-db, or the default) is given
    as the name the host setting PGDT_DB_CONTAINER_NAME gives it until the cut-over, and any other name is accepted as it is
    (retired_names.live).
    """
    v = os.environ.get("DT_DB_CONTAINER")
    if v:
        return retired_names.live(v)
    for d in pathlib.Path(__file__).resolve().parents:
        if (d / "FREEZE.marker").exists():
            sys.exit(
                "[FATAL] a frozen bundle will not guess a database. "
                "Pass DT_DB_CONTAINER explicitly. "
                "This prevents a stray run from writing to the live database."
            )
    return retired_names.live(DEFAULT_CONTAINER)


def read_only() -> bool:
    """True when this session asked for the read-only role: DT_DB_ROLE=pgdt_ci_ro."""
    return os.environ.get("DT_DB_ROLE") == READ_ONLY_ROLE


def dsn_file_role() -> str | None:
    """The role of DSN_FILE_ROLES this session asked for with DT_DB_ROLE, or None."""
    role = os.environ.get("DT_DB_ROLE") or ""
    return role if role in DSN_FILE_ROLES else None


def read_only_dsn(setting: str = READ_ONLY_DSN_SETTING, role: str = READ_ONLY_ROLE) -> str:
    """The DSN of `role` (the read-only role by default): the first line of the file the environment variable `setting` names
    (PGDT_CI_RO_DSN_FILE by default). Anything else stops the process. The one reader of a role's DSN file, whatever the role: dsn() calls it
    for every role of DSN_FILE_ROLES (the read-only role, and pgdt_engine, which writes), and db/flyway/migrate.py and governance/host_tasks.py
    with the migration role's setting and name. The name is the read-only role's, which came first.

    The variable is the session's own (the CI job's, a read-only agent session's, the estimate task's); no host env file is read here. There is no
    fallback, to DT_DSN or to docker exec: either could be the superuser, and a session that asked for a role must not end up holding more.
    So the process stops, naming the reason, when (for the read-only role alone) a write opt-in is set, when the variable is unset, when the file
    is missing, unreadable or empty, when its first line is not a libpq connection string, when it carries a password (the password is in the
    account's pgpass file, never in a DSN), or when its user is not `role`. The DSN itself is never printed."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    asked = f"DT_DB_ROLE={role}" if role in DSN_FILE_ROLES else setting
    if role == READ_ONLY_ROLE and _writing():
        sys.exit(
            f"[FATAL] {asked} is the read-only role, and a write opt-in ({' or '.join(WRITE_OPT_INS)}) is set. Refusing."
        )
    named = (os.environ.get(setting) or "").strip()
    if not named:
        sys.exit(
            f"[FATAL] {asked} connects only over the DSN in its file, and {setting} is not set in this session's "
            "environment. Not falling back to DT_DSN or docker exec."
        )
    file = pathlib.Path(named)
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except OSError as e:
        sys.exit(
            f"[FATAL] {asked}: the file {setting} names ({file}) cannot be read ({type(e).__name__}). "
            "Not falling back to DT_DSN or docker exec."
        )
    value = lines[0].strip() if lines else ""
    if not value:
        sys.exit(
            f"[FATAL] {asked}: the file {setting} names ({file}) has no DSN on its first line. Refusing."
        )
    try:
        parts = conninfo_to_dict(value)
    except psycopg.Error:
        sys.exit(
            f"[FATAL] {asked}: the first line of {file} is not a libpq connection string. Refusing."
        )
    if parts.get("password"):
        sys.exit(
            f"[FATAL] {asked}: the DSN in {file} carries a password. Remove it: the password belongs in the account's pgpass file. Refusing."
        )
    if parts.get("user") != role:
        sys.exit(
            f"[FATAL] {asked}: the DSN in {file} names the user {parts.get('user')!r}, not {role}. Refusing."
        )
    return value


NO_DATABASE = "none-no-db"  # the DT_DB_CONTAINER of the CI jobs that have no database


def no_database() -> bool:
    """True only when this process declares that it has no database: DT_DB_CONTAINER is NO_DATABASE and DT_DSN is empty
    (the same test as governance/engine_equivalence.py). Reads no host name and opens nothing."""
    return os.environ.get("DT_DB_CONTAINER") == NO_DATABASE and not os.environ.get("DT_DSN")


def dsn() -> str | None:
    """libpq connection string, or None to use docker exec. With DT_DB_ROLE set to a role of DSN_FILE_ROLES, that role's, from its file
    (`read_only_dsn`), whatever DT_DSN says."""
    role = dsn_file_role()
    if role:
        return read_only_dsn(DSN_FILE_ROLES[role], role)
    return os.environ.get("DT_DSN") or None


def dsn_fields() -> dict[str, str] | None:
    """The DSN dsn() resolves, as libpq's keyword fields (dbname, user, host, port, sslmode, ...), or None on the docker route, which has no
    DSN. For a client that is handed the connection in code and takes it as fields: dlt's postgres destination (dt/ingest/national_holidays.py).
    Either form of the DSN (a URL or key=value pairs) gives the same fields."""
    target = dsn()
    if not target:
        return None
    from psycopg.conninfo import conninfo_to_dict

    return {k: str(v) for k, v in conninfo_to_dict(target).items() if v is not None}


def conninfo(**fields: str) -> str:
    """A libpq connection string (key=value pairs) built from keyword `fields` (host, port, dbname, user, ...), quoted by
    psycopg's make_conninfo: for a caller that holds a login as fields and hands it on as DT_DSN (dt/publish/freshness_rows.py)."""
    from psycopg.conninfo import make_conninfo

    return make_conninfo(**fields)


def _redact(text: object) -> str:
    """A DSN or a name with any password removed, for a log line or a message: `user:secret@host` and `password=secret`."""
    text = re.sub(r"(://[^:/@\s]*):[^@/\s]*@", r"\1:***@", str(text))
    return re.sub(r"(?i)(password\s*=\s*)('[^']*'|\S+)", r"\1***", text)


def _log_optin(env_name: str, parts: tuple[str, ...], done: set[str], target: str) -> None:
    """Record that this process used an opt-in, before its first statement.

    One line per process and target in <audit directory>/<file>.jsonl, where the directory is $DT_AUDIT_LOG_DIR, or $PGDT_STATE_DIR/logs when that is
    not set (the transition default: the product names its own variable and the old one keeps working). If the line cannot be written the process
    stops: an opt-in that logs nothing is not an opt-in that is logged.
    """
    if target in done:
        return
    audit_dir = os.environ.get("DT_AUDIT_LOG_DIR")
    state = os.environ.get("PGDT_STATE_DIR")
    if not audit_dir and not state:
        sys.exit(
            f"[FATAL] {env_name}=1 is set, but neither DT_AUDIT_LOG_DIR nor PGDT_STATE_DIR is set, so the opt-in cannot be logged. Refusing."
        )
    try:
        path = (
            pathlib.Path(audit_dir) / parts[-1]
            if audit_dir
            else pathlib.Path(state or "").joinpath(*parts)
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {
            "at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "script": sys.argv[0] if sys.argv else "",
            "container": _redact(target),
            "cwd": os.getcwd(),
        }
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError as e:
        sys.exit(f"[FATAL] {env_name}=1 is set, but the opt-in cannot be logged ({e}). Refusing.")
    done.add(target)


def _log_superuser(target: str) -> None:
    _log_optin(SUPERUSER_ENV, SUPERUSER_LOG, _logged_superuser, target)


def user() -> str:
    """The database role a docker-exec session connects as.

    Least privilege by default: `pgdt_platform`, which writes only
    what db/migrate_018 pins for it. `DT_DB_ROLE` picks another login role from `ROLES` (the estimation
    scientist's session sets pgdt_estimation). The superuser is for migrations, the write window and the
    role probes, and only with `DT_DB_SUPERUSER=1`, logged; see `_log_superuser`. Before this, the fallback
    was always `postgres`, so the grants of migrate_018 bound no session without DT_DSN.
    """
    if os.environ.get(SUPERUSER_ENV) == "1":
        _log_superuser(container())
        return SUPERUSER
    role = os.environ.get("DT_DB_ROLE") or DEFAULT_USER
    if role in DSN_FILE_ROLES:
        sys.exit(
            f"[FATAL] DT_DB_ROLE={role} connects only over the DSN in the file {DSN_FILE_ROLES[role]} names, never through docker exec."
        )
    if role not in ROLES:
        sys.exit(
            f"[FATAL] DT_DB_ROLE={role!r} is not one of {', '.join(ROLES)}. "
            f"The superuser is {SUPERUSER_ENV}=1, not a role name."
        )
    return role


def _writing() -> bool:
    """True when this process has opted in to writing, by either of the two switches the project uses."""
    return any(os.environ.get(v) == "1" for v in WRITE_OPT_INS)


def _docker_argv(args: Iterable[str], options: str | None = None) -> list[str]:
    """The docker exec command line for psql with these arguments.

    `options` becomes PGOPTIONS. The one that matters in practice is
    `-c max_parallel_workers_per_gather=0`: a parallel gather needs shared memory,
    and a container's default 64 MB /dev/shm is not enough for the wide national
    queries. The compose file now asks for 1 GB, but callers that learned to pass
    this the hard way keep working.
    """
    cmd = ["docker", "exec"]
    if options:
        cmd += ["-e", f"PGOPTIONS={options}"]
    return (
        cmd
        + [
            "-i",
            container(),
            "psql",
            "-U",
            user(),
            "-d",
            DEFAULT_DB,
        ]
        + list(args)
    )


def _is_command_flag(a: str) -> bool:
    """-c, or a cluster of single-letter flags ending in c (-tAc, -tc)."""
    return (
        a.startswith("-")
        and not a.startswith("--")
        and len(a) >= 2
        and a[1:].isalpha()
        and a.endswith("c")
    )


def _command_to_stdin(args: Iterable[str]) -> tuple[list[str], bytes | None]:
    """(arguments, stdin bytes or None): a non-ASCII -c command moved to stdin, UTF-8 encoded.

    Only the DSN route uses this. Windows hands a native program its command line in
    the ANSI code page (cp932 here), while the session's client_encoding is UTF8, so
    a -c command containing any non-ASCII character reached the server as invalid
    UTF-8 and failed (IWA-84, found 2026-09-11 on a `SELECT` of a Japanese literal). On stdin, as
    UTF-8, it arrives intact. Two flags keep the rest as -c had it, checked live:
      ON_ERROR_STOP=1  a failed statement still fails the run. A script on stdin
                       otherwise exits 0 after an error.
      -1               a multi-statement command stays one transaction.
    The output is the same. An ASCII command keeps -c exactly, and the docker route
    never comes here: docker exec passes the command line through as UTF-8.
    """
    args = list(args)
    for i, a in enumerate(args):
        if _is_command_flag(a) and i + 1 < len(args):
            sql = args[i + 1]
            if sql.isascii():
                return args, None
            rest = args[:i] + ([a[:-1]] if len(a) > 2 else []) + args[i + 2 :]
            return rest + ["-v", "ON_ERROR_STOP=1", "-1"], sql.encode("utf-8")
    return args, None


def _argv(
    args: Iterable[str], options: str | None = None
) -> tuple[list[str], dict[str, str], bytes | None]:
    """(command line, extra environment, stdin bytes or None) for the psql client, on the route in use; only `psql()` uses it.

    With DT_DSN set, the local client connects to that DSN. If there is no client,
    this stops. Falling back to docker exec would send a caller who asked for
    another database to the development one, which is the failure this layer
    exists to prevent. On that route a non-ASCII -c command goes on stdin; see
    `_command_to_stdin`.
    """
    target = dsn()
    if target:
        exe = shutil.which("psql")
        if not exe:
            sys.exit(
                "[db] DT_DSN is set but no psql client is on PATH. Install one, "
                "or unset DT_DSN to use docker exec. Not falling back: that "
                "would reach a different database from the one named."
            )
        argv, stdin = _command_to_stdin(args)
        return [exe, "-d", target] + argv, ({"PGOPTIONS": options} if options else {}), stdin
    return _docker_argv(args, options), {}, None


# psycopg's own placeholder grammar: %s, %(name)s, and %% for a literal percent sign.
_PLACEHOLDER = re.compile(r"%(?:\(([^)]+)\).|.)", re.S)


def _bind(query: str, params: Sequence[Any] | Mapping[str, Any]) -> str:
    """`query` with `params` bound into it by psycopg's client-side binding: each value adapted by `psycopg.sql.Literal`.

    The grammar is psycopg's: `%s` takes the next value of a sequence, `%(name)s` the value of a mapping, and `%%` is a
    literal percent sign once any params are given (with params=None the query is not parsed, as in psycopg). `%t` is
    accepted as psycopg accepts it; `%b`, binary, has no meaning in a statement sent as text. A mismatch raises
    psycopg.ProgrammingError, as psycopg's own cursors do."""
    import psycopg
    from psycopg import sql as _sql

    named = isinstance(params, Mapping)
    if not named and (isinstance(params, (str, bytes)) or not isinstance(params, Sequence)):
        raise TypeError(
            f"params is a sequence (for %s) or a mapping (for %(name)s), not {type(params).__name__}"
        )
    out: list[str] = []
    last, n = 0, 0
    kind: str | None = None
    for m in _PLACEHOLDER.finditer(query):
        out.append(query[last : m.start()])
        last = m.end()
        ph = m.group(0)
        if ph == "%%":
            out.append("%")
            continue
        if ph in ("%(", "% ") or ph[-1] not in "st":
            raise psycopg.ProgrammingError(
                f"only '%s' and '%(name)s' are placeholders here, got {ph!r}; a percent sign in the statement is written '%%'"
            )
        this = "named" if m.group(1) else "positional"
        if kind and kind != this:
            raise psycopg.ProgrammingError("positional and named placeholders cannot be mixed")
        kind = this
        if this == "named":
            if not isinstance(params, Mapping):
                raise psycopg.ProgrammingError("named placeholders need a mapping of params")
            if m.group(1) not in params:
                raise psycopg.ProgrammingError(f"query parameter missing: {m.group(1)}")
            value = params[m.group(1)]
        else:
            if isinstance(params, Mapping):
                raise psycopg.ProgrammingError("positional placeholders need a sequence of params")
            if n >= len(params):
                raise psycopg.ProgrammingError(
                    f"the query has more placeholders than the {len(params)} parameters passed"
                )
            value = params[n]
            n += 1
        out.append(_sql.Literal(value).as_string())
    out.append(query[last:])
    if kind != "named" and n != len(params):
        raise psycopg.ProgrammingError(
            f"the query has {n} placeholders but {len(params)} parameters were passed"
        )
    return "".join(out)


def _statement(query: Query, params: Params = None) -> str:
    """The statement as the text the server receives, the same on both routes.

    A str is used as it is (with params=None, byte for byte what the caller wrote); a psycopg.sql Composable (sql.SQL,
    sql.Identifier, sql.Literal and their compositions) is rendered by psycopg; `params`, when given, are bound by `_bind`."""
    if not isinstance(query, str):
        from psycopg import sql as _sql

        if not isinstance(query, _sql.Composable):
            raise TypeError(
                f"a query is a str or a psycopg.sql Composable, not {type(query).__name__}"
            )
        query = query.as_string()
    return query if params is None else _bind(query, params)


def bind(sql: Query, params: Params = None) -> str:
    """The statement with `params` bound, as text: what `text`, `rows` and `frame` send the server.

    For a database this package has no route to yet: the publication database's tools in db/pub run psql through
    `apply_pub.psql`, which binds with this, so their values are bound the same way as here and never hand-quoted."""
    return _statement(sql, params)


def _conninfo(**defaults: str | None) -> str:
    """DT_DSN, with each of `defaults` that is set added only where the DSN does not name it itself: the way libpq
    treated PGOPTIONS when the psql client was given it in the environment."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    target = dsn() or ""
    named = conninfo_to_dict(target)
    extra = {k: v for k, v in defaults.items() if v and k not in named}
    return make_conninfo(target, **extra) if extra else target


def _connect(conninfo: str) -> "PGconn":
    """A blocking libpq connection through psycopg.pq: no type loaders, so every value stays the server's own text."""
    from psycopg import pq

    return pq.PGconn.connect(conninfo.encode("utf-8"))


_TAGGED_ROWS = (b"INSERT", b"UPDATE", b"DELETE", b"MERGE")


def _tuples(res: "PGresult") -> bytes:
    """A result's rows as `psql -tA` prints them: fields joined by `|`, NULL as empty, each row ended by a newline."""
    if not res.nfields:
        return b""
    return b"".join(
        b"|".join(res.get_value(i, j) or b"" for j in range(res.nfields)) + b"\n"
        for i in range(res.ntuples)
    )


def _render(conn: "PGconn", source: "IO[bytes] | None" = None) -> tuple[int, bytes, bytes]:
    """(return code, stdout bytes, stderr bytes) for the statement just sent on `conn`, as `psql -tA -c` gives them.

    psql 15 and later print every result of a multi-statement command (SHOW_ALL_RESULTS). Rows as `_tuples`; the
    command tag on a line of its own for a statement without rows, and after the rows of INSERT, UPDATE, DELETE or
    MERGE ... RETURNING; nothing for an empty statement. COPY ... TO STDOUT prints its data and no tag (psql does not
    print the tag to the stream the data went to). COPY ... FROM STDIN reads `source` to its end, as psql reads its
    stdin, and prints its tag; with no `source` (text, rows, frame) it is ended with an error, so it fails
    (copy_from_csv and psql() are the routes for inline data). Any error makes the return code 1 and its message,
    libpq's text as psql prints it, the stderr."""
    from psycopg import pq

    st = pq.ExecStatus
    out, err, rc, after_copy = bytearray(), bytearray(), 0, False
    while True:
        res = conn.get_result()
        if res is None:
            break
        s = res.status
        if s == st.TUPLES_OK:
            out += _tuples(res)
            tag = res.command_status or b""
            if tag.startswith(_TAGGED_ROWS):
                out += tag + b"\n"
        elif s == st.COMMAND_OK:
            if not after_copy:
                out += (res.command_status or b"") + b"\n"
        elif s == st.EMPTY_QUERY:
            pass
        elif s == st.COPY_OUT:
            while True:
                nbytes, data = conn.get_copy_data(0)
                if nbytes < 0:
                    break
                out += bytes(data)
        elif s == st.COPY_IN and source is not None:
            while chunk := source.read(1 << 20):
                conn.put_copy_data(chunk)
            conn.put_copy_end()
        elif s == st.COPY_IN:
            conn.put_copy_end(b"dt.db feeds no COPY FROM STDIN here; use copy_from_csv() or psql()")
        else:
            rc = 1
            err += res.error_message or b""
        after_copy = s == st.COPY_OUT
    return rc, bytes(out), bytes(err)


def _driver_run(
    command: str,
    options: str | None = None,
    source: "IO[bytes] | None" = None,
    **defaults: str | None,
) -> tuple[int, bytes, bytes]:
    """(return code, stdout bytes, stderr bytes) of `psql -tA -c command`, reproduced through the driver on DT_DSN.

    One simple-protocol query, as `psql -c` sends it: several statements run in one implicit transaction and an error
    rolls back all of them. `options` reaches the server as libpq's `options` (what PGOPTIONS was to the client); the
    session autocommits, as psql's does. `source` is what psql would read on stdin: the data of a COPY ... FROM STDIN
    (`_render`). A connection that fails gives return code 2, as psql exits with."""
    import psycopg

    conn = _connect(_conninfo(options=options, **defaults))
    try:
        if conn.status != psycopg.pq.ConnStatus.OK:
            return 2, b"", conn.error_message or b"connection failed"
        try:
            conn.send_query(command.encode("utf-8"))
        except psycopg.Error as e:
            return 2, b"", (conn.error_message or str(e).encode("utf-8"))
        return _render(conn, source)
    finally:
        conn.finish()


def _query(command: str, options: str | None = None) -> tuple[int, bytes, bytes]:
    """(return code, stdout bytes, stderr bytes) of `psql -tA -c command` on the route in use.

    The docker route runs that command line in the container, exactly as before. The DSN route runs it through the
    driver (`_driver_run`)."""
    if dsn():
        return _driver_run(command, options)
    p = subprocess.run(
        _docker_argv(["-tAc", command], options), capture_output=True, env=None, stdin=None
    )
    return p.returncode, p.stdout, p.stderr


def _via_docker(
    args: Iterable[str], stdin: IO[bytes] | None = None, options: str | None = None
) -> "subprocess.CompletedProcess[bytes]":
    """Run psql inside the container."""
    return subprocess.run(_docker_argv(args, options), capture_output=True, stdin=stdin)


def psql(
    args: Iterable[str], options: str | None = None, strict: bool = False, **run: Any
) -> "subprocess.CompletedProcess[Any]":
    """Run the psql client with these arguments and return the CompletedProcess.

    `run` goes to subprocess.run unchanged (input, capture_output, check, ...), so
    a caller keeps whatever it did with the return code, stdout and stderr.

    `strict=True` stops the program when psql fails, printing what psql said. It
    is not the default. A move onto this layer keeps the code it replaced
    equivalent, so it may not change behaviour on error. Making a call strict is
    a separate, deliberate change (IWA-66).

    With DT_DSN set, the same arguments go to a local psql client connected to that
    DSN; see `_argv`. There a non-ASCII -c command goes on stdin, so a call that
    also brings its own stdin cannot be served and stops, saying why.

    This is a shell-out to psql on both routes, kept for its existing callers (#345):
    a new caller uses text, rows, frame or copy_from_csv, and the psql-shell-out hook
    (.pre-commit-config.yaml) stops a new file from adding a call.
    """
    cmd, env, command_in = _argv(args, options)
    if command_in is not None:
        if "input" in run or "stdin" in run:
            sys.exit(
                "[db] on the DSN route a -c command with non-ASCII text goes to psql on stdin, "
                "so it cannot also bring its own stdin. Pass the SQL on stdin instead."
            )
        run["input"] = command_in
    if env:
        run["env"] = {**run.get("env", os.environ), **env}
    p = subprocess.run(cmd, **run)
    if strict and p.returncode:
        err = (
            p.stderr.decode("utf-8", "replace") if isinstance(p.stderr, bytes) else (p.stderr or "")
        )
        sys.exit(
            f"[db] psql failed (exit {p.returncode}): {err.strip()[:400] or 'no message captured'}"
        )
    return p


def _fail(sql: str, err: str) -> NoReturn:
    hint = ""
    if not dsn() and "permission denied" in err and os.environ.get(SUPERUSER_ENV) != "1":
        hint = (
            f"\n  this session is {user()}, not the superuser. A deliberate write window sets "
            f"{SUPERUSER_ENV}=1 (docs/runbook/db_write_window.md); nothing else should."
        )
    sys.exit(f"[db] query failed: {err[:400]}\n  sql: {sql.strip()[:200]}{hint}")


def text(sql: Query, options: str | None = None, *, params: Params = None) -> str:
    """A single value or short answer, whitespace stripped, as psql prints it.

    `sql` is a str or a psycopg.sql composition; `params` (a sequence for %s, a mapping for %(name)s) are bound into
    it by the driver, never by hand (`_statement`)."""
    command = _statement(sql, params)
    rc, stdout, stderr = _query(command, options)
    if rc:
        _fail(command, stderr.decode("utf-8", "replace"))
    return stdout.decode("utf-8", "replace").strip()


def rows(
    sql: Query, sep: str = "|", options: str | None = None, *, params: Params = None
) -> list[list[str]]:
    """Split fields, one list per row. Empty result gives an empty list."""
    out = text(sql, options=options, params=params)
    return [l.split(sep) for l in out.splitlines() if l]


def frame(
    sql: Query,
    names: Iterable[str],
    num: Iterable[str] = (),
    options: str | None = None,
    *,
    params: Params = None,
) -> "pd.DataFrame":
    """DataFrame with explicit column names; every column arrives as text.

    Reading everything as text and converting only the named numeric columns is
    deliberate. Station identifiers here include values that look numeric but must
    not be coerced — losing a leading zero silently breaks a join, and a broken
    join shows up as a missing station rather than as an error.

    The query is wrapped in `COPY (...) TO STDOUT WITH CSV` by psycopg.sql composition. COPY takes no bind
    parameters, so `params` are bound client-side (`_bind`), as psycopg's own `Cursor.copy` binds them.
    """
    import pandas as pd
    from psycopg import sql as _sql

    query = _statement(sql, params)
    command = _sql.SQL("COPY ({}) TO STDOUT WITH CSV").format(_sql.SQL(query)).as_string()
    rc, stdout, stderr = _query(command, options)
    if rc:
        _fail(query, stderr.decode("utf-8", "replace"))
    df = pd.read_csv(io.StringIO(stdout.decode("utf-8", "replace")), names=list(names), dtype=str)
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def execute(sql: Query, *, params: Params = None) -> str:
    """Run a statement for its effect. Returns whatever the server prints."""
    return text(sql, params=params)


def copy_from_csv(table_and_columns: Query, path: "str | os.PathLike[str]") -> str:
    """Bulk load a CSV file into a table; the answer is psql's, the tag `COPY n`, on both routes.

    Kept separate from `execute` because it is the only path that moves millions of
    rows, and because the file goes as COPY data, never in the statement: on stdin
    to psql in the container, or through the driver on DT_DSN (`_driver_run`), in
    one statement that loads every row or none. A failure stops the program with
    the server's message on both routes (`_fail`).

    `table_and_columns` is a psycopg.sql composition, for example
    `sql.SQL("{} ({})").format(sql.Identifier("schema", "table"), sql.SQL(", ").join(map(sql.Identifier, columns)))`,
    or a str of SQL the caller wrote (`schema.table(a, b)`), used as it is.
    """
    from psycopg import sql as _sql

    target = (
        table_and_columns
        if isinstance(table_and_columns, _sql.Composable)
        else _sql.SQL(table_and_columns)
    )
    command = _sql.SQL("COPY {} FROM STDIN WITH CSV").format(target).as_string()
    with open(path, "rb") as fh:
        if dsn():
            rc, stdout, stderr = _driver_run(command, source=fh)
        else:
            p = _via_docker(["-c", command], stdin=fh)
            rc, stdout, stderr = p.returncode, p.stdout, p.stderr
    if rc:
        _fail(command, stderr.decode("utf-8", "replace"))
    return stdout.decode("utf-8", "replace").strip()


def describe() -> dict[str, str | None]:
    """Which route is in use — for logs and for the run registry."""
    on_dsn = dsn() is not None
    role: str | None = (
        dsn_file_role()
    )  # a DSN-file role; else None on DT_DSN (its user is the DSN's), the docker exec role otherwise
    if role is None and not on_dsn:
        role = "superuser" if os.environ.get(SUPERUSER_ENV) == "1" else user()
    return {
        "route": "dsn" if on_dsn else "docker exec",
        "container": None if on_dsn else container(),
        "role": role,
        "database": DEFAULT_DB,
    }
