#!/usr/bin/env python3
"""Extract the units (bank count), equipment capacity, operating capacity and secondary voltage of each distribution
substation from the description CDATA of the placemarks of the matsuo_live KML (a live Google My Maps export, source
catalogue row M1), and load them into public_data.haihen_capacity.

Reconciliation rule: always report the denominator (all placemarks) and the share extracted. The layout differs by area:
  Chubu: "voltage: 66kV/6.6kV / units: N / equipment capacity: NN MW"
  Shikoku: "voltage (secondary) (kV): 6kV / units: N / equipment capacity (100% x units) (MW): NN MW /
            operating capacity (MW): NN MW"
  (the labels are Japanese in the KML and are matched in Japanese below)
Live KML: https://www.google.com/maps/d/kml?mid=<MID>&forcekml=1  (the URLs are in reference-matsuo-kml-urls)
Usage: python ingest_matsuo_capacity.py <utility> <live.kml>"""

import pathlib
import re
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:  # at the filesystem root: fail, do not spin (IWA-66)
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt import db as _db

DELETE_UTILITY_SQL = "DELETE FROM public_data.haihen_capacity WHERE utility=%s;"


def num(s):
    return float(s.replace(",", "")) if s else None


# the first "<label> ... <number> MW"; a non-numeric constraint row is skipped by itself
def field_mw(cd, label):
    m = re.search(label + r"[^0-9<]{0,24}([0-9,]+(?:\.[0-9]+)?)\s*MW", cd)
    return num(m.group(1)) if m else None


def sec_volt(nm, cd):  # the secondary voltage (6 or 6.6 kV: a true distribution substation)
    m = re.search(r"電圧\s*[\(（]\s*二次\s*[\)）][^0-9]*?([0-9.]+)\s*kV", cd)  # cjk-ok: data
    if m:
        return m.group(1)
    # Chubu's 66kV/6.6kV
    m = re.search(r"電圧[：:]\s*[0-9.]+kV\s*/\s*([0-9.]+)\s*kV", cd)  # cjk-ok: data
    if m:
        return m.group(1)
    m = re.search(r"/\s*([0-9.]+)kV_", nm)  # a name prefix such as 66kV/6kV_
    return m.group(1) if m else None


def main():
    util = sys.argv[1].upper()
    kml = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
    pms = re.findall(r"<Placemark>(.*?)</Placemark>", kml, re.S)
    rows = []
    n_haihen = 0
    for b in pms:
        nm = re.search(r"<name>(.*?)</name>", b, re.S)
        nm = re.sub(r"<[^>]+>", "", nm.group(1)).strip() if nm else ""
        cd = "".join(re.findall(r"<!\[CDATA\[(.*?)\]\]>", b, re.S)) or nm
        v2 = sec_volt(nm, cd)
        if v2 not in ("6", "6.6"):
            continue  # true distribution substations only (secondary 6 or 6.6 kV)
        n_haihen += 1
        no = re.search(r"変電所No[：:]\s*([0-9]+)", cd)  # cjk-ok: data
        d = re.search(r"台数[：:]\s*([0-9]+)", cd)  # cjk-ok: data
        setsubi = field_mw(cd, "設備容量")  # cjk-ok: data
        unyou = field_mw(cd, "運用容量")  # cjk-ok: data
        core = re.sub(r"^[0-9./kVA]+_[^_]+_", "", nm)
        core = re.sub(r"_[0-9]+$", "", core)
        rows.append(
            (
                util,
                no.group(1) if no else "",
                core,
                v2,
                int(d.group(1)) if d else None,
                setsubi,
                unyou,
            )
        )

    def db(sql):
        return _db.psql(["-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)

    db("""CREATE TABLE IF NOT EXISTS public_data.haihen_capacity(
      id bigserial PRIMARY KEY, utility text, station_no text, station_name text, voltage_sec text,
      n_banks int, equip_cap_mw numeric, op_cap_mw numeric, source text);""")
    db(_db.bind(DELETE_UTILITY_SQL, [util]))
    tsv = "\n".join(
        "\t".join(
            [
                u,
                no or r"\N",
                nm,
                v,
                str(d) if d else r"\N",
                str(s) if s else r"\N",
                str(o) if o else r"\N",
                "松尾KML_live",  # cjk-ok: data
            ]
        )
        for u, no, nm, v, d, s, o in rows
    )
    out = _db.psql(
        [
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "COPY public_data.haihen_capacity(utility,station_no,station_name,voltage_sec,n_banks,equip_cap_mw,op_cap_mw,source) FROM STDIN WITH (FORMAT text, NULL '\\N')",
        ],
        input=(tsv + "\n").encode("utf-8"),
        strict=True,
        capture_output=True,
    )
    nb = sum(1 for r in rows if r[4])
    nu = sum(1 for r in rows if r[6])
    print(
        f"{util:9} placemarks={len(pms):5} distribution (secondary 6/6.6 kV)={n_haihen:5} loaded={len(rows):5} with units={nb:5} with operating capacity={nu:5}  {(out.stdout + out.stderr).decode('utf-8', 'replace').strip().splitlines()[-1]}"
    )


if __name__ == "__main__":
    main()
