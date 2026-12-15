#!/usr/bin/env python3
"""Load the operating capacity of Chugoku Electric Power Transmission & Distribution from the matsuo_live KML
(source catalogue row M1; the Chugoku layout) into public_data.haihen_capacity.
The Chugoku layout differs from the other areas: "voltage: 22kV (one value, no secondary given) / circuits: N (not
the bank count) / equipment capacity: NN MW / operating capacity: NN MW".
  With no 6.6 kV secondary-voltage marker, voltage cannot tell a distribution substation, so a placemark is taken as
  a distribution substation only when its name matches exactly one existing master row (node_type='haihen'): the
  crosswalk defines the distribution substation. The circuit count is not a bank count, so n_banks=NULL.
Reconciliation rule: the name normalisation is build_capacity_crosswalk's own. An ambiguous match is not taken. The
denominator (placemarks) and the number taken are reported.
Usage: python ingest_chugoku_capacity.py"""

import collections
import pathlib
import re
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:  # at the filesystem root: fail, do not spin (IWA-66)
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt import db as _db
from dt.foundation.build_capacity_crosswalk import norm  # shares the master side's normalisation

KML = str(pathlib.Path(__file__).resolve().parents[2] / "data" / "matsuo_live" / "chugoku.kml")
CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
        ('ingest_chugoku_capacity.py','haihen_capacity(CHUGOKU)',%s,'Chugoku-layout KML reloaded (matched by name)')"""


# Chugoku KML names are heavily decorated: <volt>kV_Chugoku_<prefecture>_<core> substation_<code>
def core_chugoku(nm):
    s = re.sub(r"^[0-9.]+kV_", "", nm)  # 66kV_
    s = re.sub(r"^中国_", "", s)  # cjk-ok: data
    s = re.sub(r"^(鳥取|島根|岡山|広島|山口)_", "", s)  # cjk-ok: data; the prefecture
    s = re.sub(r"_[^_]*$", "", s)  # the trailing _<code>, such as a prefecture letter and S2-3
    return norm(s)  # norm strips the substation and distribution-tower suffixes


def num(s):
    return float(s.replace(",", "")) if s else None


def field_mw(cd, label):
    m = re.search(label + r"[^0-9<]{0,24}([0-9,]+(?:\.[0-9]+)?)\s*MW", cd)
    return num(m.group(1)) if m else None


def q(sql):
    return [
        l
        for l in _db.psql(["-tA", "-F", "|", "-c", sql], strict=True, capture_output=True)
        .stdout.decode("utf-8", "replace")
        .splitlines()
        if l
    ]


def main():
    # The KML is a third-party export with no redistribution right: Git does not track it, and it sits at this path in the private data root.
    if not pathlib.Path(KML).exists():
        sys.exit(
            f"[input] required input missing: {KML}\n  It is not in Git (no redistribution right): "
            "restore the private data root with python governance/data_manifest.py --restore-private"
        )
    # master (Chugoku) haihen: norm -> {station_id}
    m = collections.defaultdict(set)
    for l in q(
        "SELECT station_id,station_name FROM lab_data.substation_master "
        "WHERE utility='CHUGOKU' AND node_type='haihen' AND station_name IS NOT NULL"
    ):
        sid, nm = l.split("|", 1)
        k = norm(nm)
        if k:
            m[k].add(sid)
    kml = pathlib.Path(KML).read_text(encoding="utf-8", errors="replace")
    pms = re.findall(r"<Placemark>(.*?)</Placemark>", kml, re.S)
    rows = []
    matched = 0
    for b in pms:
        nmm = re.search(r"<name>(.*?)</name>", b, re.S)
        nm = re.sub(r"<[^>]+>", "", nmm.group(1)).strip() if nmm else ""
        cd = "".join(re.findall(r"<!\[CDATA\[(.*?)\]\]>", b, re.S))
        s = m.get(core_chugoku(nm))
        # only a placemark matching exactly one existing distribution substation
        if not (s and len(s) == 1):
            continue
        matched += 1
        no = re.search(r"変電所No[：:]\s*([^\s<　]+)", cd)  # cjk-ok: data
        volt = re.search(r"電圧[：:]\s*([0-9.]+)\s*kV", cd)  # cjk-ok: data
        rows.append(
            (
                "CHUGOKU",
                no.group(1) if no else "",
                nm,
                volt.group(1) if volt else None,
                None,  # n_banks=NULL (the circuit count is not the bank count)
                field_mw(cd, "設備容量"),  # cjk-ok: data
                field_mw(cd, "運用容量値"),  # cjk-ok: data
                # cjk-ok-begin: data; the source label stored in haihen_capacity.source
                "松尾KML_live(中国型:回線数)",
                # cjk-ok-end
                list(s)[0],
            )
        )

    def db(sql):
        return _db.psql(["-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)

    db("DELETE FROM public_data.haihen_capacity WHERE utility='CHUGOKU';")
    # strip the characters that would break the TSV
    cl = lambda x: re.sub(r"[\t\r\n]", "", str(x)) if x else x
    tsv = "\n".join(
        "\t".join(
            [
                u,
                cl(no) or r"\N",
                cl(nm),
                cl(v) or r"\N",
                r"\N",
                str(e) if e else r"\N",
                str(o) if o else r"\N",
                src,
                sid,
            ]
        )
        for u, no, nm, v, _, e, o, src, sid in rows
    )
    out = _db.psql(
        [
            "-c",
            "COPY public_data.haihen_capacity(utility,station_no,station_name,voltage_sec,n_banks,"
            "equip_cap_mw,op_cap_mw,source,station_id) FROM STDIN WITH (FORMAT text, NULL '\\N')",
        ],
        input=(tsv + "\n").encode("utf-8"),
        strict=True,
        capture_output=True,
    )
    nu = sum(1 for r in rows if r[6])
    db("""CREATE TABLE IF NOT EXISTS canonical.correction_log(
         id bigserial PRIMARY KEY, at timestamptz DEFAULT now(), actor text, target text, action text, reason text);""")
    db(_db.bind(CORRECTION_SQL, [f"reload {len(rows)} rows"]))
    print(
        f"CHUGOKU placemark denominator={len(pms)} matched to master={matched} loaded={len(rows)} with operating capacity={nu}  "
        f"{(out.stdout + out.stderr).decode('utf-8', 'replace').strip().splitlines()[-1]}"
    )


if __name__ == "__main__":
    main()
