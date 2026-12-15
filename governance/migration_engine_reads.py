#!/usr/bin/env python3
"""Does a migration change what the engine reads? (IWA-138)

**THIS EXECUTES THE MIGRATION ON A LIVE DATABASE.** It is not a static check. The migration runs for real, inside BEGIN ... ROLLBACK,
as whoever dt.db connects as (the superuser through docker exec, unless DT_DSN names a role). It will not start without --execute
and a named target (DT_DSN, DT_DB_CONTAINER or --target), and it never falls back to a default database. Reading a migration without
running it is what `--queries` is for (no database is touched).

Why this exists
---------------
golden.py never runs the engine, and engine_equivalence.py runs two commits against the
same live database: once a migration is applied, both sides read the migrated objects and
agree. A migration that changed one value in a view the engine reads could move every
estimate while both checks pass. That is a checker that quietly narrows (CLAUDE.md).

What it does
------------
It takes the engine's own queries: every `qdf` call that compute_region's readers make,
for every area. They are recorded by running the readers with the database replaced, so
no database is needed, and the list follows the engine as it changes. If the engine
issues a query the recording misses, the tool stops rather than check less.

Then, in one psql session:

    BEGIN
      fingerprint each query's result      (row count, and an order-free sum of row hashes)
      txid_current()                       (the tripwire)
      run the migration
      txid_current()                       (the same transaction, or ESCAPED)
      fingerprint each query's result again
    ROLLBACK

It reports every query whose result moved.

**The migration must not be committed.** The script ends in ROLLBACK, a failed statement
stops it before anything else runs (ON_ERROR_STOP), and a session that ends without COMMIT
is rolled back by the server. Before connecting, the migration is read with its string
literals, dollar-quoted bodies and comments blanked out, and refused if what is left
holds any of:
- transaction control anywhere (BEGIN, COMMIT, END, ROLLBACK, ABORT, SAVEPOINT, RELEASE,
  START / PREPARE TRANSACTION, and `AND CHAIN`, on any line, with or without `;`);
- a backslash, which only a psql meta-command (\\c, \\gexec, \\!, \\i, …) would put there;
- COPY, which reads or writes files, or reads the rest of this script as its data;
- a statement that cannot be rolled back or acts outside the database (CONCURRENTLY,
  VACUUM, ALTER SYSTEM, dblink, lo_import, …).

**These guards are against accidents, not malice.** A text scan can be defeated, so there
is a tripwire as well. If txid_current() differs after the migration, the migration ended
the transaction, and its changes may be committed. That is reported as ESCAPED, loudly,
and is never a pass. One trace survives a proper rollback: a sequence advanced by
nextval().

**Who it runs as.** It runs as whoever dt.db connects as. That is psql in the container as
the superuser, unless DT_DSN names a role; the role is printed with every
result. As the superuser, a migration that escaped the transaction could do anything,
which is why the guards above exist. A migration that needs rights the connecting role
lacks fails, and that is reported as "could not rehearse", never as a pass.

Which migrations need it
------------------------
Any whose text names an object the engine reads (`--queries` lists them).

    python governance/migration_engine_reads.py --queries                      # offline: the engine's queries and what they read
    DT_DB_CONTAINER=<db> python governance/migration_engine_reads.py --execute db/migrate_0NN.sql
                                                                               # RUNS IT ON <db>, rolled back. SAME 0, MOVED 1,
                                                                               # could not rehearse 2, ESCAPED 3
    DT_DB_CONTAINER=<db> python governance/migration_engine_reads.py --execute --self-test
                                                                               # RUNS planted changes on <db>, rolled back

Exit 2, "could not rehearse", is also what a migration that stops on its own error gets (permission denied, a missing object): the
server rolls the transaction back, and the guards above refused every way a migration could end it first. Exit 3, ESCAPED, is kept for
what cannot be told apart from a commit: the tripwire changed, or psql was lost between the two tripwires.
"""
import uuid
import argparse
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dt.db import sql as _sql  # noqa: E402  psycopg.sql: names and fragments composed, never formatted into the SQL (#345)

ENGINE = ROOT / "dt" / "engine" / "estimate" / "v6_5" / "engine.py"
READERS = ("covariates", "roster_levels", "residuals", "pv_profile")   # everything compute_region reads
SCHEMAS = ("canonical", "lab_data", "public_data", "validation", "staging", "raw_data", "metadata")
STATEMENT_TIMEOUT = "30min"                    # each statement; the whole session has TIMEOUT_S
TIMEOUT_S = 4 * 3600


class CannotRehearse(Exception):
    """The answer is neither SAME nor MOVED: nothing was proved."""


class Escaped(Exception):
    """The migration ended the rehearsal's transaction: its changes may be committed."""


# ── the engine's queries ─────────────────────────────────────────────────────

def engine_queries(areas=None):
    """[(area, reader, sql)] for every query compute_region's readers issue, recorded offline.

    Each reader runs with `qdf` replaced by a recorder that returns an empty frame. A reader
    may stop on the empty frame after its queries; that is expected. The number recorded per
    area must equal the number of `qdf(` calls in the engine's source, or the tool stops.
    """
    import pandas as pd
    from dt.engine.estimate.v6_5 import engine as E
    regions = list(E.REGIONS)
    unknown = sorted(set(areas or ()) - set(regions))
    if unknown:
        raise CannotRehearse(f"unknown areas {unknown}; the engine has {regions}")
    wanted = [u for u in regions if u in areas] if areas else regions
    recorded = []

    def recorder(sql, names, num=()):
        recorded.append(sql)
        return pd.DataFrame({n: pd.Series(dtype="float64" if n in num else "object") for n in names})

    real, E.qdf = E.qdf, recorder
    out = []
    try:
        for u in wanted:
            for r in READERS:
                n0 = len(recorded)
                try:
                    getattr(E, r)(u)
                except Exception:                  # noqa: BLE001  stopped on the empty frame
                    pass
                out += [(u, r, s) for s in recorded[n0:]]
    finally:
        E.qdf = real
    calls = len(re.findall(r"\bqdf\(", ENGINE.read_text(encoding="utf-8"))) - 1   # less its def
    for u in wanted:
        got = sum(1 for a, _, _ in out if a == u)
        if got != calls:
            raise CannotRehearse(f"{u}: recorded {got} queries, but the engine has {calls} qdf calls. "
                                 f"A reader is missing from READERS, or one stopped before its "
                                 f"query; the tool would check less than the engine reads.")
    return out


def objects(sql):
    """schema.table names a query reads, lower-cased and sorted."""
    return sorted(set(f"{s}.{t}" for s, t in re.findall(
        r"\b(" + "|".join(SCHEMAS) + r")\.([a-z_][a-z0-9_]*)", sql.lower())))


# ── the migration ────────────────────────────────────────────────────────────

def code_only(sql):
    """`sql` with string literals, quoted identifiers, dollar-quoted bodies and comments
    replaced by spaces, so a scan sees only what the server would parse as statements.
    Line breaks are kept. An unterminated literal or comment blanks the rest, and leaves a
    NUL at the end so that refusals() can refuse it."""
    out, i, n = [], 0, len(sql)
    unterminated = False

    def blank(s):
        return "".join("\n" if c == "\n" else " " for c in s)

    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
        elif sql.startswith("/*", i):                     # comments nest in PostgreSQL
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            unterminated |= depth > 0
        elif c == "$" and (m := re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])):
            tag = m.group(0)
            j = sql.find(tag, i + len(tag))
            unterminated |= j < 0
            j = n if j < 0 else j + len(tag)
        elif c in "'\"":
            escaped = c == "'" and i > 0 and sql[i - 1] in "eE" and (i < 2 or not sql[i - 2].isalnum())
            j, closed = i + 1, False
            while j < n:
                if escaped and sql[j] == "\\":
                    j += 2
                    continue
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:         # a doubled quote
                        j += 2
                        continue
                    j, closed = j + 1, True
                    break
                j += 1
            unterminated |= not closed
        else:
            out.append(c)
            i += 1
            continue
        out.append(blank(sql[i:j]))
        i = j
    return "".join(out) + ("\0" if unterminated else "")


_TX = re.compile(r"\b(BEGIN|COMMIT|ROLLBACK|ABORT|SAVEPOINT|RELEASE|START\s+TRANSACTION|"
                 r"PREPARE\s+TRANSACTION|AND\s+(?:NO\s+)?CHAIN)\b"
                 # END ends a transaction, or a CASE; only the first is alone before ; or the end
                 r"|\bEND\b(?:\s+(?:WORK|TRANSACTION))?(?:\s+AND\s+(?:NO\s+)?CHAIN)?\s*(?:;|\Z)", re.I)
_COPY = re.compile(r"\bCOPY\b", re.I)
_OUTSIDE = re.compile(r"\b(CONCURRENTLY|VACUUM|ALTER\s+SYSTEM|CREATE\s+DATABASE|DROP\s+DATABASE|"
                      r"CREATE\s+TABLESPACE|DROP\s+TABLESPACE|REINDEX\s+(?:DATABASE|SYSTEM)|"
                      r"dblink\w*|pg_terminate_backend|pg_cancel_backend|lo_import|lo_export|"
                      r"pg_read_file|pg_write_file|pg_read_binary_file)\b", re.I)


def refusals(sql):
    """Why this migration cannot be rehearsed inside a rolled-back transaction ([] if it can)."""
    s = code_only(sql)
    out = ["an unterminated string, dollar-quote or comment, which would swallow the rest of "
           "the session, ROLLBACK included"] if s.endswith("\0") else []
    out += [f"transaction control: {' '.join(m.group(0).split())}" for m in _TX.finditer(s)]
    out += [f"a backslash (a psql meta-command) on line {s[:m.start()].count(chr(10)) + 1}"
            for m in re.finditer(r"\\", s)]
    out += ["COPY, which reads or writes files, or would read this script as data" for _ in _COPY.finditer(s)][:1]
    out += [f"a statement that cannot be rolled back or acts outside the database: {m.group(0)}"
            for m in _OUTSIDE.finditer(s)]
    return out


def fingerprint_sql(i, phase, sql):
    """One row: phase|i|rows|sum of the first 64 bits of each row's md5, whatever the row order."""
    return _sql.SQL("SELECT {}, {}, count(*), coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) FROM ({}) q;").format(
        _sql.Literal(phase), _sql.Literal(i), _sql.SQL(sql.strip().rstrip(";"))).as_string()


def script(queries, migration_sql):
    """The whole session. It commits nothing; see the module docstring."""
    lines = ["BEGIN;", "SET LOCAL lock_timeout = '10s';",
             f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}';",
             "SELECT 'role', 0, 0, current_user;"]
    lines += [fingerprint_sql(i, "before", s) for i, (_, _, s) in enumerate(queries)]
    lines += ["SELECT 'txid', 0, 0, txid_current();"]
    lines += ["-- the migration, rehearsed", migration_sql.rstrip(), ";", "-- end of the migration"]
    lines += ["SELECT 'txid', 1, 0, txid_current();"]
    lines += [fingerprint_sql(i, "after", s) for i, (_, _, s) in enumerate(queries)]
    lines += ["ROLLBACK;"]
    return "\n".join(lines) + "\n"


def parse(stdout):
    fp = {"before": {}, "after": {}, "txid": {}, "role": {}}
    for line in stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) == 4 and parts[0] in fp:
            fp[parts[0]][int(parts[1])] = (int(parts[2]), parts[3])
    return fp


def moved(queries, fp):
    """[(area, reader, objects, before, after)] for each query whose result changed.

    Raises Escaped when the transaction changed across the migration, and CannotRehearse
    when anything came back short."""
    tx = fp.get("txid", {})
    if 0 in tx and 1 in tx and tx[0] != tx[1]:
        raise Escaped(f"txid_current() was {tx[0][1]} before the migration and {tx[1][1]} after: the "
                      f"migration ended the rehearsal's transaction, and its changes may be committed")
    if 0 in tx and 1 not in tx:
        raise Escaped("the migration began, and the tripwire after it did not come back, so whether "
                      "anything was committed is unknown")
    if 0 not in tx:
        raise CannotRehearse("the transaction tripwire did not come back before the migration")
    n = len(queries)
    for phase in ("before", "after"):
        if sorted(fp[phase]) != list(range(n)):
            raise CannotRehearse(f"{len(fp[phase])} of {n} fingerprints came back {phase} the migration")
    return [(a, r, objects(s), fp["before"][i], fp["after"][i])
            for i, (a, r, s) in enumerate(queries) if fp["before"][i] != fp["after"][i]]


_LOST = re.compile(r"server closed the connection|connection to server|terminating connection|could not (?:receive|send) data|"
                   r"connection (?:reset|timed out)|server terminated abnormally|canceling statement due to", re.I)


def _stopped_by_a_statement_error(err):
    """True when psql's last word is a plain statement error (ON_ERROR_STOP), not a lost connection or a cancel."""
    return bool(re.search(r"^(?:psql:.*)?ERROR:", err, re.M)) and not _LOST.search(err)


def require_explicit_target(execute, target=None):
    """The migration is run for real, so it needs --execute and a database named on purpose."""
    if not execute:
        raise CannotRehearse("this executes the migration on a live database (rolled back at the end); say so with --execute")
    if target:
        os.environ["DT_DB_CONTAINER"] = target
    if not (os.environ.get("DT_DSN") or os.environ.get("DT_DB_CONTAINER")):
        raise CannotRehearse("no target: set DT_DB_CONTAINER or DT_DSN, or pass --target <container>; there is no default database")


def rehearse(migration_sql, areas=None, db=None):
    """(queries, moved, role). Raises CannotRehearse when nothing was proved, Escaped when
    the migration left the transaction."""
    why = refusals(migration_sql)
    if why:
        raise CannotRehearse("refused before connecting: " + "; ".join(why))
    queries = engine_queries(areas)
    if db is None:
        from dt import db
    p = db.psql(["-X", "-q", "-tA", "-F", "|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
                input=script(queries, migration_sql).encode("utf-8"), capture_output=True, timeout=TIMEOUT_S)
    fp = parse(p.stdout.decode("utf-8", "replace"))
    role = fp["role"].get(0, (0, "?"))[1]
    tx = fp["txid"]
    err = p.stderr.decode("utf-8", "replace").strip()
    if 0 in tx and 1 in tx and tx[0] != tx[1]:          # before any other verdict, even on an error
        moved(queries, fp)
    if p.returncode and 0 in tx and 1 not in tx and _stopped_by_a_statement_error(err):
        raise CannotRehearse(f"psql exit {p.returncode} as {role}: the migration stopped on its own error, so the second tripwire never "
                             f"ran. The server rolls the transaction back, and nothing here could have committed it (the scan refused "
                             f"every way a migration can end it). {err[-600:]}")
    if p.returncode and 0 in tx and 1 not in tx:
        raise Escaped(f"psql exit {p.returncode} as {role} after the migration began, and the tripwire "
                      f"after it did not come back, so whether anything was committed is unknown. "
                      f"{err[-600:]}")
    if p.returncode:
        where = ("before the migration began" if 0 not in tx else
                 "after the migration, inside the same transaction, which the server rolls back")
        raise CannotRehearse(f"psql exit {p.returncode} as {role}, {where}; nothing was committed. {err[-600:]}")
    return queries, moved(queries, fp), role


# ── the self-test ────────────────────────────────────────────────────────────

# One household more in one mesh that TEPCO's covariates query reads. Rolled back.
# Both are rolled back, and both are written so that two self-tests running at once cannot collide
# (IWA-150): the planted change locks the first eligible row nobody else holds (SKIP LOCKED) instead of
# always the same one, and the unrelated table carries a per-process name instead of a fixed one.
PLANTED = """UPDATE public_data.census_mesh_1km SET households = coalesce(households, 0) + 1
 WHERE mesh_1km = (SELECT c.mesh_1km FROM public_data.census_mesh_1km c
                    WHERE c.mesh_1km IN (SELECT a.mesh_code FROM canonical.mesh_substation_allocation a
                                          WHERE a.utility = 'TEPCO' AND a.weight > 0)
                    ORDER BY c.mesh_1km FOR UPDATE OF c SKIP LOCKED LIMIT 1)"""
# A table nothing reads, created and filled.
_SELFTEST_TABLE = "pgdt_iwa138_selftest_" + uuid.uuid4().hex[:8]
UNRELATED = _sql.SQL("CREATE TABLE {t} (x int);INSERT INTO {t} VALUES (1)").format(t=_sql.Identifier("staging", _SELFTEST_TABLE)).as_string()


def self_test():
    """(ok, lines). Three cases: a refusal before connecting, a planted change caught, an
    unrelated one SAME."""
    lines, ok = [], True
    try:
        rehearse("UPDATE public_data.census_mesh_1km SET households = 1; COMMIT AND CHAIN")
        lines.append("  ★FAILED  a migration with its own COMMIT was not refused")
        ok = False
    except CannotRehearse as e:
        before = str(e).startswith("refused before connecting")
        lines.append(f"  {'bites  ' if before else '★FAILED'} own transaction control is refused "
                     f"{'before connecting' if before else 'only after connecting'}: {str(e)[:80]}")
        ok &= before
    for label, sql, want_moved in (("a planted change to a table the engine reads", PLANTED, True),
                                   ("an unrelated change", UNRELATED, False)):
        try:
            q, m, role = rehearse(sql, areas=["TEPCO"])
        except (CannotRehearse, Escaped) as e:
            lines.append(f"  ★FAILED  {label}: {type(e).__name__}: {e}")
            ok = False
            continue
        if bool(m) == want_moved:
            what = ", ".join(sorted({o for _, _, objs, _, _ in m for o in objs})) if m else "nothing"
            lines.append(f"  bites   {label}: {'MOVED' if m else 'SAME'} as {role} "
                         f"({len(m)} of {len(q)} queries; {what})")
        else:
            lines.append(f"  ★FAILED  {label}: {'MOVED' if m else 'SAME'}, expected {'MOVED' if want_moved else 'SAME'}")
            ok = False
    return ok, lines


# ── the command ──────────────────────────────────────────────────────────────

def main(argv=None):
    getattr(sys.stdout, "reconfigure", lambda **k: None)(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Does a migration change what the engine reads? WARNING: this EXECUTES the migration on a live "
                                              "database (inside BEGIN...ROLLBACK). It needs --execute and a named target.")
    ap.add_argument("migration", nargs="?")
    ap.add_argument("--areas", help="comma-separated; all by default")
    ap.add_argument("--queries", action="store_true", help="list the engine's queries and what they read")
    ap.add_argument("--self-test", action="store_true", help="runs planted changes on the target database, rolled back (needs --execute)")
    ap.add_argument("--execute", action="store_true", help="required: acknowledges that the migration is RUN on the target database")
    ap.add_argument("--target", help="container to run against (sets DT_DB_CONTAINER); DT_DSN or DT_DB_CONTAINER also name a target")
    a = ap.parse_args(argv)
    areas = [x.strip().upper() for x in a.areas.split(",")] if a.areas else None
    try:
        if a.queries:
            q = engine_queries(areas)
            per = {}
            for _, r, s in q:
                per.setdefault(r, set()).update(objects(s))
            print(f"{len(q)} queries, {len(q) // max(1, len({x[0] for x in q}))} per area, in {', '.join(READERS)}:")
            for r, objs in per.items():
                print(f"  {r}: {', '.join(sorted(objs))}")
            return 0
        if a.self_test:
            require_explicit_target(a.execute, a.target)
            ok, lines = self_test()
            print("migration_engine_reads self-test")
            print("\n".join(lines))
            print("verdict: the check bites" if ok else "verdict: ★the check does not bite; do not rely on it")
            return 0 if ok else 1
        if not a.migration:
            ap.error("give a migration file, --queries or --self-test")
        require_explicit_target(a.execute, a.target)
        path = pathlib.Path(a.migration)
        q, m, role = rehearse(path.read_text(encoding="utf-8"), areas)
    except Escaped as e:
        print(f"★ESCAPED: {e}. Check the database now: this is not a pass, and nothing here "
              f"can say that the migration was rolled back.")
        return 3
    except CannotRehearse as e:
        print(f"COULD NOT REHEARSE: {e}")
        return 2
    if not m:
        print(f"SAME: {path.name} leaves all {len(q)} of the engine's query results unchanged "
              f"(rehearsed as {role}, rolled back)")
        return 0
    print(f"MOVED: {path.name} changes {len(m)} of the engine's {len(q)} query results "
          f"(rehearsed as {role}, rolled back):")
    for area, reader, objs, b, c in m:
        print(f"  {area} {reader} ({', '.join(objs)}): rows {b[0]} -> {c[0]}, hash sum {b[1]} -> {c[1]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
