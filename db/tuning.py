#!/usr/bin/env python3
"""The database's performance settings, computed from the host's real memory and CPUs and declared here.

Why not write the values down:
  The current settings live in postgresql.auto.conf inside the volume (written by ALTER SYSTEM), not in code, and are lost
  when the database moves to another host. Carrying the values over is wrong too: shared_buffers=20GB means "16% of a host
  with 125 GB of memory", and on a 32 GB host the database would not start. **Carry the rules; decide the values on site.**

Why not in compose's command:
  As docker-compose.yml notes, command-line arguments take precedence over auto.conf. Written in both places, a later
  ALTER SYSTEM would silently have no effect. **auto.conf stays the single source of truth at run time; this file is how
  it is rebuilt.**

Usage:
  python db/tuning.py                     # compute and print only (the default; safe)
  python db/tuning.py --show-current      # print beside the current values, to see the difference
  python db/tuning.py --apply             # run ALTER SYSTEM and reload
"""
import argparse
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

# -- The rules (set on 2026-07-30 by working back from the settings of the current host, 125.6 GB / 24 CPUs) --
#    The workload is analytical (aggregates that scan 8,760-hour series in full), not OLTP. Lower than the usual
#    OLTP advice (shared_buffers = 25%), with a large effective_cache_size, suits it.
RULES = {
    "shared_buffers":                  ("ram", 0.16, "GB",  1,   64),   # share, floor, ceiling
    "effective_cache_size":            ("ram", 0.40, "GB",  2,  192),
    "maintenance_work_mem":            ("ram", 0.016, "GB", 0.25, 8),
    "work_mem":                        ("fix", 64,   "MB",  None, None),  # multiplied by connections x parallel workers, so never a share
    "wal_buffers":                     ("fix", 80,   "MB",  None, None),
    "max_wal_size":                    ("fix", 1024, "MB",  None, None),
    "max_worker_processes":            ("cpu", 2/3,  "",    4,   32),
    "max_parallel_workers_per_gather": ("fix", 4,    "",    None, None),
}

def host_resources():
    """The host's physical memory (GB) and logical CPU count, on Windows and on Linux."""
    ram = cpu = None
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
              "$c=Get-CimInstance Win32_ComputerSystem;"
              "'{0} {1}' -f $c.TotalPhysicalMemory, $c.NumberOfLogicalProcessors"],
              capture_output=True, text=True, timeout=30)
        if out.returncode == 0 and out.stdout.split():
            b, c = out.stdout.split()
            ram, cpu = int(b)/(1024**3), int(c)
    except Exception:
        pass
    if ram is None:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024**3)
        cpu = os.cpu_count()
    return round(ram, 1), cpu

def compute(ram_gb, cpu):
    out = {}
    for k, (kind, f, unit, lo, hi) in RULES.items():
        if kind == "ram":
            v = ram_gb * f
            if lo is not None: v = max(lo, min(hi, v))
            out[k] = f"{int(round(v*1024)) if unit=='MB' else round(v, 2)}{unit}" if unit else str(int(v))
            if unit == "GB": out[k] = f"{int(round(v))}GB"
        elif kind == "cpu":
            v = max(lo, min(hi, int(cpu * f)))
            out[k] = str(v)
        else:
            out[k] = f"{f}{unit}" if unit else str(f)
    return out

def psql(sql):
    from dt.db import client, retired_names
    os.environ.get("DT_DB_CONTAINER") or sys.exit(
        f"[FATAL] name the container: DT_DB_CONTAINER={retired_names.live('pgdt-db')} (no default)")
    c = client.container()      # a pgdt name is given as the name the container carries today
    p = subprocess.run(["docker", "exec", "-i", c, "psql", "-U", "postgres",
                        "-d", client.DEFAULT_DB, "-tAc", sql], capture_output=True)
    if p.returncode:
        sys.exit("SQL ERR: " + p.stderr.decode("utf-8", "replace")[:300])
    return p.stdout.decode("utf-8", "replace").strip()

def current_sql(name):
    """The current value of one setting; the name is bound."""
    from dt.db import bind
    return bind("SELECT setting||coalesce(unit,'') FROM pg_settings WHERE name=%s", [name])

def alter_sql(name, value):
    """ALTER SYSTEM for one setting of RULES: the name composed as an identifier, the value bound."""
    from dt.db import bind, sql
    return bind(sql.SQL("ALTER SYSTEM SET {} = %s").format(sql.Identifier(name)), [value])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="run ALTER SYSTEM")
    ap.add_argument("--show-current", action="store_true", help="print beside the current values")
    a = ap.parse_args()

    ram, cpu = host_resources()
    want = compute(ram, cpu)
    print(f"host: memory {ram} GB / logical CPUs {cpu}\n")

    cur = {}
    if a.show_current or a.apply:
        for k in want:
            cur[k] = psql(current_sql(k))

    w = max(len(k) for k in want)
    print(f"{'setting':<{w}}  {'computed':>12}" + ("   current" if cur else ""))
    for k, v in want.items():
        print(f"{k:<{w}}  {v:>12}" + (f"   {cur.get(k,'?')}" if cur else ""))

    if not a.apply:
        print("\n(printed only; --apply applies it)")
        return
    for k, v in want.items():
        psql(alter_sql(k, v))
    psql("SELECT pg_reload_conf()")
    print("\nApplied and reloaded.")
    print("★ shared_buffers needs a restart: docker restart $DT_DB_CONTAINER")

if __name__ == "__main__":
    main()
