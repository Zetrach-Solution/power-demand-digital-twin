#!/usr/bin/env python3
"""Build the L2 canonical roster layer (the three-layer architecture the professor approved on 2026-07-07).

canonical.haihen_roster = the gold-standard list of distribution substations in one national schema (one row per station).
  Built from L1 (the sources as published: tepco_yosochoryu_ss / official_haihen_roster / haihen_capacity), it carries a
  source for every attribute (src_*), the official code as primary key and the document's edition (doc_date).
  From then on the xlsx, the register, the explorer and the estimate's roster read this table alone (no more stitching
  together of scattered TSV and CSV files).

Loads: TEPCO (1,417, on the yosochoryu basis) / KANSAI (1,305, on the available-capacity list) / CHUGOKU (the official CSV,
where possible).
Contract: station count == gold-standard count, a unique primary key, and the coverage of per-attribute sources printed.
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import collections
import csv
import io
import json
import os
import pathlib
import re
import sys
import unicodedata

from dt import db as _db
from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
# Every file this build reads from disk sits in the private data root, not in Git (docs/DATA_CONTRACT.md §5.4), where contract C16b pins
# each one: the internal station list (a one-off input of the register's first build), the third-party KML export of TEPCO's map (source
# catalogue row M1, no redistribution right) and the three TEPCO voltage tables of the register (group B).
PIPELINE_LIST = ROOT / "data" / "external" / "haihen_list_dem_dedup_shiftjis.csv"
TEPCO_KML = ROOT / "data" / "matsuo_live" / "tepco.kml"
GOLDSTD = ROOT / "output" / "tepco_goldstd"
VOLTAGE_CLASS = (
    GOLDSTD / "voltage_class_officialonly.tsv",
    GOLDSTD / "voltage_class_with_matsuo.tsv",
)
VPRI_FROM_FLOW = GOLDSTD / "vpri_from_flow_fy2024.tsv"
# governance/data_files.py's RESTORE_COMMAND (tests/unit/test_third_party_files.py holds them equal).
RESTORE_PRIVATE = "python governance/data_manifest.py --restore-private"


def _require_inputs():
    """Stop before any database call when a file this build reads is absent, and name each one; a missing file would change the roster."""
    missing = [
        str(p) for p in (PIPELINE_LIST, TEPCO_KML, *VOLTAGE_CLASS, VPRI_FROM_FLOW) if not p.exists()
    ]
    if missing:
        sys.exit(
            f"[input] required input missing: {', '.join(missing)}\n"
            f"  Not in Git (the private data root, docs/DATA_CONTRACT.md §5.4): restore it with {RESTORE_PRIVATE}"
        )


TR = str.maketrans("ヶッ⾧", "ケツ長")  # cjk-ok: data


def norm(s):
    # cjk-ok-begin: data
    return unicodedata.normalize("NFKC", str(s)).translate(TR).replace("変電所", "").strip()
    # cjk-ok-end


def cnorm(
    s,
):  # also strips the suffixes of abbreviated station names (Chugoku, Hokkaido: substation and tower marks)
    return (
        norm(s)
        .replace("(変)", "")  # cjk-ok: data
        .replace("(塔)", "")  # cjk-ok: data
        .replace("配電塔", "")  # cjk-ok: data
        .replace("変電塔", "")  # cjk-ok: data
        .strip()
    )


def v2fmt(x):
    f = float(x)
    return str(int(f)) if f == int(f) else f"{f:g}"


def units_official(st):
    """Units = the same set of windings the secondary-voltage column shows (2026-07-09, the professor's correction:
    Wakkanai-Nishi, with 100/33 + 100/6.6, counted as one unit was wrong).
    Note: equipment, operating and available capacity still count only the distribution windings below 7 kV (the
    distribution caliber; no double count with intermediate stations downstream)."""
    src = st["wall"]
    lim = 60 if st["w66"] else 200
    return int(sum((w["nb"] or 0) for w in src if w["v2"] and float(w["v2"]) < lim))


def v2disp_official(st):
    """The secondary voltage shown as the source writes it (2026-07-08, the professor's correction: rounding to
    "6.6 kV or below" hid the official 6 and 3.3 kV windings and the co-located 22 and 33 kV ones).
    Distribution station = every secondary winding below 60 kV (combinations such as 22/6.6 included, in the form of
    Kansai's PDF) / intermediate station = the intermediate secondary (66 and the like; below 200 guards against outliers)."""
    src = st["wall"]
    lim = 60 if st["w66"] else 200
    vs = sorted(
        {v2fmt(w["v2"]) for w in src if w["v2"] and float(w["v2"]) < lim}, key=lambda t: -float(t)
    )
    return "/".join(vs) + "kV" if vs else ""


def psql(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERROR]", e[:400])
        sys.exit(1)
    return [
        ln.split("\t")
        for ln in r.stdout.decode("utf-8").replace("\r\n", "\n").strip().split("\n")
        if ln
    ]


# Write gate (IWA-109). The whole canonical roster is computed from reads alone. Statements
#   that change the database are sent only on a live build: LIVE (--target live) and
#   ALLOW_DB_WRITE=1, and the flag is checked at each write, so an importer that sets LIVE
#   cannot write without it. Otherwise the roster goes to a file, every statement that would
#   have been sent is kept in full, and nothing is written to the database.
LIVE = False
OUT = None
SKIPPED = []
COLS = (
    "utility,official_code,name,name_norm,region_ja,pref,official_no,units,pri_kv,sec_kv,"
    "equip_mw,opcap_mw,aki_mw,lon,lat,src_roster,src_v_pri,src_v_sec,src_capacity,src_coord,"
    "legacy_sid,layer,source_doc,doc_date,src_aki,roster_no,national_id"
).split(",")
ROSTER_AREAS = (
    "TEPCO",
    "KANSAI",
    "CHUGOKU",
    "HOKKAIDO",
    "SHIKOKU",
    "TOHOKU",
    "KYUSHU",
    "HOKURIKU",
    "CHUBU",
    "OKINAWA",
)
# The statements that take a value, bound by dt.db.bind; COVERAGE_SQL's {} is one src_* column of COLS, composed as an identifier.
MASTER_SQL = (
    "SELECT station_id,station_name,coalesce(lon::text,''),coalesce(lat::text,''),"
    "CASE node_type WHEN 'haihen' THEN 0 ELSE 1 END FROM lab_data.substation_master "
    "WHERE utility=%s AND node_type IN ('haihen','intermediate') ORDER BY station_id COLLATE \"C\""
)
COUNT_SQL = "SELECT count(*) FROM canonical.haihen_roster WHERE utility=%s"
COVERAGE_SQL = "SELECT utility, count(*) FILTER (WHERE coalesce({},'')<>'')||'/'||count(*) FROM canonical.haihen_roster GROUP BY utility ORDER BY utility"
# A station of the professor's list added to the TEPCO master; {geom} is ST_SetSRID(ST_MakePoint(%s,%s),4326), or NULL without coordinates.
TEPCO_FILL_SQL = """INSERT INTO lab_data.substation_master(utility,station_id,station_name,node_type,voltage_kv,opcap_mva,lon,lat,geom,pref,source,attrs)
          VALUES('TEPCO',%s,%s,%s,%s,%s,%s,%s,{geom},%s,'haihen_list',%s::jsonb)"""


def tepco_fill_insert(sid, name, node_type, is22, op, lon, lat, pref, attrs):
    """The INSERT of one station of the professor's list into the TEPCO master, its values bound."""
    if lon is not None:
        geom, at = _db.sql.SQL("ST_SetSRID(ST_MakePoint(%s,%s),4326)"), [lon, lat]
    else:
        geom, at = _db.sql.SQL("NULL"), []
    return _db.bind(
        _db.sql.SQL(TEPCO_FILL_SQL).format(geom=geom),
        [sid, name, node_type, 22 if is22 else 6.6, op or None, lon, lat, *at, pref or None, attrs],
    )


def _allowed():
    if os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit(
            "[write] refusing a live write to the canonical roster tables: ALLOW_DB_WRITE=1 is not set"
        )
    from dt.db import lock as _dblock  # a live write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("build_canonical_roster")


def write(sql):
    if LIVE:
        _allowed()
        return psql(sql)
    SKIPPED.append(sql.strip())
    return []


def copy_rows(rows):
    """Replace the ten areas' rows of canonical.haihen_roster. On a live build the DELETE and
    the COPY run in one transaction, so a failed COPY leaves the roster as it was, not empty."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t")
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    if not LIVE:
        with open(OUT, "w", encoding="utf-8", newline="") as fh:
            fh.write(buf.getvalue())
        return
    _allowed()
    cols = ",".join(COLS)
    script = (
        _db.bind(
            "BEGIN;\nDELETE FROM canonical.haihen_roster WHERE utility = ANY(%s);\n",
            [list(ROSTER_AREAS)],
        )
        + f"COPY canonical.haihen_roster({cols}) FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '');\n"
        + buf.getvalue()
        + "\\.\nCOMMIT;\n"
    )
    r = _db.psql(["-v", "ON_ERROR_STOP=1", "-q"], input=script.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if r.returncode or "ERROR" in e:
        print("[DB ERROR] the load was rolled back; the canonical roster is as it was:", e[:400])
        sys.exit(1)


def order_master(rows, u, reg_sids):
    """Order master rows for the per-area name lookups, which keep the first row they
    see for a name (setdefault). Distribution substations come before intermediate
    ones; within one type, a station_id the canonical roster already holds as legacy_sid comes
    first, then the lowest (IWA-109). Rows are (station_id, name, lon, lat, type rank)."""
    return sorted(rows, key=lambda r: (r[4], (u, r[0]) not in reg_sids, r[0]))


def master_rows(u, reg_sids):
    rows = psql(_db.bind(MASTER_SQL, [u]))
    return [
        r[:4]
        for r in order_master([(r[0], r[1], r[2], r[3], int(r[4])) for r in rows], u, reg_sids)
    ]


def choose_code(u, codes, held_codes):
    """The code of a station listed under several official numbers (IWA-109). Keep the
    one the canonical roster already holds, so its roster_no and national_id stay put; otherwise the
    smallest. Before, the first row the database returned won, and these tables have no
    row order of their own. The smallest alone reproduces the canonical roster in 313 of 314
    such stations; the exception, Kyushu's Kashima, is two stations merged by name."""
    codes = sorted(set(c for c in codes if c))
    if not codes:
        return None
    held = [c for c in codes if (u, c) in held_codes]
    return held[0] if len(held) == 1 else codes[0]


# Path dependence, stated plainly (IWA-109). Both rules prefer what the canonical roster
#   already holds, so the roster a build produces depends on the roster it starts from.
#   With roster numbers held, a build that could not see the current roster's codes and
#   legacy_sid values would fall back to the smallest code and the lowest station_id, and
#   would differ from the roster built by 8cc6f7e in these rows (checked 2026-09-12):
#     TOHOKU L01-105 青森    legacy_sid 0400 -> 0393  lon/lat 140.713075, 40.777552 -> 140.712605, 40.777196  (about 56 m)  # cjk-ok: data
#     TOHOKU L02-204 一関    legacy_sid 0637 -> 0579  lon/lat 141.097756, 38.940923 -> 141.097103, 38.940730  (about 60 m)  # cjk-ok: data
#     TOHOKU L04-403 中仙台  legacy_sid 0733 -> 0677  lon/lat 140.878377, 38.264748 -> 140.878543, 38.264727  (about 15 m)  # cjk-ok: data
#     KYUSHU 鹿島   code 離島-28 -> 19-27(1)       TEPCO 美九里  code saitama-193 -> gunma-96  # cjk-ok: data
#   roster_no and national_id are path-dependent as well, and were before this change: they
#   are kept for known (utility, official_code) pairs, and a build from an empty roster assigns
#   every number afresh in sort order. The measured effect of such a build is on IWA-109.
#   Each of the three Tohoku names has two intermediate master entries a few tens of metres
#   apart. 鹿島 is two stations merged by name, an island one (離島-28) and a mainland one  # cjk-ok: data
#   (19-27) (IWA-103). 美九里 is one station listed in two prefectures' yosochoryu tables  # cjk-ok: data
#   with identical figures, so only the code it carries differs.


def main():
    _require_inputs()
    # ── P1: DDL ───────────────────────────────────────────────────────────────────
    write("""CREATE TABLE IF NOT EXISTS canonical.haihen_roster(
      utility text NOT NULL, official_code text NOT NULL,
      name text NOT NULL, name_norm text NOT NULL,
      region_ja text, pref text, official_no text,
      units int, pri_kv text, sec_kv text,
      equip_mw numeric, opcap_mw numeric, aki_mw numeric,
      lon double precision, lat double precision,
      src_roster text, src_v_pri text, src_v_sec text, src_capacity text, src_coord text,
      legacy_sid text, layer text DEFAULT 'haihen',
      source_doc text, doc_date date, ingested_at timestamptz DEFAULT now(),
      PRIMARY KEY(utility, official_code))""")
    write(
        "CREATE INDEX IF NOT EXISTS haihen_roster_sid ON canonical.haihen_roster(utility, legacy_sid)"
    )
    # roster_no = a serial number unique within the area (for display and citation). The official code is kept as it is
    # (for tracing). Once assigned, a number stays.
    write("ALTER TABLE canonical.haihen_roster ADD COLUMN IF NOT EXISTS roster_no int")
    write(
        "CREATE UNIQUE INDEX IF NOT EXISTS haihen_roster_rno ON canonical.haihen_roster(utility, roster_no)"
    )
    # national_id = OCCTO area code x 10000 + roster_no (unique nationally; the leading digits are the area, north to south)
    write("ALTER TABLE canonical.haihen_roster ADD COLUMN IF NOT EXISTS national_id int")
    write(
        "CREATE UNIQUE INDEX IF NOT EXISTS haihen_roster_nid ON canonical.haihen_roster(national_id)"
    )
    write("ALTER TABLE canonical.haihen_roster ADD COLUMN IF NOT EXISTS src_aki text")
    AREA_CODE = {
        "HOKKAIDO": 1,
        "TOHOKU": 2,
        "TEPCO": 3,
        "CHUBU": 4,
        "HOKURIKU": 5,
        "KANSAI": 6,
        "CHUGOKU": 7,
        "SHIKOKU": 8,
        "KYUSHU": 9,
        "OKINAWA": 10,
    }

    # The canonical roster as it stands: roster_no is kept for known (utility, official_code) pairs,
    #   a station listed under several official numbers keeps the code the canonical roster
    #   already holds, and a tie between master entries of one name keeps the station_id it
    #   already holds as legacy_sid. See "Path dependence" above main().
    old = {}
    held_codes = set()
    reg_sids = set()
    have_roster = psql("SELECT to_regclass('canonical.haihen_roster') IS NOT NULL")[0][0] == "t"
    for r in (
        psql(
            "SELECT utility,official_code,coalesce(roster_no::text,''),coalesce(legacy_sid,'') FROM canonical.haihen_roster"
        )
        if have_roster
        else []
    ):
        u, c, n, ls = (r + ["", "", "", ""])[:4]
        held_codes.add((u, c))
        if ls:
            reg_sids.add((u, ls))
        if n:
            old[(u, c)] = int(n)

    def choose(u, codes):
        return choose_code(u, codes, held_codes)

    # P1b: the source ids the src_* columns hold (T1, K1, ...) are described in dbt/seeds/source_catalog.csv, the one home of those rows.
    # dbt builds it into dbt_prod.source_catalog, and canonical.source_catalog becomes a view over it (migrate_071); this build writes neither.

    def v1_src(ev):
        if "潮流実績" in ev:  # cjk-ok: data
            return "TF1"
        if "系統構成図" in ev:  # cjk-ok: data
            return "T2"
        if "実績系統図" in ev:  # cjk-ok: data
            return "T3"
        if "支線" in ev:  # cjk-ok: data
            return "T1"
        if "松尾" in ev or "KML" in ev:  # cjk-ok: data
            return "M1"
        return ""

    # The coordinate source, resolved per row: master.attrs.coord_source (the history of corrections and of moves to
    # official coordinates) -> catalogue id. Without one, the area's default (M1 and the like).
    CSRC = {
        (r2[0], r2[1]): r2[2]
        for r2 in (
            (r + [""] * 3)[:3]
            for r in psql(
                "SELECT utility,station_id,coalesce(attrs->>'coord_source','') FROM lab_data.substation_master"
            )
        )
    }

    def coord_id(u, sid, lon, default):
        if lon is None:
            return ""
        c = CSRC.get((u, sid or ""), "")
        if c.startswith("nominatim"):
            return "G1"
        if c == "chuden_gridmap":
            return "CB1"
        if c.startswith("osm"):
            return "OS1"
        return default

    rows_out = []

    # ── P2: TEPCO (the yosochoryu gold standard, 1,417) ─────────────────────────────────
    # cjk-ok-begin: data   (prefecture names written into the roster's pref column)
    PREFJA = {
        "chiba": "千葉県",
        "gunma": "群馬県",
        "ibaraki": "茨城県",
        "kanagawa": "神奈川県",
        "saitama": "埼玉県",
        "shizuoka": "静岡県",
        "tama": "東京都(多摩地区)",
        "tochigi": "栃木県",
        "tokyo23": "東京都(23区)",
        "yamanashi": "山梨県",
        # cjk-ok-end
    }
    master = {
        sid: (nm, lon, lat, src)
        for sid, nm, lon, lat, src in (
            (r[0], r[1], float(r[2]) if r[2] else None, float(r[3]) if r[3] else None, r[4])
            for r in psql(
                "SELECT station_id,station_name,coalesce(lon::text,''),coalesce(lat::text,''),coalesce(source,'') FROM lab_data.substation_master WHERE utility='TEPCO' AND node_type='haihen' AND coalesce(attrs->>'source','')<>'haihen_list' ORDER BY station_id COLLATE \"C\""
            )
        )
    }
    ss_by_nn = collections.defaultdict(list)
    for pref, no, nm, units, eq, op, aki in psql(
        "SELECT pref,coalesce(no::text,''),name,coalesce(units::text,''),coalesce(equip_mw::text,''),coalesce(opcap_mw::text,''),coalesce(aki_mw::text,'') FROM public_data.tepco_yosochoryu_ss ORDER BY pref COLLATE \"C\", no, name COLLATE \"C\", units, equip_mw, opcap_mw, aki_mw"
    ):
        ss_by_nn[norm(nm)].append((pref, no, units, eq, op, aki))
    v_off = {}
    v_mat = {}
    for path, d in zip(VOLTAGE_CLASS, (v_off, v_mat), strict=True):
        for r in csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"):
            d[(r["pref"], norm(r["name"]))] = (r["voltage"], r["evidence"])
    tf1 = {}  # bank membership in the measured flows (public) -> primary voltage. Ranks above M1, T3 and unknown
    #           (2026-07-08, moving off the third-party KML)
    # _require_inputs stopped the run without it: an absent file would drop this source silently (it was tracked, so always present).
    for r in csv.DictReader(open(VPRI_FROM_FLOW, encoding="utf-8"), delimiter="\t"):
        tf1[r["name_norm"]] = r["v_pri"]
    prof = {}
    for r in csv.DictReader(open(PIPELINE_LIST, encoding="cp932")):
        prof[norm(r["変電所名"])] = r["電圧(二次)(kV)"]  # cjk-ok: data
    kml_pts = []
    ktxt = open(TEPCO_KML, encoding="utf-8", errors="replace").read()
    for m in re.finditer(r"<coordinates>([\d\.,\-\s]+?)</coordinates>", ktxt):
        c = m.group(1).split()[0].split(",")
        try:
            kml_pts.append((float(c[0]), float(c[1])))
        except Exception:
            pass

    def near_kml(lon, lat):
        if lon is None:
            return False
        return any(abs(x - lon) < 0.0015 and abs(y - lat) < 0.0015 for x, y in kml_pts)

    n_no_ss = 0
    for sid, (nm, lon, lat, src) in master.items():
        nn = norm(nm)
        cands = ss_by_nn.get(nn, [])
        pick = choose("TEPCO", [f"{c[0]}-{c[1]}" for c in cands if c[0] and c[1]])
        cand = next((c for c in cands if f"{c[0]}-{c[1]}" == pick), cands[0] if cands else None)
        pref, no, units, eq, op, aki = cand if cand else ("", "", "", "", "", "")
        if not cands:
            n_no_ss += 1
        o = v_off.get((pref, nn))
        mv = v_mat.get((pref, nn))
        if o and o[0] != "不明":  # cjk-ok: data
            v1, ev1 = o
        elif nn in tf1:
            v1, ev1 = tf1[nn], "潮流実績(FY2024 66/154kV zip bank所属)"  # cjk-ok: data
        elif mv and mv[0] != "不明":  # cjk-ok: data
            v1, ev1 = mv
        else:
            v1, ev1 = "不明", (o or mv or ("", "証拠なし"))[1]  # cjk-ok: data
        pv = prof.get(nn) or prof.get(re.sub(r"(局|主)$", "", nn))  # cjk-ok: data
        v2 = ("22kV" if "22" in pv else "6.6kV以下") if pv else ""  # cjk-ok: data
        coord_src = (
            ""
            if lon is None
            else (
                "OS1"
                if CSRC.get(("TEPCO", sid), "").startswith("osm")
                else (
                    "B1"
                    if src == "haihen_master.parquet"
                    else ("M1" if near_kml(lon, lat) else "G1")
                )
            )
        )
        code = f"{pref}-{no}" if pref and no else f"nm-{nn}"
        rows_out.append(
            (
                "TEPCO",
                code,
                nm,
                nn,
                "東京電力PG",  # cjk-ok: data
                PREFJA.get(pref, pref),
                no or None,
                int(float(units)) if units else None,
                v1,
                v2,
                eq or None,
                op or None,
                aki or None,
                lon,
                lat,
                "T1",
                v1_src(ev1),
                "L1" if pv else "",
                "T1",
                coord_src,
                sid,
                "haihen",
                "yosochoryu.pdf 系統構成マッピング",  # cjk-ok: data
                "2026-04-30",
                "T1" if aki else "",
            )
        )
    n_tep_base = sum(1 for r in rows_out if r[0] == "TEPCO")
    print(f"[TEPCO] {n_tep_base} stations (yosochoryu gold standard; unmatched={n_no_ss})")
    assert n_tep_base == 1417, f"the TEPCO base (yosochoryu) is not 1417: {n_tep_base}"

    # ── P2b: TEPCO register fill (stations missing from the yosochoryu table; the professor's instruction, 2026-07-09) ──
    #   Stations on the professor's haihen_list but not in the yosochoryu distribution table (1417, the official gold
    #   standard) are added to the register (completeness first).
    #   ★Calibers kept apart (agreed with the professor): a 22 kV secondary is an extra-high-voltage candidate and is set
    #   apart through layer and attrs.ax_voltage_class.
    #   The register lists them as a complete inventory, but they get no demand estimate (the macro-constraint check runs
    #   later, on its own caliber).
    #   The source is stated as the laboratory's list (L1, unofficial) (gold-standard discipline: kept distinct from the
    #   official yosochoryu).
    # cjk-ok-begin: data   (prefecture names matched against the list's addresses)
    TPREFS = [
        "東京都",
        "神奈川県",
        "埼玉県",
        "千葉県",
        "茨城県",
        "栃木県",
        "群馬県",
        "山梨県",
        "静岡県",
        "福島県",
        "長野県",
        "新潟県",
        # cjk-ok-end
    ]

    def pref_of(a):
        for p in TPREFS:
            if p in (a or ""):
                return p
        return ""

    def _numf(s):
        try:
            return float(str(s or "").replace(",", "").strip()) or None
        except Exception:
            return None

    def relax(s):
        # cjk-ok-begin: data
        return re.sub(
            r"[のノ局主]", "", norm(s)
        )  # absorbs naming differences (a station suffix, a written or omitted no)
        # cjk-ok-end

    hl_full = {}
    for r in csv.DictReader(open(PIPELINE_LIST, encoding="cp932")):
        hl_full[norm(r["変電所名"])] = r  # cjk-ok: data
    have = set(norm(r[2]) for r in rows_out if r[0] == "TEPCO")
    have_relax = set(relax(x) for x in have)
    write(
        "DELETE FROM lab_data.substation_master WHERE utility='TEPCO' AND station_id LIKE 'HL\\_%'"
    )  # idempotent
    n_sup = 0
    n22 = 0
    for nn, r in sorted(hl_full.items()):
        if nn in have or relax(nn) in have_relax:
            continue  # already listed (naming differences included): skip
        v2raw = (r.get("電圧(二次)(kV)") or "").strip()  # cjk-ok: data
        is22 = ("22" in v2raw) and ("6.6" not in v2raw)
        is_mid = "中間" in nn  # cjk-ok: data
        layer = "middle_22_33" if is_mid else "haihen"
        v2disp = "22kV" if is22 else "6.6kV以下"  # cjk-ok: data
        lon = _numf(r.get("longitude"))
        lat = _numf(r.get("latitude"))
        units = _numf(r.get("台数"))  # cjk-ok: data
        eq = _numf(r.get("設備容量(100%×台数)(MW)"))  # cjk-ok: data
        op = _numf(r.get("運用容量値(MW)"))  # cjk-ok: data
        aki = _numf(r.get("空容量(当該設備)(MW)"))  # cjk-ok: data
        v1p = (r.get("電圧(一次)(kV)") or "").strip()  # cjk-ok: data
        v1 = (str(int(float(v1p))) + "kV") if v1p else ""
        pref = pref_of(r.get("住所"))  # cjk-ok: data
        sid = "HL_" + (r.get("id") or nn)
        code = "hl-" + (r.get("id") or nn)
        csrc = "L1" if lon is not None else ""
        rows_out.append(
            (
                "TEPCO",
                code,
                r["変電所名"].strip(),  # cjk-ok: data
                nn,
                "東京電力PG",  # cjk-ok: data
                pref,
                None,
                int(units) if units else None,
                v1,
                v2disp,
                eq,
                op,
                aki,
                lon,
                lat,
                "L1",
                "L1" if v1 else "",
                "L1" if v2raw else "",
                "L1" if op else "",
                csrc,
                sid,
                layer,
                "研究室 配変リスト(haihen_list_dem_dedup・非公式)",  # cjk-ok: data
                "2026-06-01",
                "L1" if aki else "",
            )
        )
        # Into the master (for the map and the caliber flag). attrs.source=haihen_list keeps it out of the main loop;
        # ax_voltage_class sets its caliber apart
        # cjk-ok-begin: data
        at = json.dumps(
            {
                "source": "haihen_list",
                "ax_voltage_class": ("特別高圧" if is22 else "高圧"),
            },
            ensure_ascii=False,
        )
        # cjk-ok-end
        nt = "intermediate" if is_mid else "haihen"
        # cjk-ok-begin: data   (a source column header read for the statement)
        write(tepco_fill_insert(sid, r["変電所名"].strip(), nt, is22, op, lon, lat, pref, at))
        # cjk-ok-end
        n_sup += 1
        n22 += int(is22)
    print(
        f"[TEPCO fill] {n_sup} stations from the professor's list added (laboratory L1; of them 22 kV={n22}, set apart on "
        "the extra-high-voltage caliber; intermediate ones go to the middle layer)"
    )
    n_tep_exp = n_tep_base + n_sup  # contract: base 1417 + fill

    # ── P3: KANSAI (the available-capacity list, 1,305) ──────────────────────────────────
    # cjk-ok-begin: data   (prefecture names written into the roster's pref column)
    KPREF = {
        "北": "大阪府",
        "南": "大阪府",
        "京": "京都府",
        "神": "兵庫県",
        "姫": "兵庫県",
        "滋": "滋賀県",
        "和": "和歌山県",
        "奈": "奈良県",
        # cjk-ok-end
    }
    km = {
        r[0]: (float(r[1]) if r[1] else None, float(r[2]) if r[2] else None)
        for r in psql(
            "SELECT station_id,coalesce(lon::text,''),coalesce(lat::text,'') FROM lab_data.substation_master WHERE utility='KANSAI'"
        )
    }
    for code, nm, layer, sec, pri, units, eq, op, rlon, rlat, msid in psql(
        "SELECT code,name,layer,coalesce(sec_kv,''),coalesce(pri_kv,''),coalesce(units::text,''),"
        "coalesce(equip_mw::text,''),coalesce(opcap_mw::text,''),coalesce(lon::text,''),coalesce(lat::text,''),"
        "coalesce(master_sid,'KO_'||code) FROM public_data.official_haihen_roster WHERE utility='KANSAI' ORDER BY code COLLATE \"C\""
    ):
        # The master is the current truth (it carries the dedup remap and the audit corrections). While a master row exists,
        # a NULL follows the master too (NULL = missing after a rejected collision; falling back to the KML's frozen value
        # (rlon) would bring a rejected misplacement back). The fallback applies only when there is no master row.
        lon, lat = (
            km[msid] if msid in km else ((float(rlon), float(rlat)) if rlon else (None, None))
        )
        coord_src = coord_id("KANSAI", msid, lon, "M1" if rlon else "G1")
        v2 = (
            (sec + "kV") if sec else ""
        )  # as the source writes it: the combined secondary windings 22/6.6 and 33/6.6 of 184 + 83 stations are not
        #    rounded (corrected 2026-07-08)
        rows_out.append(
            (
                "KANSAI",
                code,
                nm + "変電所",  # cjk-ok: data
                norm(nm),
                "関西電力送配電",  # cjk-ok: data
                KPREF.get(code[:1], ""),
                code,
                int(float(units)) if units else None,
                (pri + "kV") if pri else "",
                v2,
                eq or None,
                op or None,
                None,
                lon,
                lat,
                "K1",
                "K1",
                "K1",
                "K1",
                coord_src,
                msid,
                layer,
                "kansai-td 空容量一覧(154kV未満)",  # cjk-ok: data
                "2026-06-23",
                "",
            )
        )
    print(f"[KANSAI] {sum(1 for r in rows_out if r[0] == 'KANSAI')} stations")

    # ── P3b: CHUGOKU (the official available-capacity CSV, built directly from the L1 chugoku_syscapa winding table) ──
    #   The full official number (prefecture letter, circled digit and suffix), the primary voltage and the available
    #   capacity are carried as the source writes them (corrected 2026-07-07 on the professor's comment).
    # cjk-ok-begin: data
    CPREF = {
        "鳥": "鳥取県",
        "島": "島根県",
        "岡": "岡山県",
        "広": "広島県",
        "山": "山口県",
    }
    # cjk-ok-end
    cmast = {}
    cmast2 = {}  # two passes, strict (norm) then relaxed (cnorm); haihen first (the KML draws some stations on several
    #              layers). Different stations sharing a cnorm (a distribution tower and a substation of one name) part in the
    #              strict pass
    for sid, nm, lon, lat in master_rows("CHUGOKU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        cmast.setdefault(norm(nm), v)
        cmast2.setdefault(cnorm(nm), v)
    cst = collections.defaultdict(lambda: dict(w66=[], wall=[], nos=set()))
    for no, nm, v1, v2, nb, eq, op, aki in psql(
        "SELECT coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.chugoku_syscapa ORDER BY station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        # cjk-ok-begin: data
        nm = re.sub(
            r"(変電所|配電塔|\(変\)|\(塔\)).*$",
            r"\1",
            nm,
        )  # merges annotation rows (such as a note on a transformer's contingency rating) into their base station
        # cjk-ok-end
        s = cst[nm]
        base = re.sub(r"-\d+$", "", no).strip()
        if base:
            s["nos"].add(base)
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s["wall"].append(w)
        if v2 and float(v2) < 7:
            s["w66"].append(w)
    n_cg = 0
    for nm, s in cst.items():
        nn = cnorm(nm)
        W = s["w66"] if s["w66"] else s["wall"]
        layer = "haihen" if s["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = sorted(s["nos"])[0] if s["nos"] else f"nm-{nn}"
        sid, lon, lat = cmast.get(norm(nm)) or cmast2.get(nn) or (None, None, None)
        v2disp = v2disp_official(s)
        rows_out.append(
            (
                "CHUGOKU",
                code,
                nm,
                nn,
                "中国電力NW",  # cjk-ok: data
                CPREF.get(code[:1], ""),
                code,
                units_official(s) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "C1",
                "C1" if pris else "",
                "C1",
                "C1",
                coord_id("CHUGOKU", sid, lon, "M1"),
                sid,
                layer,
                "energia 系統空容量一覧CSV(2026-06-26版)",  # cjk-ok: data
                "2026-06-26",
                "C1" if akis else "",
            )
        )
        n_cg += 1
    print(
        f"[CHUGOKU] {n_cg} stations (distribution={sum(1 for nm, s in cst.items() if s['w66'])} intermediate={sum(1 for nm, s in cst.items() if not s['w66'])})"
    )

    # ── P3c: HOKKAIDO (official sys_capa_local01-24 = the L1 hokkaido_syscapa winding table) ──
    hmast = {}
    hmast2 = {}
    for sid, nm, lon, lat in master_rows("HOKKAIDO", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        hmast.setdefault(norm(nm.translate(str.maketrans("蔭智", "陰知"))), v)  # cjk-ok: data
        hmast2.setdefault(cnorm(nm.translate(str.maketrans("蔭智", "陰知"))), v)  # cjk-ok: data
    hst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[]))
    for area, no, nm, v1, v2, nb, eq, op, aki in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.hokkaido_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s = hst[nm]
        if no:
            s["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s["wall"].append(w)
        if v2 and float(v2) < 7:
            s["w66"].append(w)
    n_hk = 0
    for nm, s in hst.items():
        nn = cnorm(nm.translate(str.maketrans("蔭智", "陰知")))  # cjk-ok: data
        W = s["w66"] if s["w66"] else s["wall"]
        layer = "haihen" if s["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("HOKKAIDO", s["codes"]) or f"nm-{nn}"
        sid, lon, lat = (
            hmast.get(norm(nm.translate(str.maketrans("蔭智", "陰知"))))  # cjk-ok: data
            or hmast2.get(nn)
            or (None, None, None)
        )
        v2disp = v2disp_official(s)
        rows_out.append(
            (
                "HOKKAIDO",
                code,
                nm,
                nn,
                "北海道電力NW",  # cjk-ok: data
                "北海道",  # cjk-ok: data
                code,
                units_official(s) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "H1",
                "H1" if pris else "",
                "H1",
                "H1",
                coord_id("HOKKAIDO", sid, lon, "M1"),
                sid,
                layer,
                "hepco 系統情報の公表 sys_capa_local01-24(エリア別更新2025-05〜2026-05)",  # cjk-ok: data
                "2026-05-29",
                "H1" if akis else "",
            )
        )
        n_hk += 1
    print(f"[HOKKAIDO] {n_hk} stations (distribution={sum(1 for s in hst.values() if s['w66'])})")

    # ── P3d: SHIKOKU (official sys_capa_local01-04_tr = L1 shikoku_syscapa) ─────────────
    SPREF = {"01": "香川県", "02": "愛媛県", "03": "徳島県", "04": "高知県"}  # cjk-ok: data
    smast = {}
    smast2 = {}
    for sid, nm, lon, lat in master_rows("SHIKOKU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        smast.setdefault(norm(nm), v)
        smast2.setdefault(cnorm(nm), v)
    sst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[]))
    for area, no, nm, v1, v2, nb, eq, op, aki in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.shikoku_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = sst[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_sk = 0
    for nm, s2 in sst.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("SHIKOKU", s2["codes"]) or f"nm-{nn}"
        sid, lon, lat = smast.get(norm(nm)) or smast2.get(nn) or (None, None, None)
        v2disp = v2disp_official(s2)
        rows_out.append(
            (
                "SHIKOKU",
                code,
                nm,
                nn,
                "四国電力送配電",  # cjk-ok: data
                SPREF.get((code or "L00-")[1:3], ""),
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "S1",
                "S1" if pris else "",
                "S1",
                "S1",
                coord_id("SHIKOKU", sid, lon, "M1"),
                sid,
                layer,
                "yonden 系統構成・予想潮流・空容量 sys_capa_local01-04_tr(2026-06-01版)",  # cjk-ok: data
                "2026-06-01",
                "S1" if akis else "",
            )
        )
        n_sk += 1
    print(f"[SHIKOKU] {n_sk} stations (distribution={sum(1 for s2 in sst.values() if s2['w66'])})")

    # ── P3e: TOHOKU (official sys_capa_local01-07_tr = L1 tohoku_syscapa) ───────────────
    # cjk-ok-begin: data   (prefecture names written into the roster's pref column)
    TPREF = {
        "01": "青森県",
        "02": "岩手県",
        "03": "秋田県",
        "04": "宮城県",
        "05": "山形県",
        "06": "福島県",
        "07": "新潟県",
        # cjk-ok-end
    }

    def tnraw(s):
        return unicodedata.normalize("NFKC", str(s)).replace("変電所", "").strip()  # cjk-ok: data

    # A raw-key tier that tells the small ke from the full-size ke: Tohoku's source writes Rokkasho both ways, as two
    # separate rows (154/66 intermediate and 66/6.6 distribution)
    tmast0 = {}
    tmast = {}
    tmast2 = {}
    for sid, nm, lon, lat in master_rows("TOHOKU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        tmast0.setdefault(tnraw(nm), v)
        tmast.setdefault(norm(nm), v)
        tmast2.setdefault(cnorm(nm), v)
    tst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[], area=None))
    for _r in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.tohoku_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        area, no, nm, v1, v2, nb, eq, op, aki = (_r + [""] * 9)[:9]
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = tst[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_th = 0
    for nm, s2 in tst.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("TOHOKU", s2["codes"]) or f"nm-{nn}"
        s2["area"] = code.split("-", 1)[0].replace("L", "") if s2["codes"] else None
        sid, lon, lat = (
            tmast0.get(tnraw(nm)) or tmast.get(norm(nm)) or tmast2.get(nn) or (None, None, None)
        )
        v2disp = v2disp_official(s2)
        rows_out.append(
            (
                "TOHOKU",
                code,
                nm,
                nn,
                "東北電力NW",  # cjk-ok: data
                TPREF.get(s2["area"] or "", ""),
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "TH1",
                "TH1" if pris else "",
                "TH1",
                "TH1",
                coord_id("TOHOKU", sid, lon, "M1"),
                sid,
                layer,
                "tohoku-nw 予想潮流等一覧表 sys_capa_local01-07_tr(2026-07-03作成)",  # cjk-ok: data
                "2026-07-03",
                "TH1" if akis else "",
            )
        )
        n_th += 1
    print(f"[TOHOKU] {n_th} stations (distribution={sum(1 for s2 in tst.values() if s2['w66'])})")

    # ── P3f: KYUSHU (official transformer CSV zip = L1 kyushu_syscapa) ──────────────────────
    # Prefecture: (1) a station with coordinates = spatial join with the administrative boundaries (National Land Numerical
    # Information); (2) one without = district number -> its main prefecture (from the zip titles; a district spanning
    # prefectures takes the prefecture of its first place name)
    # cjk-ok-begin: data   (prefecture names written into the roster's pref column)
    QPREF = {
        **{str(i): "福岡県" for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14)},
        "11": "大分県",
        "15": "大分県",
        "16": "大分県",
        "17": "大分県",
        "18": "佐賀県",
        "19": "佐賀県",
        "20": "長崎県",
        "21": "長崎県",
        "22": "熊本県",
        "23": "熊本県",
        "24": "熊本県",
        "25": "宮崎県",
        "26": "宮崎県",
        "27": "鹿児島県",
        "28": "鹿児島県",
        "29": "鹿児島県",
        "30": "鹿児島県",
    }  # the islands mix districts 1 to 4 (Nagasaki, Kagoshima): without coordinates they stay empty (missing beats a wrong prefecture)
    # cjk-ok-end
    qpref_geo = {
        r[0]: r[1]
        for r in psql("""SELECT m.station_id, min(b.pref_name) FROM lab_data.substation_master m
      JOIN public_data.admin_boundaries b ON ST_Contains(b.geom, ST_SetSRID(ST_MakePoint(m.lon,m.lat),4326))
      WHERE m.utility='KYUSHU' AND m.lon IS NOT NULL GROUP BY 1""")
    }
    # Island stations without coordinates whose island is known (Aosagaura and Uku = Nagasaki; Kasari = Amami;
    # Wadomari = Okinoerabu)
    # cjk-ok-begin: data   (station names and the prefecture names written into the roster)
    QISLAND = {
        "青砂": "長崎県",
        "宇久": "長崎県",
        "笠利": "鹿児島県",
        "和泊第1": "鹿児島県",
        "和泊第2": "鹿児島県",
        "和泊第3": "鹿児島県",
        # cjk-ok-end
    }
    qmast = {}
    qmast2 = {}
    for sid, nm, lon, lat in master_rows("KYUSHU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        qmast.setdefault(norm(nm), v)
        qmast2.setdefault(cnorm(nm), v)
    qst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[]))
    for _r in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.kyushu_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        area, no, nm, v1, v2, nb, eq, op, aki = (_r + [""] * 9)[:9]
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = qst[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_qs = 0
    for nm, s2 in qst.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("KYUSHU", s2["codes"]) or f"nm-{nn}"
        sid, lon, lat = qmast.get(norm(nm)) or qmast2.get(nn) or (None, None, None)
        v2disp = v2disp_official(s2)
        qpref = qpref_geo.get(sid or "") or QPREF.get(code.split("-")[0], "") or QISLAND.get(nn, "")
        rows_out.append(
            (
                "KYUSHU",
                code,
                nm,
                nn,
                "九州電力送配電",  # cjk-ok: data
                qpref,
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "Q1",
                "Q1" if pris else "",
                "Q1",
                "Q1",
                coord_id("KYUSHU", sid, lon, "M1"),
                sid,
                layer,
                "kyuden 系統情報の公開 変圧器CSV(2026-06-22更新)",  # cjk-ok: data
                "2026-06-22",
                "Q1" if akis else "",
            )
        )
        n_qs += 1
    print(f"[KYUSHU] {n_qs} stations (distribution={sum(1 for s2 in qst.values() if s2['w66'])})")

    # ── P3g: HOKURIKU (official sys_capa_local01-03_tr = L1 hokuriku_syscapa) ───────────
    RPREF = {"01": "富山県", "02": "石川県", "03": "福井県"}  # cjk-ok: data

    def rvstrip(x):
        x = re.sub(r"[\s　]*\d+(?:\.\d+)?/\d+(?:\.\d+)?kV(変電所)?$", "", x)  # cjk-ok: data
        x = re.sub(r"[\s　]*直配$", "", x)  # cjk-ok: data
        return x.strip()

    rmast = {}
    rmast2 = {}
    for sid, nm, lon, lat in master_rows("HOKURIKU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        rmast.setdefault(norm(rvstrip(nm)), v)
        rmast2.setdefault(cnorm(rvstrip(nm)), v)
    rst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[], area=None))
    for _r in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.hokuriku_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        area, no, nm, v1, v2, nb, eq, op, aki = (_r + [""] * 9)[:9]
        nm = rvstrip(nm)
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = rst[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_rk = 0
    for nm, s2 in rst.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("HOKURIKU", s2["codes"]) or f"nm-{nn}"
        s2["area"] = code.split("-", 1)[0].replace("L", "") if s2["codes"] else None
        sid, lon, lat = rmast.get(norm(nm)) or rmast2.get(nn) or (None, None, None)
        v2disp = v2disp_official(s2)
        rows_out.append(
            (
                "HOKURIKU",
                code,
                nm,
                nn,
                "北陸電力送配電",  # cjk-ok: data
                RPREF.get(s2["area"] or "", ""),
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "R1",
                "R1" if pris else "",
                "R1",
                "R1",
                coord_id("HOKURIKU", sid, lon, "M1"),
                sid,
                layer,
                "rikuden 予想潮流等の情報公開 sys_capa_local01-03_tr(2026-06-08更新)",  # cjk-ok: data
                "2026-06-08",
                "R1" if akis else "",
            )
        )
        n_rk += 1
    print(f"[HOKURIKU] {n_rk} stations (distribution={sum(1 for s2 in rst.values() if s2['w66'])})")

    # ── P3h: CHUBU (official list CSV zip = L1 chubu_syscapa) ──────────────────────────
    # cjk-ok-begin: data   (prefecture names written into the roster's pref column)
    CBPREF = {
        "NG": "愛知県",
        "OK": "愛知県",
        "SZ": "静岡県",
        "ME": "三重県",
        "GF": "岐阜県",
        "NN": "長野県",
        # cjk-ok-end
    }

    def cbvkey(x):
        # cjk-ok-begin: data
        return re.sub(r"[のノ之]", "之", re.sub(r"[（(]\d+[)）]$", "", cnorm(x)).strip()).translate(
            str.maketrans("曾靭", "曽靱")
        )
        # cjk-ok-end

    bmast = {}
    bmast2 = {}
    for sid, nm, lon, lat in master_rows("CHUBU", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        bmast.setdefault(norm(nm), v)
        bmast2.setdefault(cbvkey(nm), v)
    bst = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[]))
    for _r in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.chubu_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        area, no, nm, v1, v2, nb, eq, op, aki = (_r + [""] * 9)[:9]
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = bst[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_cb = 0
    for nm, s2 in bst.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("CHUBU", s2["codes"]) or f"nm-{nn}"
        sid, lon, lat = bmast.get(norm(nm)) or bmast2.get(cbvkey(nm)) or (None, None, None)
        v2disp = v2disp_official(s2)
        rows_out.append(
            (
                "CHUBU",
                code,
                nm,
                nn,
                "中部電力PG",  # cjk-ok: data
                CBPREF.get((code or "XX")[:2], ""),
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "CB1",
                "CB1" if pris else "",
                "CB1",
                "CB1",
                coord_id("CHUBU", sid, lon, "M1"),
                sid,
                layer,
                "chuden-pg gridmap 変電所空容量・予想潮流一覧表CSV(2026-07-03更新)",  # cjk-ok: data
                "2026-07-03",
                "CB1" if akis else "",
            )
        )
        n_cb += 1
    print(f"[CHUBU] {n_cb} stations (distribution={sum(1 for s2 in bst.values() if s2['w66'])})")

    # ── P3i: OKINAWA (official con_res_map CSV = L1 okinawa_syscapa) ────────────────────
    def okvkey(x):
        # cjk-ok-begin: data
        return cnorm(x).replace(
            "壺", "壷"
        )  # Tsubogawa: the master and the official list use variant characters
        # cjk-ok-end

    omast = {}
    omast2 = {}
    for sid, nm, lon, lat in master_rows("OKINAWA", reg_sids):
        v = (sid, float(lon) if lon else None, float(lat) if lat else None)
        omast.setdefault(norm(nm), v)
        omast2.setdefault(okvkey(nm), v)
    ost = collections.defaultdict(lambda: dict(w66=[], wall=[], codes=[]))
    for _r in psql(
        "SELECT coalesce(area_no,''),coalesce(station_no,''),station_name,coalesce(v_pri_kv::text,''),coalesce(v_sec_kv::text,''),"
        "coalesce(n_banks::text,''),coalesce(equip_cap_mw::text,''),coalesce(op_cap_mw::text,''),coalesce(aki_mw::text,'') "
        'FROM public_data.okinawa_syscapa ORDER BY area_no COLLATE "C", station_no COLLATE "C", station_name COLLATE "C", v_sec_kv, v_pri_kv, n_banks, equip_cap_mw, op_cap_mw, aki_mw'
    ):
        area, no, nm, v1, v2, nb, eq, op, aki = (_r + [""] * 9)[:9]
        nm = re.sub(r"(変電所|配電塔|変電塔|\(変\)|\(塔\)).*$", r"\1", nm)  # cjk-ok: data
        s2 = ost[nm]
        if no:
            s2["codes"].append(f"{area}-{no}")
        w = dict(
            v1=v1,
            v2=v2,
            nb=float(nb) if nb else 0,
            eq=float(eq) if eq else 0,
            op=float(op) if op else 0,
            aki=float(aki) if aki else None,
        )
        s2["wall"].append(w)
        if v2 and float(v2) < 7:
            s2["w66"].append(w)
    n_ok = 0
    for nm, s2 in ost.items():
        nn = cnorm(nm)
        W = s2["w66"] if s2["w66"] else s2["wall"]
        layer = "haihen" if s2["w66"] else "middle_22_33"
        pris = sorted({int(float(w["v1"])) for w in W if w["v1"]}, reverse=True)
        akis = [w["aki"] for w in W if w["aki"] is not None]
        code = choose("OKINAWA", s2["codes"]) or f"nm-{nn}"
        sid, lon, lat = omast.get(norm(nm)) or omast2.get(okvkey(nm)) or (None, None, None)
        v2disp = v2disp_official(s2)
        rows_out.append(
            (
                "OKINAWA",
                code,
                nm,
                nn,
                "沖縄電力",  # cjk-ok: data
                "沖縄県",  # cjk-ok: data
                code,
                units_official(s2) or None,
                "/".join(f"{p}kV" for p in pris) if pris else "",
                v2disp,
                sum(w["eq"] for w in W) or None,
                sum(w["op"] for w in W) or None,
                (sum(akis) if akis else None),
                lon,
                lat,
                "O1",
                "O1" if pris else "",
                "O1",
                "O1",
                coord_id(
                    "OKINAWA", sid, lon, "G1"
                ),  # Okinawa: the third-party KML is under maintenance, so coordinates come from Nominatim (G1)
                sid,
                layer,
                "okiden 空容量マッピングならびに運用容量等一覧表CSV(2026-06-19更新, 2026年5月末時点)",  # cjk-ok: data
                "2026-06-19",
                "O1" if akis else "",
            )
        )
        n_ok += 1
    print(f"[OKINAWA] {n_ok} stations (distribution={sum(1 for s2 in ost.values() if s2['w66'])})")

    # ── roster_no assignment (stable: a known (utility, official_code) keeps its number; a new one gets max+1) ──
    def natkey(s):
        return re.sub(r"\d+", lambda m: m.group().zfill(6), str(s or ""))

    # cjk-ok-begin: data   (prefecture names as they appear in the roster's pref column)
    PREF_ORD = {
        p: i
        for i, p in enumerate(
            [
                "東京都(23区)",
                "東京都(多摩地区)",
                "神奈川県",
                "埼玉県",
                "千葉県",
                "茨城県",
                "群馬県",
                "栃木県",
                "静岡県",
                "山梨県",
                # cjk-ok-end
            ]
        )
    }
    by_util = collections.defaultdict(list)
    for i, r in enumerate(rows_out):
        by_util[r[0]].append(i)
    rno = {}
    for u, idxs in by_util.items():
        mx = max([v for (uu, _), v in old.items() if uu == u], default=0)
        for i in sorted(
            idxs,
            key=lambda i: (
                PREF_ORD.get(rows_out[i][5], 99),
                natkey(rows_out[i][6]),
                rows_out[i][3],
            ),
        ):
            key = (u, rows_out[i][1])
            if key in old:
                rno[i] = old[key]
            else:
                mx += 1
                rno[i] = mx
    rows_out = [
        r + (rno[i], AREA_CODE.get(r[0], 0) * 10000 + rno[i]) for i, r in enumerate(rows_out)
    ]

    # ── Load and contract ────────────────────────────────────────────────────────────
    copy_rows(rows_out)  # DELETE and COPY in one transaction (IWA-109)
    print()
    print("=== contract check ===")
    for u, exp in (
        ("TEPCO", n_tep_exp),
        ("KANSAI", 1305),
        ("CHUGOKU", n_cg),
        ("HOKKAIDO", n_hk),
        ("SHIKOKU", n_sk),
        ("TOHOKU", n_th),
        ("KYUSHU", n_qs),
        ("HOKURIKU", n_rk),
        ("CHUBU", n_cb),
        ("OKINAWA", n_ok),
    ):
        n = (
            int(psql(_db.bind(COUNT_SQL, [u]))[0][0])
            if LIVE
            else sum(1 for x in rows_out if x[0] == u)
        )
        ok = "OK" if n == exp else "★MISMATCH"
        print(f"  {u}: {n} (expected {exp}) {ok}")
    print("  coverage of per-attribute sources:")
    for col in ("src_v_pri", "src_v_sec", "src_capacity", "src_coord"):
        if LIVE:
            r = psql(
                _db.bind(_db.sql.SQL(COVERAGE_SQL).format(_db.sql.Identifier(col)))
            )
        else:
            ci = COLS.index(col)
            r = [
                [
                    u,
                    f"{sum(1 for x in rows_out if x[0] == u and x[ci] not in (None, ''))}/{sum(1 for x in rows_out if x[0] == u)}",
                ]
                for u in sorted({x[0] for x in rows_out})
            ]
        print(f"    {col}: " + "  ".join(f"{a}={b}" for a, b in r))
    # cjk-ok-begin: data   (the reason is a value stored in canonical.correction_log)
    write("""INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
    ('build_canonical_roster.py','canonical.haihen_roster','build L2 canonical roster (TEPCO+KANSAI+CHUGOKU)',
    '三層アーキテクチャ: 公式PDF/CSV由来の金標準ロスターをDB基盤化(逐属性出典+公式コード主鍵+doc_date)。散在TSV拼装の廃止(2026-07-07 先生承認)')""")
    # cjk-ok-end
    if LIVE:
        print("OK -> canonical.haihen_roster")
    else:
        stm = pathlib.Path(OUT).with_suffix(".statements.json")
        stm.write_text(json.dumps(SKIPPED, ensure_ascii=False, indent=0), encoding="utf-8")
        print(f"OK -> {OUT} (dry run: {len(SKIPPED)} statements not sent, listed in {stm})")


if __name__ == "__main__":
    # IWA-109: by default the canonical roster goes to a file and the database is not
    #   written. A live build rewrites canonical.haihen_roster, correction_log
    #   and the TEPCO HL_ rows of lab_data.substation_master, so it needs both flags.
    import argparse
    import tempfile

    ap = argparse.ArgumentParser(
        description="Build the canonical roster (canonical.haihen_roster)."
    )
    ap.add_argument("--target", choices=("file", "live"), default="file")
    ap.add_argument(
        "--out",
        default=str(
            pathlib.Path(tempfile.gettempdir()) / f"canonical_roster_dryrun_{os.getpid()}.tsv"
        ),
    )
    a = ap.parse_args()
    out = pathlib.Path(a.out).resolve()
    for d in (ROOT / "output", ROOT / "artifacts"):
        if d.resolve() == out or d.resolve() in out.parents:
            sys.exit(
                f"[out] {out} is under {d}: the map server serves output/ and artifacts/ is tracked. "
                "Write the dry run somewhere else, such as the system temp directory."
            )
    if a.target == "live":
        if os.environ.get("ALLOW_DB_WRITE") != "1":
            sys.exit(
                "[write] --target live rewrites canonical.haihen_roster and related tables; "
                "set ALLOW_DB_WRITE=1 to allow it."
            )
        LIVE = True
    OUT = str(out)
    main()
