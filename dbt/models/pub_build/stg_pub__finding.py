"""The run's findings as the rows of pub.finding and pub_internal.finding (#1605, epic #1395): (audience, key, body), audience member or internal, key
opening_finding, peak_finder or share_below_zero, body the finding as JSON text. A table of the pub target's in-memory catalog (database memory): nothing
of it reaches pgdt_pub; pub_finding and pub_finding_internal merge it into the run's rows.

The rules are not restated here: dt/publish/findings.py (opening_finding, peak_finder, share_below_zero) is loaded by file path, as dbt's lock has not the
dt package; it needs numpy and fractions. dt/api/disclose.py (MEMBER_HIDDEN; the standard library alone) is placed in sys.modules as dt.api.disclose,
under empty dt and dt.api modules where none exist. The sets and the area are the run's pub.station (utility, rank_eligible_member) joined to
pub_internal.station_internal (rank_eligible_strict), as dbt's roster build wrote them; the area order is the run's pub.area, north_south then utility in
byte order; the value is the float16 net of pub.station_series (source pgdt_pub.estimated_net_flow) for the run, read in key order and CHUNK stations
per request; the margin and the two agreed flags are the run's named build definitions (opening_finding_margin_pp, opening_finding_agreed,
share_below_zero_rule_agreed), which load_build_record.py records. Each stop raises ValueError, so `dbt build` fails at this stage and nothing is
written: the run not in metadata.build_info, no area, a missing or malformed definition, a strict station outside the member set, a member station with
no series, a member body holding a key only the strict side may carry, and every stop of the rule (FindingStop, raised again).

Each body is json.dumps of the rule's value with every object's keys in jsonb's order (the shorter key first, then byte order), so the stage's text and
the stored jsonb read back alike. The run is the config value run_id and the rules' files findings_file and disclose_file (pub_build.yml), relative to
dbt/."""

import importlib.util
import json
import re
import sys
import types

import numpy as np

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEYS = ("opening_finding", "peak_finder", "share_below_zero")
AUDIENCES = ("member", "internal")
STRICT_ONLY = frozenset(["reason"])                     # keys only the strict (internal) finding carries; decision 0038 widened MEMBER_HIDDEN, not this list
DEFINITIONS = ("opening_finding_margin_pp", "opening_finding_agreed", "share_below_zero_rule_agreed")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rule(findings_file, disclose_file):
    """(findings, disclose), loaded by path; disclose as dt.api.disclose, under empty dt and dt.api modules unless they exist."""
    for name in ("dt", "dt.api"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    disclose = _module("dt.api.disclose", disclose_file)
    return _module("pgdt_findings", findings_file), disclose


def parse_definitions(got):
    """The run's definitions from {name: value}: the margin a number (an integer where it is whole) and the two flags 0 or 1."""
    missing = [n for n in DEFINITIONS if n not in got]
    if missing:
        raise ValueError(f"stop: the run records no {', '.join(missing)}: a named build definition, load the build record first")
    try:
        margin = float(got["opening_finding_margin_pp"])
    except ValueError as e:
        raise ValueError(f"stop: a build definition is not a number: {e}") from None
    out = dict(margin_pp=int(margin) if margin == int(margin) else margin)
    for key, name in (("opening_agreed", "opening_finding_agreed"), ("share_agreed", "share_below_zero_rule_agreed")):
        if got[name] not in ("0", "1"):
            raise ValueError(f"stop: {name} must be 0 or 1, not {got[name]!r}")
        out[key] = got[name] == "1"
    return out


def leaks(body, hidden, path="body"):
    """Where a member body holds a key that only the strict side may carry: one of `hidden`, `reason`, or one containing strict or tier."""
    found = []
    if isinstance(body, dict):
        for key, value in body.items():
            low = str(key).lower()
            if key in hidden or key in STRICT_ONLY or "strict" in low or "tier" in low:
                found.append(f"{path}.{key}")
            found += leaks(value, hidden, f"{path}.{key}")
    elif isinstance(body, list):
        for i, item in enumerate(body):
            found += leaks(item, hidden, f"{path}[{i}]")
    return found


def jsonb_order(value):
    """The value with every object's keys in jsonb's order: the shorter key first, then byte order."""
    if isinstance(value, dict):
        return dict((k, jsonb_order(value[k])) for k in sorted(value, key=lambda k: (len(k.encode("utf-8")), k.encode("utf-8"))))
    if isinstance(value, list):
        return [jsonb_order(v) for v in value]
    return value


def series(session, run_id, chunk=CHUNK):
    """{key: float16 bytes} of the net of the run's stations, read `chunk` per request in key order."""
    out, offset = dict(), 0
    while True:
        got = session.execute("select station_key, net from stg_pub__finding_series where run_id = ? order by station_key limit ? offset ?",
                              [run_id, int(chunk), int(offset)]).fetchall()
        out.update((key, bytes(net)) for key, net in got)
        if len(got) < chunk:
            return out
        offset += chunk


def stations(flags, nets):
    """[{key, area, member, strict, net}] of the member stations, in key byte order, from [(key, utility, member, strict)]. Raises on a set's stop."""
    out = []
    for key, utility, member, strict in sorted(flags, key=lambda f: f[0].encode("utf-8")):
        if strict and not member:
            raise ValueError(f"stop: {key} is in the strict set but not in the member set")
        if member:
            if key not in nets:
                raise ValueError(f"stop: {key} is in the member set and pub.station_series has no series for it")
            out.append(dict(key=key, area=utility, member=bool(member), strict=bool(strict), net=nets[key]))
    return out


def bodies(findings_rule, group, area_order, d, register_count, run_id):
    """audience -> key -> body, the rule's bodies on each audience's set. Raises on every stop of the rule (FindingStop, raised again)."""
    out = dict()
    try:
        for audience in AUDIENCES:
            flag = "member" if audience == "member" else "strict"
            entries = [dict(key=s["key"], area=s["area"], values=np.frombuffer(s["net"], dtype="<f2").astype(np.float64)) for s in group if s[flag]]
            out[audience] = dict(
                opening_finding=findings_rule.opening_finding(entries, area_order, margin_pp=d["margin_pp"], agreed=d["opening_agreed"], build_id=run_id),
                peak_finder=findings_rule.peak_finder(entries, build_id=run_id),
                share_below_zero=findings_rule.share_below_zero(entries, area_order, register_count=register_count, agreed=d["share_agreed"], build_id=run_id))
    except findings_rule.FindingStop as stop:
        raise ValueError(str(stop)) from None
    return out


def rows(findings_rule, hidden, flags, nets, area_order, definitions, run_id):
    """[(audience, key, body as JSON text)], member then internal, each in KEYS order. Raises on every stop."""
    d = parse_definitions(definitions)
    if not area_order:
        raise ValueError(f"pub.area holds no area for run {run_id}: build the areas first")
    built = bodies(findings_rule, stations(flags, nets), area_order, d, len(flags), run_id)
    found = leaks(built["member"], hidden)
    if found:
        raise ValueError(f"stop: a member body holds a key only the strict side may carry: {', '.join(found[:5])}")
    return [(a, k, json.dumps(jsonb_order(built[a][k]), ensure_ascii=False, allow_nan=False)) for a in AUDIENCES for k in KEYS]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    findings_rule, disclose = rule(dbt.config.get("findings_file"), dbt.config.get("disclose_file"))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__finding_build", replace=True)
    dbt.source("pgdt_pub", "build_definition").create_view("stg_pub__finding_definition", replace=True)
    dbt.ref("pub_station").create_view("stg_pub__finding_roster", replace=True)
    dbt.ref("pub_station_internal").create_view("stg_pub__finding_internal", replace=True)
    dbt.ref("pub_area").create_view("stg_pub__finding_area", replace=True)
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__finding_series", replace=True)
    if session.execute("select count(*) from stg_pub__finding_build where run_id = ?", [run_id]).fetchone()[0] != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    flags = session.execute("select s.station_key, s.utility, s.rank_eligible_member, i.rank_eligible_strict from stg_pub__finding_roster as s"
                            " join stg_pub__finding_internal as i on i.run_id = s.run_id and i.station_key = s.station_key where s.run_id = ?",
                            [run_id]).fetchall()
    areas = session.execute("select north_south, utility from stg_pub__finding_area where run_id = ?", [run_id]).fetchall()
    area_order = [u for _, u in sorted(areas, key=lambda a: (a[0], a[1].encode("utf-8")))]
    definitions = dict(session.execute("select name, value from stg_pub__finding_definition where run_id = ? and name in (?, ?, ?)",
                                       [run_id, *DEFINITIONS]).fetchall())
    out = rows(findings_rule, disclose.MEMBER_HIDDEN, flags, series(session, run_id), area_order, definitions, run_id)
    session.execute("create or replace temp table stg_pub__finding_rows (audience varchar, key varchar, body varchar)")
    session.executemany("insert into stg_pub__finding_rows values (?, ?, ?)", out)
    return session.table("stg_pub__finding_rows")
