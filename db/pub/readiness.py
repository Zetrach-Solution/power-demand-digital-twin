#!/usr/bin/env python3
"""What the demo build still lacks in the publication database, read, never written (checklist item 8 of the ESI phase-4 demo).

    PGDT_PUB_DSN_RO=postgresql://pub_api_ro:...@127.0.0.1:55433/pgdt_pub  [PGDT_PUB_DSN_INTERNAL=...]  python db/pub/readiness.py

It connects as the API's own roles (pub_api_ro, and pub_api_internal when its DSN is given), in read-only sessions, refuses any other role, and prints one line per
prerequisite: OK, or MISSING with what to do. Exit 1 when anything is missing. It answers the question the web build cannot: whether the API would serve a sealed run with
every table of fill 1, the map's scale, the opening finding's agreement, the key numbers and the product text the pages quote. pub_internal tables are checked only
with the internal DSN; without it they are listed as NOT CHECKED, which is not OK.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from dt.api.store import PubStore  # noqa: E402
from dt.core.seal import FILL_1_TABLES, SEAL_NAME  # noqa: E402

ROLES = {"PGDT_PUB_DSN_RO": "pub_api_ro", "PGDT_PUB_DSN_INTERNAL": "pub_api_internal"}
DEFINITIONS = ("headroom_map_scale_mw", "headroom_gridlines_mw", "opening_finding_agreed", "share_below_zero_rule_agreed") + tuple(PubStore.FRAME_DEFINITIONS)     # the frame names are the API's own
KEY_NUMBERS = ("headroom.share_of_hours", "headroom.n_no_value", "stations.headline")
GATEWAY_ENV = ("PGDT_PUB_DSN_RO", "PGDT_PUB_DSN_INTERNAL", "PGDT_ISSUER")


def connect(env_name, env=os.environ, driver=None):
    """A read-only connection as the role the variable is for, or None when the variable is unset. A DSN that connects as another role is an error, not a skip."""
    dsn = env.get(env_name)
    if not dsn:
        return None
    if driver is None:
        import psycopg
        driver = psycopg.connect
    conn = driver(dsn, autocommit=True, connect_timeout=5, options="-c default_transaction_read_only=on")
    who = conn.execute("SELECT current_user").fetchone()[0]
    if who != ROLES[env_name]:
        raise SystemExit(f"{env_name} connects as {who!r}, not {ROLES[env_name]!r}: refusing")
    return conn


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def check(ro, internal, env=os.environ):
    """[(status, subject, detail)] with status OK, MISSING or NOT CHECKED. `ro` and `internal` are connections (internal may be None)."""
    out = []
    sealed = one(ro, "SELECT i.run_id, i.built_at FROM metadata.build_info i JOIN metadata.build_definition d ON d.run_id = i.run_id AND d.name = %s AND d.value = i.run_id "
                     "ORDER BY i.built_at DESC, i.run_id DESC LIMIT 1", (SEAL_NAME,))
    if not sealed:
        latest = one(ro, "SELECT run_id FROM metadata.build_info ORDER BY built_at DESC, run_id DESC LIMIT 1")
        out.append(("MISSING", "a sealed run", f"the API serves nothing; the newest run is {latest[0][0]!r}, unsealed. Seal it with db/pub/seal_run.py after the Validator's acceptance and the Lead's GO"
                    if latest else "no run at all in metadata.build_info: load fill 1 first (the loaders under db/pub/)"))
        run = latest[0][0] if latest else None
    else:
        run = sealed[0][0]
        out.append(("OK", "a sealed run", run))
    if run is None:
        return out
    for table in FILL_1_TABLES:
        conn = internal if table.startswith("pub_internal.") else ro
        if conn is None:
            out.append(("NOT CHECKED", table, "needs PGDT_PUB_DSN_INTERNAL"))
            continue
        n = one(conn, f"SELECT count(*) FROM {table} WHERE run_id = %s", (run,))[0][0]  # noqa: S608 (FILL_1_TABLES)
        out.append(("OK" if n else "MISSING", table, f"{n} rows" if n else f"no rows for {run}: load it (db/pub/load_*.py), then re-run the Validator's acceptance"))
    have = {r[0] for r in one(ro, "SELECT name FROM metadata.build_definition WHERE run_id = %s", (run,))}
    for name in DEFINITIONS:
        out.append(("OK" if name in have else "MISSING", f"build definition {name}", "" if name in have else "record it (dt/publish/build_record.py, db/pub/load_build_record.py)"))
    keys = {r[0] for r in one(ro, "SELECT key FROM pub.key_number WHERE run_id = %s", (run,))}
    for name in KEY_NUMBERS:
        out.append(("OK" if name in keys else "MISSING", f"key number {name}", "" if name in keys else "regenerate docs/key_numbers.json (dt/publish/gen_key_numbers.py) and build it (dbt build --target pub --select tag:pub_build, from dbt/)"))
    langs = {r[0]: r[1] for r in one(ro, "SELECT lang, count(*) FROM pub.product_copy WHERE run_id = %s AND key NOT IN ('_copy.order', '_copy.commit') GROUP BY lang", (run,))}
    for lang in ("en", "ja"):
        out.append(("OK" if langs.get(lang) else "MISSING", f"product text ({lang})", f"{langs.get(lang, 0)} rows" if langs.get(lang) else "build it (dbt build --target pub --select tag:pub_build, from dbt/)"))
    for name in GATEWAY_ENV:
        out.append(("OK" if env.get(name) else "MISSING", f"API environment {name}", "" if env.get(name) else "set it in the stack's env file (conf/gateway/env.template)"))
    return out


def main(env=os.environ):
    ro = connect("PGDT_PUB_DSN_RO", env)
    if ro is None:
        sys.exit("PGDT_PUB_DSN_RO is not set: nothing to read")
    results = check(ro, connect("PGDT_PUB_DSN_INTERNAL", env), env)
    for status, subject, detail in results:
        print(f"{status:<11} {subject}" + (f"  -  {detail}" if detail else ""))
    bad = [r for r in results if r[0] != "OK"]
    print(f"\n{len(results) - len(bad)} of {len(results)} OK; {len(bad)} not.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
