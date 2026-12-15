#!/usr/bin/env python3
"""Track B1: load Kansai's authoritative roster (the available-capacity list PDF, Kansai's counterpart of TEPCO's
yosochoryu) and reconcile it with the current master.

Authoritative source: data/kansai/pdf/154kv_less_space.pdf (Kansai Transmission and Distribution's grid-connection
available-capacity list, as of 2026-06-23, 36 pages).
  A row is (station code, e.g. a district character followed by "A"; station name; primary kV; secondary kV; units;
  equipment MW; operating MW). 1,573 rows give 1,305 distinct stations (by code).
  Layers: with a 6.6 kV secondary, 1,293 (the distribution substation gold standard); with only a 22 or 33 kV
  secondary, 12 (the intermediate layer, like TEPCO's 22 kV, outside demand conservation).
Coordinates: the placemark names of the matsuo_live KML for Kansai (matsuo_kansai.kml, source catalogue row M1) embed
  the code (district_<name>substation_<code>), so the code joins exactly.
Load: public_data.official_haihen_roster (generic, with a utility column; Chugoku, Tohoku and others go to the same table).
Reconcile: each row is matched to the current master (1,150 after deduplication) by code, then KML name, then master
  name with coordinate proximity, and classed matched / official_only (to be added) / master_only (not in the official
  list: KML phantoms, switching stations and the like).
Usage: python ingest_kansai_official_roster.py        ... parse, load and the reconciliation report
       python ingest_kansai_official_roster.py apply  ... also rebuild the master to follow the official list
"""

import collections
import csv
import io
import json
import math
import re
import sys
import unicodedata

from dt import db as _db
from dt.core import pdf_read
from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
PDF = ROOT / "data/kansai/pdf/154kv_less_space.pdf"
KML = ROOT / "data/kansai/matsuo/matsuo_kansai.kml"
OUT = ROOT / "output/tepco_goldstd"
APPLY = len(sys.argv) > 1 and sys.argv[1] == "apply"


def psql(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], strict=True, capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERROR]", e[:300])
        sys.exit(1)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


def psql_exec(sql):
    r = _db.psql(
        ["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), strict=True, capture_output=True
    )
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERROR]", e[:400])
        sys.exit(1)


ROSTER_RELOAD = (
    "DELETE FROM public_data.official_haihen_roster WHERE utility='KANSAI';\n"
    "\\copy public_data.official_haihen_roster(utility,code,name,layer,sec_kv,pri_kv,units,equip_mw,opcap_mw,lon,lat,master_sid,source_doc,fetched) FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '')\n"
)


# ── the apply step's statements: every value bound (dt.db.bind), the SQL text composed with psycopg.sql ──
def matched_update_sql(sid, at, opcap):
    """A matched station takes the official code, layer and secondary voltages, and the official opcap when it has one."""
    sql = _db.sql
    query = sql.SQL("""UPDATE lab_data.substation_master SET attrs=coalesce(attrs,'{{}}')::jsonb||%(at)s::jsonb,
      opcap_mva={opcap}, source=coalesce(source,'')||'+kansai_official'
      WHERE utility='KANSAI' AND station_id=%(sid)s;""").format(
        opcap=sql.SQL("%(opcap)s") if opcap > 0 else sql.SQL("opcap_mva")
    )
    return _db.bind(query, {"at": at, "sid": sid, "opcap": opcap})


def official_only_insert_sql(sid, name, opcap, k, at):
    """A station only the official list holds: a new row, its point from the KML code join when there is one."""
    sql = _db.sql
    # cjk-ok-begin: data
    query = sql.SQL("""INSERT INTO lab_data.substation_master(utility,station_id,station_name,node_type,voltage_kv,opcap_mva,lon,lat,geom,source,attrs)
      VALUES('KANSAI',%(sid)s,%(name)s,'haihen',6.6,%(opcap)s,%(lon)s,%(lat)s,{geom},'kansai_official_roster',%(at)s::jsonb)
      ON CONFLICT DO NOTHING;""").format(
        geom=sql.SQL("ST_SetSRID(ST_MakePoint(%(lon)s,%(lat)s),4326)") if k else sql.SQL("NULL")
    )
    params = {"sid": sid, "name": name + "変電所", "opcap": opcap or None, "at": at}
    # cjk-ok-end
    params.update(lon=k[0] if k else None, lat=k[1] if k else None)
    return _db.bind(query, params)


def outside_flag_sql(sids):
    """Stations of the master outside the official list are flagged, never deleted; the ids bound one by one."""
    sql = _db.sql
    # cjk-ok-begin: data
    query = sql.SQL("""UPDATE lab_data.substation_master SET attrs=coalesce(attrs,'{{}}')::jsonb||'{{"official_layer":"official外"}}'::jsonb
      WHERE utility='KANSAI' AND station_id IN ({ids});""").format(
        ids=sql.SQL(",").join(sql.Literal(s) for s in sids)
    )
    # cjk-ok-end
    return _db.bind(query)


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_kansai_official_roster.py','substation_master(KANSAI)',%s,
'TrackB1: Kansai now follows the roster of the available-capacity list PDF (a hard source); the matsuo_live KML is demoted to a secondary source of coordinates.');"""


def correction_sql(n_matched, n_added, n_outside):
    return _db.bind(
        CORRECTION_SQL,
        [
            f"official roster reconcile: matched {n_matched}, added {n_added}, flagged {n_outside} outside the "
            "official list, middle→intermediate"
        ],
    )


def norm(s):
    return (
        unicodedata.normalize("NFKC", s)
        .translate(str.maketrans("ヶッ", "ケツ"))  # cjk-ok: data
        .replace("変電所", "")  # cjk-ok: data
        .strip()
    )


# ── 1) parse the PDF (1,573 rows, reconciled against the count of code cells) ─────────
codepat = re.compile(r"^[北南京神姫滋和奈][A-Z]{1,3}\d?$")  # cjk-ok: data


def agg(c):
    v = st[c]
    secs = {r[1] for r in v["rows"]}
    r66 = [r for r in v["rows"] if r[1] == "6.6"]
    layer = "haihen" if r66 else "middle_22_33"
    opcap = max((r[4] for r in (r66 or v["rows"])), default=0)
    units = sum(r[2] for r in (r66 or v["rows"]))
    equip = sum(r[3] for r in (r66 or v["rows"]))
    return dict(
        code=c,
        name=v["name"],
        secs=sorted(secs),
        layer=layer,
        opcap=opcap,
        units=units,
        equip=equip,
        v1s=sorted({r[0] for r in v["rows"]}),
    )


def dist(a, b):
    if None in a or None in b:
        return 9e9
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(math.radians(34.8)), (a[1] - b[1]) * 110540)


def parse_roster(pages):
    """The roster rows of the PDF, each page a list of text pieces (dt.core.pdf_read.page_cells), and the count of code cells.

    A row is seven pieces in a row: code, name, primary kV, secondary kV, units, capacity MW, operating capacity MW.
    """
    rows = []
    ncodelines = 0
    for cells in pages:
        L = [unicodedata.normalize("NFKC", x) for x in cells]
        i = 0
        while i < len(L) - 6:
            if codepat.match(L[i]):
                ncodelines += 1
                if (
                    re.match(r"^\d+(\.\d+)?$", L[i + 2])
                    and re.match(r"^\d+(\.\d+)?(以下)?$", L[i + 3])  # cjk-ok: data
                    and re.match(r"^\d+$", L[i + 4])
                ):
                    try:
                        rows.append(
                            (
                                L[i],
                                L[i + 1],
                                L[i + 2],
                                L[i + 3].replace("以下", ""),  # cjk-ok: data
                                int(L[i + 4]),
                                float(L[i + 5]),
                                float(L[i + 6]),
                            )
                        )
                        i += 7
                        continue
                    except Exception:
                        pass
            i += 1
    return rows, ncodelines


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    global st
    rows, ncodelines = parse_roster(pdf_read.page_cells(PDF))
    assert len(rows) == ncodelines, f"rows missed: {ncodelines - len(rows)}"
    st = collections.defaultdict(lambda: dict(name=None, rows=[]))
    for c, nm, v1, v2, u, eq, op in rows:
        st[c]["name"] = nm
        st[c]["rows"].append((v1, v2, u, eq, op))
    OFF = [agg(c) for c in st]
    n66 = sum(1 for o in OFF if o["layer"] == "haihen")
    print(
        f"[B1] PDF parsed: rows={len(rows)} (code cells {ncodelines}) -> stations={len(OFF)} (distribution 6.6 kV={n66} / intermediate 22, 33 kV={len(OFF) - n66})"
    )
    # ── 2) join the KML by code (coordinates) ─────────────────────────────────────
    ktxt = open(KML, encoding="utf-8").read()
    kml_by_code = {}
    for m in re.finditer(
        r"<Placemark>.*?<name>([^<]*)</name>.*?<coordinates>([^<]+)</coordinates>.*?</Placemark>",
        ktxt,
        re.S,
    ):
        nm = m.group(1).strip()
        co = m.group(2).split()[0].split(",")
        mm = re.search(
            r"_([北南京神姫滋和奈][A-ZＡ-Ｚ]{1,3}\d?)\s*$",  # cjk-ok: data
            unicodedata.normalize("NFKC", nm),
        )
        if mm:
            kml_by_code.setdefault(mm.group(1), (float(co[0]), float(co[1]), nm))
    nk = sum(1 for o in OFF if o["code"] in kml_by_code)
    print(f"[B1] KML joined by code: of {len(OFF)} official stations, {nk} with coordinates")
    # ── 3) reconcile with the current master ──────────────────────────────────────
    M = []
    for sid, nm, lon, lat in psql(
        "SELECT station_id,station_name,coalesce(lon::text,''),coalesce(lat::text,'') FROM lab_data.substation_master WHERE utility='KANSAI' AND node_type='haihen'"
    ):
        M.append(
            dict(
                sid=sid,
                name=nm,
                nn=norm(nm),
                lon=float(lon) if lon else None,
                lat=float(lat) if lat else None,
            )
        )
    m_by_nn = collections.defaultdict(list)
    for m in M:
        m_by_nn[m["nn"]].append(m)
    matched = {}
    used = set()
    # 0) a master name that is the code itself (a row whose name the original KML load failed to parse): join by code
    m_by_code = {m["nn"]: m for m in M if codepat.match(m["nn"])}
    for o in OFF:
        m = m_by_code.get(o["code"])
        if m and m["sid"] not in used:
            matched[o["code"]] = m["sid"]
            used.add(m["sid"])
    # 1) by name (KML coordinate proximity picks among several candidates of the same name)
    for o in OFF:
        if o["code"] in matched:
            continue
        cands = [m for m in m_by_nn.get(norm(o["name"]), []) if m["sid"] not in used]
        k = kml_by_code.get(o["code"])
        best = None
        for m in cands:
            dd = dist((k[0], k[1]) if k else (None, None), (m["lon"], m["lat"]))
            if best is None or dd < best[1]:
                best = (m, dd)
        if best and (len(cands) == 1 or best[1] < 2000 or not k):
            matched[o["code"]] = best[0]["sid"]
            used.add(best[0]["sid"])
    # 2) fallback by coordinate proximity (under 200 m, master rows not yet used)
    for o in OFF:
        if o["code"] in matched:
            continue
        k = kml_by_code.get(o["code"])
        if not k:
            continue
        best = None
        for m in M:
            if m["sid"] in used:
                continue
            dd = dist((k[0], k[1]), (m["lon"], m["lat"]))
            if best is None or dd < best[1]:
                best = (m, dd)
        if best and best[1] < 200:
            matched[o["code"]] = best[0]["sid"]
            used.add(best[0]["sid"])
    off_only = [o for o in OFF if o["code"] not in matched]
    mas_only = [m for m in M if m["sid"] not in used]
    print(
        f"[B1] reconciled: matched={len(matched)} / official_only (not in the master)={len(off_only)} / master_only (not in the official list)={len(mas_only)}"
    )
    print("  official_only, examples:", [(o["code"], o["name"], o["layer"]) for o in off_only[:10]])
    print("  master_only, examples:", [m["name"] for m in mas_only[:12]])
    # the reconciliation TSV
    with open(OUT / "kansai_official_roster_diff.tsv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(
            [
                "kind",
                "code",
                "official_name",
                "layer",
                "secs",
                "opcap_off",
                "master_sid",
                "master_name",
                "kml_coord",
            ]
        )
        for o in OFF:
            k = kml_by_code.get(o["code"])
            sid = matched.get(o["code"], "")
            mn = next((m["name"] for m in M if m["sid"] == sid), "") if sid else ""
            w.writerow(
                [
                    "matched" if sid else "official_only",
                    o["code"],
                    o["name"],
                    o["layer"],
                    "/".join(o["secs"]),
                    o["opcap"],
                    sid,
                    mn,
                    f"{k[0]:.5f},{k[1]:.5f}" if k else "",
                ]
            )
        for m in mas_only:
            w.writerow(["master_only", "", "", "", "", "", m["sid"], m["name"], ""])
    print(f"OK -> {OUT / 'kansai_official_roster_diff.tsv'}")
    # ── 4) load the database (the official roster table, generic) ─────────────────
    psql_exec("""CREATE TABLE IF NOT EXISTS public_data.official_haihen_roster(
  utility text, code text, name text, layer text, sec_kv text, pri_kv text,
  units int, equip_mw numeric, opcap_mw numeric, lon double precision, lat double precision,
  master_sid text, source_doc text, fetched date, PRIMARY KEY(utility,code));""")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t")
    for o in OFF:
        k = kml_by_code.get(o["code"])
        w.writerow(
            [
                "KANSAI",
                o["code"],
                o["name"],
                o["layer"],
                "/".join(o["secs"]),
                "/".join(o["v1s"]),
                o["units"],
                o["equip"],
                o["opcap"],
                f"{k[0]:.6f}" if k else "",
                f"{k[1]:.6f}" if k else "",
                matched.get(o["code"], ""),
                "154kv_less_space.pdf(2026-06-23現在)",  # cjk-ok: data
                "2026-07-07",
            ]
        )
    # the rows are \copy data, never parsed as SQL
    payload = (ROSTER_RELOAD + buf.getvalue()).encode("utf-8")
    r = _db.psql([], input=payload, strict=True, capture_output=True)
    if "ERROR" in r.stderr.decode("utf-8", "replace"):
        print("[DB ERROR]", r.stderr.decode("utf-8", "replace")[:300])
        sys.exit(1)
    print(f"[B1] official_haihen_roster loaded: {len(OFF)} stations")
    if not APPLY:
        print("(reconciliation only; `apply` also rebuilds the master)")
        sys.exit(0)
    # ── 5) APPLY: rebuild the master to follow the official list (a non-destructive remap) ──
    # matched: attrs get the official code, layer and secondary voltages; opcap is updated to the official value.
    for o in OFF:
        sid = matched.get(o["code"])
        if not sid:
            continue
        at = json.dumps(
            {
                "official_code": o["code"],
                "official_layer": o["layer"],
                "official_secs": "/".join(o["secs"]),
            },
            ensure_ascii=False,
        )
        psql_exec(matched_update_sql(sid, at, o["opcap"]))
    # official_only: insert a new row (coordinates from the KML code join; the sid is 'KO_' + code)
    ins = 0
    for o in off_only:
        k = kml_by_code.get(o["code"])
        sid = "KO_" + o["code"]
        at = json.dumps(
            {
                "official_code": o["code"],
                "official_layer": o["layer"],
                "official_secs": "/".join(o["secs"]),
            },
            ensure_ascii=False,
        )
        psql_exec(official_only_insert_sql(sid, o["name"], o["opcap"], k, at))
        ins += 1
    # master_only: flagged as outside the official list, never deleted (Track B2 decides each one)
    if mas_only:
        psql_exec(outside_flag_sql([m["sid"] for m in mas_only]))
    # the intermediate layer (22 or 33 kV secondary only) leaves haihen
    psql_exec("""UPDATE lab_data.substation_master SET node_type='intermediate'
  WHERE utility='KANSAI' AND node_type='haihen' AND attrs->>'official_layer'='middle_22_33';""")
    psql_exec(correction_sql(len(matched), ins, len(mas_only)))
    print(
        f"[apply] matched updated={len(matched)} / added={ins} / flagged outside the official list={len(mas_only)} / intermediate layer split off"
    )
    print("OK (left: estimates for the added stations, Track B2, then coverage, sync and explorer)")


if __name__ == "__main__":
    main()
