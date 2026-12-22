#!/usr/bin/env python3
"""The register's sources as one JSON file the API serves behind the token: dt/api/register_sources.json, from the product manager's copy file.

Reads docs/product/copy/register-sources.md with register_sources.load_sources (the one reader of that file: it stops on a missing row, a swapped row or a missing Japanese cell)
and the FIT data vintage with register_sources.fit_vintage (the one reader of that section). Nothing is typed, composed, translated or counted here; the rows are placed as given.
Nothing is read from dbt/catalogue_facts.yml, whose consent field must not reach any page, and no other file is read.

    python dt/publish/register_sources_json.py            # writes dt/api/register_sources.json
    python dt/publish/register_sources_json.py --check    # writes nothing; exit 1 if the committed file is not what the copy file gives

The file: {"source": <copy file path>, "sourceSha256": <of the copy file, line endings read as LF>, "rows": [28 rows in the copy file's order]}. A row is
    {"key", "group": "utility" | "other", "pageUrl", "termsUrl",
     "en": {"source", "links", "publisher", "provides", "terms", "dateRead"},  "ja": {the same},
     "vintage": {"en": {...}, "ja": {...}}}                       # only where the register has one: the two FIT rows
`source` is the text of the first link of the Source cell (the whole cell when it has no link); `links` is every link of the Source cell in order, [{"label", "url"}] (a row has
none, one, two, or three: Chubu also lists its grid map); `pageUrl` is the first link's address and `termsUrl` the last link's address when there are two or more, else null: the copy
file's rule is that the dataset or disclosure page comes first and the terms page last (a terms link is not always called "terms": MSM's is "database notice", Chubu lists its grid
map between the two), so the labels are carried in `links` and the page shows them as given.
`vintage` holds the FIT entries the copy file's data-vintage section writes, under its own keys (the per-facility row: fit_facility_saved, fit_facility_retrieved; the municipality
row: fit_city_month). The date read is the product manager's, as written.
"""

import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
from dt.publish import register_sources as rs  # noqa: E402

SOURCE_FILE = "docs/product/copy/register-sources.md"
OUT_FILE = "dt/api/register_sources.json"
ROWS_EXPECTED = 28  # 10 utilities and 18 other sources; the loader stops on a missing row, this stops a list that grew without the pins
VINTAGE_OF = {
    "FIT per facility": ("fit_facility_saved", "fit_facility_retrieved"),
    "FIT by municipality": ("fit_city_month",),
}


def _text(cell):
    return "".join(t for t, _ in cell).strip()


def _links(cell):
    return [{"label": t, "url": u} for t, u in cell if u]


def _lang(cells):
    links = _links(cells[0])
    return {
        "source": links[0]["label"] if links else _text(cells[0]),
        "links": links,
        "publisher": _text(cells[1]),
        "provides": _text(cells[2]),
        "terms": _text(cells[3]),
        "dateRead": _text(cells[4]),
    }


def build(text):
    """The file's content as a dict, from the copy file's text. Stops (SystemExit) on anything the two readers refuse, and on a row whose last link is not a terms link."""
    sources = rs.load_sources(text)
    keys = rs.UTILITY_KEYS + rs.OTHER_KEYS
    vintage = rs.fit_vintage(text)
    rows = []
    for key, row in zip(keys, sources, strict=False):
        for lang in ("en", "ja"):
            if any(u for c in row[lang][1:] for _, u in c):
                raise SystemExit(
                    f"stop: the sources row {key!r} has a link outside its Source cell ({lang}); the build reads links from the Source cell only"
                )
        en, ja = _lang(row["en"]), _lang(row["ja"])
        urls = [x["url"] for x in en["links"]]
        if [x["url"] for x in ja["links"]] != urls:
            raise SystemExit(
                f"stop: the sources row {key!r} has different link addresses in English and Japanese"
            )
        item = {
            "key": key,
            "group": "utility" if key in rs.UTILITY_KEYS else "other",
            "pageUrl": urls[0] if urls else None,
            "termsUrl": urls[-1] if len(urls) >= 2 else None,
            "en": en,
            "ja": ja,
        }
        if key in VINTAGE_OF:
            item["vintage"] = {
                lang: {k: vintage[lang][k] for k in VINTAGE_OF[key]} for lang in ("en", "ja")
            }
        rows.append(item)
    if len(rows) != len(keys) or len(rows) != ROWS_EXPECTED:
        raise SystemExit(f"stop: {len(rows)} rows built, {ROWS_EXPECTED} expected")
    return {
        "source": SOURCE_FILE,
        "sourceSha256": hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest(),
        "rows": rows,
    }


def render(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    check = "--check" in argv
    text = (ROOT / SOURCE_FILE).read_text(encoding="utf-8")
    want = render(build(text))
    out = ROOT / OUT_FILE
    have = out.read_bytes().decode("utf-8").replace("\r\n", "\n") if out.is_file() else None
    if check:
        if have != want:
            print(
                f"FAIL: {OUT_FILE} is {'missing' if have is None else 'not what ' + SOURCE_FILE + ' gives'}; run python dt/publish/register_sources_json.py"
            )
            return 1
        print(f"ok: {OUT_FILE} is the {ROWS_EXPECTED} rows of {SOURCE_FILE}")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(want.encode("utf-8"))
    print(f"wrote {OUT_FILE}: {ROWS_EXPECTED} rows from {SOURCE_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
