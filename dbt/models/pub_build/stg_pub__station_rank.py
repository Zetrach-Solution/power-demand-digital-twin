"""The run's hourly ranks as the rows of pub.station_rank and pub_internal.station_rank_strict (#1598, epic #1395): (rank_set, station_key, rank), rank_set
member or strict, rank one little-endian uint16 value per hour of the fiscal year. A table of the pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub;
pub_station_rank and pub_station_rank_strict merge it into the run's rows.

The rule is not restated here: dt/publish/station_rank.py (plan, values_of) is loaded by file path, as dbt's lock has not the dt package; it needs numpy
alone. The sets and the area are the run's pub.station (utility, rank_eligible_member) joined to pub_internal.station_internal (rank_eligible_strict), as
dbt's roster build wrote them; the value ranked is the float16 net of pub.station_series (source pgdt_pub.estimated_net_flow) for the run, read in key order
and CHUNK stations per request. Each stop raises ValueError, so `dbt build` fails at this stage and nothing is written: a station of the strict set that is
not in the member set, a member station with no series, ranks that differ at 48 fixed hours from a direct count made without the rule's sort (the number of
values strictly below the station's own, plus one; 0 where the value is not finite), and every stop of the rule (RankStop, raised again). The run is the
config value run_id and the rule's file station_rank_file (pub_build.yml), relative to dbt/."""

import importlib.util
import re

import numpy as np

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
REFERENCE_COUNT = 48


def reference_hours(hours):
    """The REFERENCE_COUNT fixed hours checked in a year of `hours` hours (the series' own length): evenly spaced from hour 0."""
    return tuple(range(0, hours, hours // REFERENCE_COUNT))[:REFERENCE_COUNT]


def rule(station_rank_file):
    """station_rank, loaded by path: it imports numpy alone."""
    spec = importlib.util.spec_from_file_location("pgdt_station_rank", station_rank_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def series(session, run_id, chunk=CHUNK):
    """{key: float16 bytes} of the net of the run's stations, read `chunk` per request in key order."""
    out, offset = {}, 0
    while True:
        got = session.execute("select station_key, net from stg_pub__station_rank_series where run_id = ? order by station_key limit ? offset ?",
                              [run_id, int(chunk), int(offset)]).fetchall()
        out.update((key, bytes(net)) for key, net in got)
        if len(got) < chunk:
            return out
        offset += chunk


def stations(flags, nets):
    """The rule's input from [(key, utility, member, strict)] and the run's nets, in key byte order: member stations only. Raises on a set's stop."""
    out = []
    for key, utility, member, strict in sorted(flags, key=lambda f: f[0].encode("utf-8")):
        if strict and not member:
            raise ValueError(f"stop: {key} is in the strict set but not in the member set")
        if member:
            if key not in nets:
                raise ValueError(f"stop: {key} is in the member set and pub.station_series has no series for it")
            out.append({"key": key, "area": utility, "member": bool(member), "strict": bool(strict), "net": nets[key]})
    return out


def reference_problems(rank_rule, group_of, member, strict, hours=None):
    """Where the ranks differ from a direct count made without the rule's sort: rank = 1 + the number of values strictly below the station's own, among the
    stations of the same set and area; 0 where the value is not finite. Checked at `hours` (by default reference_hours of the series' length) for every row
    of both sets; the first five problems."""
    problems = []
    for name, ranks in (("member", member), ("strict", strict)):
        for area in sorted({s["area"] for s in group_of}):
            group = [s for s in group_of if s["area"] == area and s[name] and s["key"] in ranks]
            if not group:
                continue
            values = np.stack([rank_rule.values_of(s["net"]) for s in group])
            stored = [np.frombuffer(ranks[s["key"]], dtype="<u2") for s in group]
            for hour in hours if hours is not None else reference_hours(values.shape[1]):
                column = values[:, hour]
                for i, s in enumerate(group):
                    want = 1 + int(np.count_nonzero(column < column[i])) if np.isfinite(column[i]) else 0
                    if int(stored[i][hour]) != want:
                        problems.append(f"{name} {s['key']} hour {hour}: rank {int(stored[i][hour])}, direct count {want}")
                        if len(problems) >= 5:
                            return problems
    return problems


def ranks(rank_rule, flags, nets):
    """[(rank_set, station_key, rank bytes)], member then strict, each in key byte order. Raises on every stop."""
    group = stations(flags, nets)
    try:
        member, strict, _ = rank_rule.plan(group)
    except SystemExit as stop:                                          # RankStop, from this copy of the rule or another
        raise ValueError(str(stop)) from None
    problems = reference_problems(rank_rule, group, member, strict)
    if problems:
        raise ValueError("stop: the ranks differ from a direct count: " + "; ".join(problems))
    return [(name, key, ranked[key]) for name, ranked in (("member", member), ("strict", strict)) for key in sorted(ranked, key=lambda k: k.encode("utf-8"))]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    rank_rule = rule(dbt.config.get("station_rank_file"))
    dbt.ref("pub_station").create_view("stg_pub__station_rank_roster", replace=True)
    dbt.ref("pub_station_internal").create_view("stg_pub__station_rank_internal", replace=True)
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__station_rank_series", replace=True)
    flags = session.execute("select s.station_key, s.utility, s.rank_eligible_member, i.rank_eligible_strict from stg_pub__station_rank_roster as s"
                            " join stg_pub__station_rank_internal as i on i.run_id = s.run_id and i.station_key = s.station_key where s.run_id = ?",
                            [run_id]).fetchall()
    rows = ranks(rank_rule, flags, series(session, run_id))
    session.execute("create or replace temp table stg_pub__station_rank_rows (rank_set varchar, station_key varchar, rank blob)")
    session.executemany("insert into stg_pub__station_rank_rows values (?, ?, ?)", rows)
    return session.table("stg_pub__station_rank_rows")
