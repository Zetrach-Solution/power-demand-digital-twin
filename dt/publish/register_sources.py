"""The register page's sources table, read from the product manager's copy file (docs/product/copy/register-sources.md).

Two Markdown tables of five cells (Source, Publisher, What it provides, Terms of use, Date read), then a Japanese text block keyed
"<Name>, <cell>". Rows are placed as given: nothing is composed, translated or counted here. The build stops on a missing row or a missing
Japanese cell, so a table that lost a row cannot be served as if it were whole (a checker that shrinks is worse than one that fails).

A cell is a list of [text, url or None] segments, so the page renders links without ever treating copy text as HTML. In the English cell a link
is Markdown `[text](url)`; in the Japanese Source cell the link texts are bracketed `[text]`, in the same order as the English links.
"""

import re

UTILITY_KEYS = (
    "Hokkaido",
    "Tohoku",
    "TEPCO",
    "Chubu",
    "Hokuriku",
    "Kansai",
    "Chugoku",
    "Shikoku",
    "Kyushu",
    "Okinawa",
)
OTHER_KEYS = (
    "Census",
    "Economic census",
    "FIT per facility",
    "FIT by municipality",
    "MSM",
    "N03",
    "L03-b",
    "Future population",
    "ISJ",
    "Curtailment",
    "EGC",
    "OSM",
    "Protomaps",
    "GSI pale map tiles",
    "GSI vector tiles",
    "Noto Sans JP glyphs",
    "Lab list",
    "Third-party map",
)
# Each key is pinned to a marker in its own English row, so a swapped or reordered row stops the build instead of putting one publisher's terms against
# another's name in the Japanese cells. (cell index, lower-case text that the English cell must hold)
MARKERS = {
    "Hokkaido": (1, "hokkaido"),
    "Tohoku": (1, "tohoku"),
    "TEPCO": (1, "tepco"),
    "Chubu": (1, "chubu"),
    "Hokuriku": (1, "hokuriku"),
    "Kansai": (1, "kansai"),
    "Chugoku": (1, "chugoku"),
    "Shikoku": (1, "shikoku"),
    "Kyushu": (1, "kyushu"),
    "Okinawa": (1, "okinawa"),
    "Census": (0, "population census"),
    "Economic census": (0, "economic census"),
    "FIT per facility": (0, "per-facility"),
    "FIT by municipality": (0, "by municipality"),
    "MSM": (0, "msm"),
    "N03": (0, "n03"),
    "L03-b": (0, "l03-b"),
    "Future population": (0, "future population"),
    "ISJ": (0, "location reference"),
    "Curtailment": (0, "supply-and-demand"),
    "EGC": (0, "electricity trading"),
    "OSM": (0, "openstreetmap"),
    "Protomaps": (0, "protomaps"),
    "GSI pale map tiles": (0, "pale map"),
    "GSI vector tiles": (0, "optimal vector tiles"),
    "Noto Sans JP glyphs": (0, "noto sans jp"),
    "Lab list": (0, "internal substation list"),
    "Third-party map": (0, "third party"),
}
CELLS = ("Source", "Publisher", "What it provides", "Terms", "Date read")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
JA_LINK = re.compile(r"\[([^\]]+)\]")


def en_cell(text):
    """[[text, url|None], ...] from one Markdown cell: links become segments, the rest stays text."""
    out, pos = [], 0
    for m in LINK.finditer(text):
        if m.start() > pos:
            out.append([text[pos : m.start()], None])
        out.append([m.group(1), m.group(2)])
        pos = m.end()
    if pos < len(text):
        out.append([text[pos:], None])
    return out


def ja_source_cell(text, urls, where):
    """The Japanese Source cell: each bracketed text takes the next English link's address; the counts must agree."""
    marks = list(JA_LINK.finditer(text))
    if len(marks) != len(urls):
        raise SystemExit(
            f"stop: {where}: the Japanese Source cell has {len(marks)} bracketed link text(s) but the English cell has {len(urls)} link(s)"
        )
    out, pos = [], 0
    for m, url in zip(marks, urls, strict=False):
        if m.start() > pos:
            out.append([text[pos : m.start()], None])
        out.append([m.group(1), url])
        pos = m.end()
    if pos < len(text):
        out.append([text[pos:], None])
    return out


def _tables(text):
    """The rows of each pipe table, in file order, as lists of five cell texts (header and rule rows dropped)."""
    tables, cur = [], None
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            cur = None
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if cur is None:
            cur = []
            tables.append(cur)
        if cells and set("".join(cells)) <= set("-: "):
            continue
        if cells[0] == "Source":
            continue
        cur.append(cells)
    return [t for t in tables if t]


def _ja_block(text):
    m = re.search(r"```text\n(.*?)```", text, re.S)
    if not m:
        raise SystemExit("stop: the sources copy file has no Japanese text block")
    ja = {}
    for line in m.group(1).splitlines():
        if ": " in line:
            k, v = line.split(": ", 1)
            ja[k.strip()] = v.strip()
    return ja


def load_sources(text):
    """[{"en": [cell x5], "ja": [cell x5]}] in the file's order. Stops on a missing row, a wrong cell count or a missing Japanese cell."""
    tables = _tables(text)
    if len(tables) != 2:
        raise SystemExit(
            f"stop: the sources copy file should hold two tables (utilities; government and other), found {len(tables)}"
        )
    ja = _ja_block(text)
    out = []
    for keys, rows in ((UTILITY_KEYS, tables[0]), (OTHER_KEYS, tables[1])):
        if len(rows) != len(keys):
            raise SystemExit(
                f"stop: the sources copy file lists {len(rows)} rows where {len(keys)} are expected ({keys[0]} to {keys[-1]})"
            )
        for key, cells in zip(keys, rows, strict=False):
            if len(cells) != 5:
                raise SystemExit(f"stop: the sources row {key!r} has {len(cells)} cells, not five")
            col, marker = MARKERS[key]
            if marker not in cells[col].lower():
                raise SystemExit(
                    f"stop: the sources row for {key!r} should hold {marker!r} in its English {CELLS[col]} cell, but it reads {cells[col][:60]!r}: "
                    "rows were reordered or swapped, and the Japanese cells would sit against the wrong source"
                )
            urls = [m.group(2) for m in LINK.finditer(cells[0])]
            en = [en_cell(c) for c in cells]
            jp = []
            for i, cell in enumerate(CELLS):
                k = f"{key}, {cell}"
                if i == 4:  # the date is the same in both languages
                    jp.append(en[4])
                    continue
                if k not in ja and cell == "What it provides" and key in UTILITY_KEYS:
                    k = "Utilities, What it provides"  # one shared line for the utilities that have no line of their own
                if k not in ja:
                    raise SystemExit(f"stop: the sources copy file has no Japanese cell {k!r}")
                jp.append(ja_source_cell(ja[k], urls, k) if i == 0 else [[ja[k], None]])
            out.append({"en": en, "ja": jp})
    return out


SOURCES_FILE = "docs/product/copy/register-sources.md"
VINTAGE_HEADING = "## Data vintage of the FIT sources"
VINTAGE_KEYS = ("fit_city_month", "fit_facility_saved", "fit_facility_retrieved")


def fit_vintage(sources_text):
    """{"en": {key: value}, "ja": {key: value}} from the sources file's "Data vintage of the FIT sources" section: the English list items (`- `key`: value. ...`, the value is the
    text up to the first ". ") and the first text fence's "key: value" lines. Each of the three keys must occur exactly once in each language: the dates are written in one place only."""
    i = sources_text.find(VINTAGE_HEADING)
    if i < 0:
        raise SystemExit(
            f"stop: {SOURCES_FILE} has no section {VINTAGE_HEADING!r}; the source line's FIT dates come only from there"
        )
    sec = sources_text[i + len(VINTAGE_HEADING) :]
    nxt = re.search(r"^## ", sec, re.M)
    sec = sec[: nxt.start()] if nxt else sec
    en = {}
    for m in re.finditer(r"^- `([a-z_]+)`: (.+?)(?:\. |\.$|$)", sec, re.M):
        en.setdefault(m.group(1), []).append(m.group(2).strip())
    fence = re.search(r"^```text\s*$(.*?)^```\s*$", sec, re.M | re.S)
    ja = {}
    for line in fence.group(1).splitlines() if fence else []:
        if ": " in line:
            k, v = line.split(": ", 1)
            ja.setdefault(k.strip(), []).append(v.strip())
    out = {}
    for lang, found in (("en", en), ("ja", ja)):
        bad = [k for k in VINTAGE_KEYS if len(found.get(k, [])) != 1]
        if bad:
            raise SystemExit(
                f"stop: {SOURCES_FILE}: the FIT vintage entries {bad} must each occur exactly once ({lang})"
            )
        out[lang] = {k: found[k][0] for k in VINTAGE_KEYS}
    return out
