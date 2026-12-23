#!/usr/bin/env python3
"""Load TEPCO's FY2024 power flow (66 kV, 154 kV and the backbone) into flow_measured, value for value; with it all
ten utility areas are loaded.

Layout: one header row ("time, <station>(substation) - 1B, <station>(substation) - <line>, ...") and hourly data, cp932.
A bank column (NB) is a transformer (6.6 kV secondary: distribution substation demand); any other column is a line. The
scope is 66kV, 154kV or kikan, the publisher's directory. Raw values, nothing estimated. The old utility_flow rows (TEPCO
FY2023, with same-name collisions) are not carried over."""

import csv
import datetime
import glob
import json
import os
import re
import subprocess
import sys

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[2])
FLOW = f"{ROOT}/data/flow_fy2024"
from dt import db as _db
from dt.ingest import flow_reload
from dt.ingest import flow_source_hash as _fsh


def psql(sql, params=None):
    """Run one statement; `params` are bound into it by dt.db.bind (a sequence for %s, a mapping for %(name)s)."""
    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-tAc", _db.bind(sql, params)], capture_output=True)
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    return p.stdout.decode("utf-8", "replace").strip()


# The load's statements. Every value is bound (dt.db.bind through psql() above), never formatted into the text (#345);
# for the values a load passes, the bound text is the text the loader wrote before (tests/unit/test_flow_loader_binds.py).
# cjk-ok-begin: data
SOURCE_CATALOG_SQL = """INSERT INTO metadata.source_catalog(source_id,dataset_name,provider,tier,category,official_url,
    license,data_period,original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
  VALUES(%(sid)s,'TEPCO 潮流実績(66/154kV/基幹) FY2024','東京電力パワーグリッド','public','flow',
    'https://www.tepco.co.jp/pg/consignment/system/',%(licence)s,'FY2024 (2024-04-01〜2025-03-31 8760h)',
    'csv',%(file_name)s,'data/flow_fy2024',%(n_bytes)s,'cp932','2026-07-07',
    'ingest_flow_measured_tepco','raw values as published, nothing estimated. The bank columns are the same source as the distribution substation demand truth (consistent with validation.tepco_bank_fy2024_full)')
  ON CONFLICT (source_id) DO UPDATE SET license=EXCLUDED.license, notes=EXCLUDED.notes, registered_at=now()"""
# cjk-ok-end
RAW_INGESTION_SQL = """INSERT INTO metadata.raw_ingestion
  (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
  VALUES(%(sid)s,'public_data','flow_measured',%(spec)s::jsonb,
    'dt/ingest/ingest_flow_measured_tepco.py',%(git)s,'partial','ingest_flow_measured_tepco','TEPCO FY2024 flow') RETURNING ingestion_id"""
N_ROWS_SQL = "SELECT count(*) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"
N_DEVICES_SQL = "SELECT count(DISTINCT equipment_id) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"


def source_catalog_statement(*, sid, licence, n_files, n_bytes):
    """(query, params) of the source's metadata.source_catalog row."""
    # cjk-ok-begin: data
    return SOURCE_CATALOG_SQL, {
        "sid": sid,
        "licence": licence,
        "file_name": f"{n_files}ファイル(tyouryu_*kV.zip展開)",
        "n_bytes": int(n_bytes),
    }
    # cjk-ok-end


def raw_ingestion_statement(*, sid, spec, git):
    """(query, params) of the load's batch in metadata.raw_ingestion, status 'partial'."""
    return RAW_INGESTION_SQL, {
        "sid": sid,
        "spec": json.dumps(spec, ensure_ascii=False),
        "git": git,
    }


def fy_of(ts):
    return ts.year if ts.month >= 4 else ts.year - 1


_num = re.compile(r"^-?\d+(\.\d+)?$")


def val(x):
    s = str(x).strip().replace(",", "") if x is not None else ""
    if s in ("", "-", "−", "－", "—", "―"):
        return None
    return float(s) if _num.match(s) else None


_DT = re.compile(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})\D+(\d{1,2})")


def ts_of(x):
    m = _DT.search(str(x))
    if not m:
        return None
    y, mo, d, h = map(int, m.groups())
    try:
        return datetime.datetime(y, mo, d, h)
    except ValueError:
        return None


from dt.ingest import flow_declaration as _decl


def main():
    """The load: everything that parses the command line, takes the writer lock or touches the database. Importing the module does none of it (Zetrach-Solution/power-grid-dt-history#970)."""
    # --stage: the rows go to the audit table (dt/ingest/flow_publish.py publishes them); a utility name other than TEPCO is refused
    args = _decl.parser("ingest_flow_measured_tepco", ("TEPCO",)).parse_args()
    FY, STAGE = args.fiscal_year, args.stage
    sys.stdout.reconfigure(encoding="utf-8")
    GIT = (
        subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True)
        .stdout.decode()
        .strip()
    )
    util = "TEPCO"
    ul = "tepco"
    sid = f"tso_flow_{ul}_fy{FY}"
    tag = "FY2024"
    if FY != _decl.LEGACY_YEAR:
        # TEPCO publishes only the current year, as three ZIPs that are unpacked into data/flow_fy2024/; another
        # year needs its declaration and an unpack step before this loader can read it, so it is refused here
        sys.exit(
            f"[TEPCO] FY{FY}: only FY{_decl.LEGACY_YEAR} can be loaded until TEPCO's ZIPs have a declaration and an unpack step"
        )
    from dt.db import lock as _dblock

    _dblock.acquire_for_process(
        "ingest_flow_measured_tepco"
    )  # a reload excludes the gate and other writers (IWA-150)
    files = sorted(
        glob.glob(f"{FLOW}/66kV/*.csv")
        + glob.glob(f"{FLOW}/154kV/*.csv")
        + glob.glob(f"{FLOW}/kikan/*.csv")
    )
    tot = sum(os.path.getsize(f) for f in files)
    # full sha256 from the bytes on disk, checked against data/MANIFEST.yaml; a file the manifest does not
    # vouch for stops the load before anything is written
    file_sha = {fp: _fsh.verified_sha256(fp, ROOT, _fsh.load_manifest(ROOT)) for fp in files}
    # the publisher's terms as declared (page, read time, sha256, clause), never a string of the loader's own
    lic = _decl.licence(_decl.load(), "TEPCO")
    psql(*source_catalog_statement(sid=sid, licence=lic, n_files=len(files), n_bytes=tot))
    spec = {
        "utility": util,
        "fiscal_year": FY,
        "n_files": len(files),
        "fidelity": "raw wide→long·no estimation",
        "identity": "scope_type#colidx",
        "note": "bank(NB)=transformer/line column=line",
    }
    bid = re.search(
        r"\d+",
        psql(*raw_ingestion_statement(sid=sid, spec=spec, git=GIT)),
    ).group()
    flow_reload.track_batch(
        psql, bid
    )  # a batch that does not finish is marked 'failed' on the way out

    rows_out = []
    for fp in files:
        fn = os.path.basename(fp)
        # the scope is the file, not the directory: by directory, equal column positions of 27 files would collide
        scope = f"{os.path.basename(os.path.dirname(fp))}/{os.path.splitext(fn)[0]}"
        with open(fp, encoding="cp932", errors="replace", newline="") as fh:
            rd = csv.reader(fh)
            hdr = next(rd)
            data = list(rd)
        for c, col in enumerate(hdr[1:], start=1):
            col = col.strip()
            m = re.match(r"^(.+?)\s*[-–]\s*(.+)$", col)
            if not m:
                continue
            nodepart, ch = m.group(1).strip(), m.group(2).strip()
            mk = re.match(r"^(.+?)\((変|局|開|発)\)$", nodepart)  # cjk-ok: data
            name = mk.group(1) if mk else nodepart
            etype = "transformer" if re.match(r"^[\d･・\s]+B$", ch) else "line"  # cjk-ok: data
            eid = f"{scope}_{etype}#{c}"
            for r in data:
                if not r:
                    continue
                t = ts_of(r[0])
                if t is None:
                    continue
                rows_out.append(
                    (
                        util,
                        fy_of(t),
                        etype,
                        eid,
                        t.strftime("%Y-%m-%d %H:%M:%S"),
                        "" if (c >= len(r) or val(r[c]) is None) else repr(val(r[c])),
                        ch,
                        name,
                        "",
                        "",
                        "",
                        scope,
                        fn,
                        tag,
                        file_sha[fp],
                        bid,
                    )
                )
    seen = set()
    ded = []
    nd = 0
    for r in rows_out:
        k = (r[3], r[4])
        if k in seen:
            nd += 1
            continue
        seen.add(k)
        ded.append(r)
    # one transaction; only the leaves these rows belong to are replaced (FY2023's rescued rows stay); the
    # is_lt_truth set is carried over and verified in both directions (dt/ingest/flow_reload.py); any difference rolls back
    years, n_flag = flow_reload.run_reload(
        _db,
        util,
        ded,
        FY,
        after_sql="" if STAGE else flow_reload.finish_sql(sid, bid, util),
        stage=STAGE,
    )
    flow_reload.batch_succeeded(bid)  # the reload committed the batch's success with the rows
    print(
        f"    reloaded FY{years}; {n_flag} flagged (fiscal_year, equipment_id) pairs carried and verified"
    )
    n = psql(N_ROWS_SQL, [util, FY])
    ne = psql(N_DEVICES_SQL, [util, FY])
    print(
        f"[TEPCO] batch#{bid} devices={ne} x rows={int(n):,} ({len(files)} files){f' duplicates removed: {nd}' if nd else ''}"
    )


if __name__ == "__main__":
    main()
