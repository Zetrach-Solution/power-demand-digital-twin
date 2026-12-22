#!/usr/bin/env python3
"""grid-0.2.0, slice 3: the register page, one self-contained HTML file (internal preview, 8765 only).

    python dt/publish/register_page.py --tier-notes output/tier_notes.json --export <export folder> \
        --key-numbers docs/key_numbers.json --copy docs/product/copy/register.md --municipality output/register_municipality.json         --out output/register.html [--sources docs/product/copy/register-sources.md]

One row per register station with an estimate (the 5,968 basis), with its stable id (`<AREA>/<register station id>`), name, area and, from the
stored hourly estimate, its mean net flow and mean PV over FY2024 (preliminary calculations: the page says so). The series basis is held back,
except that a station served by a series it shares with other substations is marked "shared series" in words beside its name, with the value
unchanged. The page shows no total, so no series can be counted twice (a test enforces it). Area filter, name search,
sort by area, mean net flow, mean PV or name. The headline count and the consistency line come from key_numbers.json, never typed.

grid-0.3.0 slice B: a municipality column (the one municipality that overlaps the station's estimated service area the most, name only; a station
with no estimated service area shows the copy's reason in words; no share, no municipal total) read from the file `dt/publish/register_municipality.py`
writes in a read-only database step, so this build stays database-free; and a sources table read from the product manager's copy file (the build stops
on a missing row). No count of stations with or without a municipality is typed or computed here.

No per-station validation tier, collision flag or measured value is written (interim ruling D54; rule 1 of the grid-0.2.0 proposal). The page
has one hook for more columns: `extra` = {"columns": [{"key", "label": {"en", "ja"}}], "values": {"<AREA>/<id>": {key: {"en", "ja"} or text}}},
passed to build_html; a column appears only when its data is given, so a later column (such as the Validator's grade, Zetrach-Solution/power-grid-dt-history#296) can be added
without changing the page design. The hook does not switch the guard off: the served data is scanned for validation-tier words whether or not
extra is given, and an extra column whose key or label is tier-like is refused outright. Nothing a caller passes can lift that: allowing a tier
would be a reviewed change to this guard and its test.
The default build passes none.
"""

import argparse
import hashlib
import json
import pathlib
import re
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
from dt.publish import area_lines as al  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import product_text  # noqa: E402
from dt.publish import register_municipality as rm  # noqa: E402
from dt.publish import register_sources as rs  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402

HERE = pathlib.Path(__file__).parent
# cjk-ok-begin: ja-ui   (tier-like words of the Japanese copy, which the page must not show)
TIER_LIKE = re.compile(r"tier|collision|norm2|engine|answer|measured|calibrat|階層|測定", re.I)
# cjk-ok-end
BANNER = {
    "en": "Internal preview, not for publication: figures are build outputs, not published key numbers",
    "ja": "内部プレビュー(公表不可):数値は作成処理による計算値であり、公表値ではない",  # cjk-ok: ja-ui
}
AREA_NAMES = al.AREA_NAMES  # the ten areas' names live beside their order (dt/publish/area_lines.py), which pub.area's stage reads by path
ROW_LIMIT = 400
COPY_FILE = "docs/product/copy/register.md"
SOURCES_FILE = "docs/product/copy/register-sources.md"

# The product manager's page text (docs/product/copy/register.md): an English table and a Japanese text block. The page places it as given.
EN_AREA_KEYS = {a: f"{n[0]}" for a, n in AREA_NAMES.items()}
EN_NEEDED = (
    "Tab title",
    "Title",
    "Coverage line",
    "Consistency, heading",
    "Consistency, explanation",
    "Consistency, closing line",
    "Search, placeholder",
    "Sort, heading",
    "Column: substation",
    "Column: area",
    "Column: mean net flow",
    "Column: mean PV",
    "Column: series",
    "Series values",
    "Column: code",
    "Empty result",
    "Values notice",
    "Values notice, display rounding",
    "Sort, options",
    "Negative-demand note",
    "Validation line",
    "Source line",
    "Levels note",
    "Filter, area",
    "Count line",
    "Narrow line",
    "Negative-demand note, tail",
    "Column: municipality",
    "Column: municipality, short",
    "Column: mean net flow, short",
    "Column: mean PV, short",
    "Municipality, empty cell",
    "Municipality, rule",
    "Sources, heading",
    "Sources, columns",
    "Sources, terms note",
)
JA_NEEDED = EN_NEEDED


def load_copy(text):
    """{"en": {where: text}, "ja": {where: text}} from the copy file, read by dt/publish/product_text.py. Stops if a needed item is missing, in either language."""
    c = product_text.parse(text, "register.md")
    missing = []
    for lang in ("en", "ja"):
        d = c.get(lang)
        missing += [f"{k} ({lang})" for k in EN_NEEDED + tuple(EN_AREA_KEYS.values()) if k not in d]
    if missing:
        raise SystemExit(f"stop: the copy file lacks {missing}")
    return {"en": dict(c.en), "ja": dict(c.ja)}


def apply_copy(copy, kn):
    """The page's I18N and the consistency lines, from the copy file with every {kn:} filled from key_numbers (a missing key or a zero stops)."""
    i18n = {"en": {}, "ja": {}}
    keys = {
        "title": "Title",
        "tab": "Tab title",
        "coverage": "Coverage line",
        "ch": "Consistency, heading",
        "cx": "Consistency, explanation",
        "cc": "Consistency, closing line",
        "search": "Search, placeholder",
        "name": "Column: substation",
        "area": "Column: area",
        "net": "Column: mean net flow",
        "pv": "Column: mean PV",
        "basis": "Column: series",
        "sort": "Sort, heading",
        "negnote": "Negative-demand note",
        "vline": "Validation line",
        "sline": "Source line",
        "lvlnote": "Levels note",
        "id": "Column: code",
        "none": "Empty result",
        "prelim": "Values notice",
        "prelimRound": "Values notice, display rounding",
        "count": "Count line",
        "narrow": "Narrow line",
        "muni": "Column: municipality",
        "muniShort": "Column: municipality, short",
        "netShort": "Column: mean net flow, short",
        "pvShort": "Column: mean PV, short",
        "munimpty": "Municipality, empty cell",
        "munirule": "Municipality, rule",
        "srch": "Sources, heading",
        "srcnote": "Sources, terms note",
    }
    lines = {a: {} for a in AREA_NAMES}
    for lang, sep in (("en", " · "), ("ja", "・")):  # cjk-ok: ja-ui
        opts = [o.strip() for o in copy[lang]["Sort, options"].split(sep)]
        if len(opts) != 4:
            raise SystemExit(
                f"stop: {lang} Sort, options must hold four options, found {len(opts)}"
            )
        i18n[lang]["sortopts"] = opts
        vals = [o.strip() for o in copy[lang]["Series values"].split(sep)]
        if len(vals) != 3:
            raise SystemExit(
                f"stop: {lang} Series values must hold three values, found {len(vals)}"
            )
        i18n[lang]["basisvals"] = vals  # own, shared, not available, in the copy file's order
        cols = [o.strip() for o in copy[lang]["Sources, columns"].split(sep)]
        if len(cols) != 5:
            raise SystemExit(
                f"stop: {lang} Sources, columns must hold five headings, found {len(cols)}"
            )
        i18n[lang]["srccols"] = cols
        i18n[lang]["all"] = (
            copy[lang]["Filter, area"].split(sep)[0].strip()
        )  # "Area: all" (the first of the filter's two forms)
    for lang in ("en", "ja"):
        for k, where in keys.items():
            text = (
                copy[lang][where]
                .replace("{shown}", "@@SHOWN@@")
                .replace("{matching}", "@@MATCHING@@")
            )  # filled in the browser, not from key_numbers
            i18n[lang][k] = (
                al.fill(text, kn, f"{lang} {where}")
                .replace("@@SHOWN@@", "{shown}")
                .replace("@@MATCHING@@", "{matching}")
            )
        # the register's note is the shared base note plus this page's own sentence (the card shows the base alone)
        i18n[lang]["negnote"] = (
            i18n[lang]["negnote"]
            + (" " if lang == "en" else "")
            + al.fill(
                copy[lang]["Negative-demand note, tail"], kn, f"{lang} Negative-demand note, tail"
            )
        )
        raw_lines = {}
        for a in AREA_NAMES:
            where = EN_AREA_KEYS[a]  # the same row name in both languages
            raw_lines[a] = copy[lang][where]
            line = al.fill(copy[lang][where], kn, f"{lang} {where}")
            lines[a][lang] = (
                f"{AREA_NAMES[a][0]}: {line}" if lang == "en" else line
            )  # the Japanese lines already begin with the area's name
        al.check_tolerance(raw_lines, kn, f"{lang} consistency lines")
    return i18n, lines


def station_stats(export_dir, path):
    """(mean net MW, mean PV MW) over the 8,760 hours of one station file."""
    a = he.decode_block((pathlib.Path(export_dir) / path).read_bytes())  # (3, HOURS) net, gross, pv
    net, pv = a[0].astype(np.float64), a[2].astype(np.float64)
    return round(float(net.mean()), 3), round(float(pv.mean()), 3)


def rows(notes, export_dir, manifest_files, municipality=None):
    """[id, area, name, basis, mean net, mean pv, municipality or None] sorted by id; `municipality` is {id: name} (register_municipality.load). A file the manifest does not list stops. A station whose series is shared
    with another substation keeps the series' value unchanged (nothing is split or allocated); the page marks the row in words."""
    out = []
    for key, s in sorted(notes["stations"].items()):
        area, sid = key.split("/", 1)
        c = sc.card(notes, area, sid, "en")
        net = pv = None
        if sc.draws_series(c) and c["engine_ids"]:
            path = he.station_path(area, c["engine_ids"][0])
            if path not in manifest_files:
                raise SystemExit(f"stop: {key} reads {path}, which is not in the export's manifest")
            net, pv = station_stats(export_dir, path)
        out.append(
            [
                key,
                area,
                s.get("station_name") or sid,
                s["series"],
                net,
                pv,
                (municipality or {}).get(key),
            ]
        )
    return out


def check_extra(extra, row_ids):
    """The optional hook. Every column has key and an en/ja label; every value belongs to a row of the register."""
    if not extra:
        return None
    cols = extra.get("columns")
    if not isinstance(cols, list) or not cols:
        raise SystemExit("stop: extra columns need a non-empty list")
    for c in cols:
        if not (
            isinstance(c, dict)
            and isinstance(c.get("key"), str)
            and set(c.get("label", {})) == {"en", "ja"}
        ):
            raise SystemExit(f"stop: extra column {c!r} needs a key and an en/ja label")
        words = " ".join([c["key"]] + [str(v) for v in c["label"].values()])
        if TIER_LIKE.search(words):
            raise SystemExit(
                f"stop: extra column {c['key']!r} looks like a validation tier or flag; the register page does not serve those (D54)"
            )
    unknown = sorted(set(extra.get("values", {})) - set(row_ids))
    if unknown:
        raise SystemExit(
            f"stop: extra values for {len(unknown)} ids that are not in the register, first {unknown[:3]}"
        )
    return {"columns": cols, "values": extra["values"]}


def build_html(table, headline, lines=None, extra=None, i18n=None, sources=None):
    """table: rows(...); headline: the register count from key_numbers, which must equal the rows; lines: {AREA: {en, ja}} consistency lines."""
    if len(table) != headline:
        raise SystemExit(
            f"stop: the register has {len(table)} rows but key_numbers says {headline}"
        )
    if not i18n or any("basisvals" not in i18n.get(lang, {}) for lang in ("en", "ja")):
        raise SystemExit(
            f"stop: the register page has no wording of its own; pass the product manager's copy file ({COPY_FILE}, #298)"
        )
    # The series basis is held back (Lead, 2026-10-16) except the one mark that stops a shared series reading as the station's own: the slot is
    # "shared" for those rows and empty for the rest; "own" is never served. A row with no mean values says "Series not available" in the cell (grid-0.2.1, S4).
    served = [
        [
            r[0],
            r[1],
            r[2],
            "shared" if r[3] == "shared" else "",
            r[4],
            r[5],
            r[6] if len(r) > 6 else None,
        ]
        for r in table
    ]
    shared = {
        lang: i18n[lang]["basisvals"][1] for lang in ("en", "ja")
    }  # the copy file's term for "shared"
    absent = {
        lang: i18n[lang]["basisvals"][2] for lang in ("en", "ja")
    }  # and for "not available": it fills a cell that has no value, so a row with no series says so
    basis = {"": {"en": "", "ja": ""}, "shared": shared, "not_available": absent}
    data = {
        "rows": served,
        "areas": {a: {"en": n[0], "ja": n[1]} for a, n in AREA_NAMES.items()},
        "basis": basis,
        "lines": lines or {},
        "extra": check_extra(extra, [r[0] for r in table]),
        "headline": headline,
        "limit": ROW_LIMIT,
        "sources": sources or [],
    }
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for bad in ("tier_code", "T1_measured", "tier_notes", '"tier"', '"flag"', "engine_id"):
        if bad in blob:
            raise SystemExit(f"stop: the page data contains {bad!r}, which must never be served")
    template = (HERE / "register_page.template.html").read_text(encoding="utf-8")
    for token in (
        "__DATA_JSON__",
        "__I18N_JSON__",
        "__BANNER_JSON__",
        "__SEARCH_MATCH_JS__",
        "__SIG_JS__",
        "__LANG_JS__",
    ):
        if template.count(token) != 1:
            raise SystemExit(f"stop: the template must hold {token} exactly once")
    shown_i18n = {
        lang: {k: v for k, v in d.items() if k not in ("basis", "basisvals")}
        for lang, d in i18n.items()
    }
    return (
        template.replace("__SIG_JS__", sig_js())
        .replace("__LANG_JS__", lang_js())
        .replace("__SEARCH_MATCH_JS__", search_match_js())
        .replace("__I18N_JSON__", json.dumps(shown_i18n, ensure_ascii=False))
        .replace("__BANNER_JSON__", json.dumps(BANNER, ensure_ascii=False))
        .replace("__DATA_JSON__", blob.replace("</", "<\\/"))
    )


def lang_js():
    """The one rule for a page's first language (dt/publish/lang_choice.js), shared by the shell, the register, the lead view, the card and the grid page."""
    return (HERE / "lang_choice.js").read_text(encoding="utf-8").rstrip("\n")


def sig_js():
    """The one definition of three-significant-figure display (dt/publish/sig_format.js), shared by the register, the lead view and the card."""
    return (HERE / "sig_format.js").read_text(encoding="utf-8").rstrip("\n")


def search_match_js():
    """The one definition of what a search query matches (dt/publish/search_match.js), shared by the register and the lead view."""
    return (HERE / "search_match.js").read_text(encoding="utf-8").rstrip("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tier-notes", required=True)
    ap.add_argument("--export", required=True)
    ap.add_argument("--key-numbers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--copy",
        required=True,
        help="the product manager's page text, docs/product/copy/register.md",
    )
    ap.add_argument(
        "--municipality",
        required=True,
        help="the municipality file, from dt/publish/register_municipality.py",
    )
    ap.add_argument(
        "--sources",
        default=str(ROOT / SOURCES_FILE),
        help="the product manager's sources table, " + SOURCES_FILE,
    )
    a = ap.parse_args(argv)
    if not pathlib.Path(a.copy).is_file():
        raise SystemExit(
            f"stop: the copy file {a.copy} is missing; the register page has no wording of its own ({COPY_FILE}, #298)"
        )
    export = pathlib.Path(a.export)
    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    notes_path = pathlib.Path(a.tier_notes)
    if hashlib.sha256(notes_path.read_bytes()).hexdigest() != manifest.get("tier_notes_sha256"):
        raise SystemExit(
            "stop: these tier notes are not the ones the export was built with (sha256 differs)"
        )
    kn = json.loads(pathlib.Path(a.key_numbers).read_text(encoding="utf-8"))
    headline = al._resolve(kn, "stations.headline")
    i18n, lines = apply_copy(load_copy(pathlib.Path(a.copy).read_text(encoding="utf-8")), kn)
    notes = sc.load_notes(notes_path)
    if not pathlib.Path(a.sources).is_file():
        raise SystemExit(f"stop: the sources copy file {a.sources} is missing ({SOURCES_FILE})")
    sources = rs.load_sources(pathlib.Path(a.sources).read_text(encoding="utf-8"))
    table = rows(notes, export, manifest["files"], rm.load(a.municipality, set(notes["stations"])))
    html = build_html(table, headline, lines, i18n=i18n, sources=sources)
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out} ({len(html) / 1e6:.2f} MB, {len(table)} register stations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
