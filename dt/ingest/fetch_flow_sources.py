#!/usr/bin/env python3
"""Fetch the raw measured-flow files a utility declares in data/flow_sources.yaml, verbatim.

Each file is saved under the publisher's own filename into the declared fetch_dir, and every
retrieval is appended to data/flow_retrievals.csv (filename, url, sha256, size, retrieved_at,
Last-Modified, ETag). Nothing is renamed, decoded or edited, and nothing here touches a
database. A publisher may revise a file under an unchanged name; that shows up as the same
filename retrieved twice with different hashes, which `governance/check_flow_sources.py` reports.

  python dt/ingest/fetch_flow_sources.py HOKURIKU 2024 [--out DIR] [--no-record]
  python -m dt.ingest.fetch_flow_sources --land

`--land` is the landing task flow_land of pgdt_load_flow (orchestration/pgdt_loaders.py): every declared file the data
root does not hold is fetched once and written once under data/<fetch_dir>/, its retrieval record beside it as
<filename>.json (method `fetch_flow_sources --land`). It writes no tracked file: data/flow_retrievals.csv is left alone.
A file is held when data/<fetch_dir>/<filename>, its `held_as` or its `same_bytes_as` exists, so a second run makes no
request. A file that fails is refused by name, the others go on, and the exit code is 1.

Afterwards run `python governance/data_manifest.py --write` so the disk manifest sees the new
files. Which copy a loader reads is a separate decision; fetching changes no loaded data.
Every network call has a timeout, and a non-200 reply, an empty body or an HTML page where a
CSV was expected is a failure, not a file.

Terms before download (data-engineer charter section 3). The utility's `collection` entry in
data/flow_sources.yaml must say `allowed`, or nothing is requested at all. Requests go through dt/ingest/polite_http.py: a user agent naming the project,
robots.txt obeyed, one request at a time with a gap between requests to the same site.
"""

import argparse
import csv
import datetime
import hashlib
import json
import pathlib
import sys
import urllib.request  # noqa: F401  (tests patch urllib.request.urlopen through this module)

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import check_flow_sources as cfs  # noqa: E402

from dt.ingest import (
    flow_declaration,  # noqa: E402
    polite_http,  # noqa: E402
)

CLIENT = polite_http.PoliteClient()


def http_get(url):
    """(body, headers) or raises, through the polite client: robots.txt, the project's user agent, the
    per-site gap. A body that is empty or looks like an HTML page is refused."""
    return CLIENT.get(url)


def retrieve(source, entry, out_dir, get=http_get, now=None, once=False):
    """Fetch one declared file verbatim. Returns the retrieval record (a dict of LEDGER_COLUMNS). `once` (--land):
    the file is written with open mode "xb", so a held file is never overwritten."""
    # a publisher may serve one year's files from more than one directory; the entry's own base then wins
    url = entry.get("download_base", source["download_base"]).rstrip("/") + "/" + entry["filename"]
    body, headers = get(url)
    dest = pathlib.Path(out_dir) / entry["filename"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(body).hexdigest()
    if not once and dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() != sha:
        # a revision under an unchanged name: the held copy may be what the database was loaded from, so it
        # is never overwritten; the new bytes go beside it and the retrieval log shows the second hash
        dest = dest.parent / "revised" / f"{entry['filename']}.{sha[:8]}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(
            f"  REVISED: {entry['filename']} differs from the held copy; saved as {dest.relative_to(pathlib.Path(out_dir))}"
        )
    with open(dest, "xb" if once else "wb") as fh:
        fh.write(body)
    stamp = (now or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")
    return {
        "utility": source["utility"],
        "fiscal_year": source["fiscal_year"],
        "filename": entry["filename"],
        "url": url,
        "sha256": sha,
        "size_bytes": len(body),
        "retrieved_at": stamp,
        "last_modified": headers.get("last-modified", ""),
        "etag": headers.get("etag", ""),
        "method": "fetch_flow_sources --land" if once else "fetch_flow_sources",
    }


def held(data, source, entry):
    """Whether the data root holds the declared file: its verbatim copy, its `held_as` or its `same_bytes_as`."""
    names = (
        f"{source['fetch_dir']}/{entry['filename']}",
        entry.get("held_as"),
        entry.get("same_bytes_as"),
    )
    return any(n and (data / n).exists() for n in names)


def land(declared, root=ROOT, get=http_get, now=None):
    """Fetch every declared file the data root lacks, once per (fetch_dir, filename); each with its record beside it,
    <filename>.json. Every block's collection must be allowed before any request. Returns (landed paths, refused lines)."""
    for s in declared["sources"]:
        flow_declaration.require_collection_allowed(declared, s["utility"])
    data = pathlib.Path(root) / "data"
    seen, landed, refused = set(), [], []
    for s in declared["sources"]:
        out_dir = data / s["fetch_dir"]
        for f in s.get("files") or []:
            key = (s["fetch_dir"], f["filename"])
            if key in seen or held(data, s, f):
                seen.add(key)
                continue
            seen.add(key)
            record = out_dir / f"{f['filename']}.json"
            try:
                if record.exists():
                    raise FileExistsError(f"{record.name} exists with no file; nothing overwritten")
                r = retrieve(s, f, out_dir, get=get, now=now, once=True)
                with open(record, "x", encoding="utf-8") as fh:
                    json.dump(r, fh, ensure_ascii=False, indent=2)
            except (RuntimeError, OSError) as e:
                refused.append(f"{s['utility']} FY{s['fiscal_year']} {f['filename']}: {e}")
                continue
            landed.append(out_dir / f["filename"])
            print(f"  landed {key[0]}/{key[1]}  {r['size_bytes']:>9,} B  {r['sha256'][:12]}...")
    return landed, refused


def append_ledger(rows, path=cfs.LEDGER):
    path = pathlib.Path(path)
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cfs.LEDGER_COLUMNS)
        if new:
            w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("utility", nargs="?")
    ap.add_argument("fiscal_year", type=int, nargs="?")
    ap.add_argument(
        "--land", action="store_true", help="fetch every declared file the data root lacks"
    )
    ap.add_argument(
        "--out", help="directory to save into (default: the declared fetch_dir under data/)"
    )
    ap.add_argument(
        "--no-record", action="store_true", help="do not append to data/flow_retrievals.csv"
    )
    a = ap.parse_args(argv)
    declared = cfs.load_declared()
    if a.land:
        if a.utility or a.fiscal_year or a.out or a.no_record:
            ap.error("--land takes no other argument")
        landed, refused = land(declared)
        for line in refused:
            print(f"  REFUSED: {line}")
        print(f"{len(landed)} files landed, {len(refused)} refused")
        return 1 if refused else 0
    if a.utility is None or a.fiscal_year is None:
        ap.error("UTILITY and FISCAL_YEAR are required without --land")
    src = [
        s
        for s in declared["sources"]
        if s["utility"] == a.utility.upper() and s["fiscal_year"] == a.fiscal_year
    ]
    if len(src) != 1:
        sys.exit(
            f"[fetch] {a.utility} FY{a.fiscal_year} is not declared exactly once in data/flow_sources.yaml"
        )
    s = src[0]
    flow_declaration.require_collection_allowed(declared, s["utility"])  # before any request
    out_dir = pathlib.Path(a.out) if a.out else ROOT / "data" / s["fetch_dir"]
    rows = []
    for f in s["files"]:
        r = retrieve(s, f, out_dir)
        rows.append(r)
        print(f"  {r['filename']}  {r['size_bytes']:>9,} B  {r['sha256'][:12]}...")
    prior = {(x["filename"]): x["sha256"] for x in cfs.load_ledger()}
    for r in rows:
        if r["filename"] in prior and prior[r["filename"]] != r["sha256"]:
            print(
                f"  REVISED: {r['filename']} differs from its previous retrieval ({prior[r['filename']][:12]}...)"
            )
    if not a.no_record:
        append_ledger(rows)
    print(
        f"{len(rows)} files saved to {out_dir}"
        + ("" if a.no_record else "; retrievals appended to data/flow_retrievals.csv")
    )


if __name__ == "__main__":
    sys.exit(main())
