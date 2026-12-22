"""What the flow loaders and fetchers read from data/flow_sources.yaml: the declared files of one
(utility, fiscal year), and whether the utility's terms let a program collect them.

FY2024 was loaded before the declaration existed, from directories each loader names itself, and
those loads are what the database and the golden reference hold. So FY2024 keeps the loaders' own
file lists. Any other year is loaded only from its declaration: exactly the declared files, under
the publisher's own names, in the declared fetch_dir, each with a retrieval in
data/flow_retrievals.csv. A year with no declaration is refused, never globbed.

Collection is a separate, per-utility question (data-engineer charter section 3: terms come
before download). `collection.<UTILITY>.status` is `allowed` or `forbidden`. A fetcher refuses every utility that
is not `allowed` before it makes a single request, and a utility missing from the block is not allowed. `allowed` is about
collection only: a utility with a `hold` has no year other than FY2024 loaded. A year's own `hold` does the same for
that year: it is declared, held on disk and logged, and not loaded until the hold is lifted. Loading, showing,
serving and redistribution follow SO-5 (docs/charter/standing_orders.md), one rule for every utility and every year.

The same entry records the publisher's terms as read: page, read time, snapshot sha256, and the governing clause
verbatim with its English. `licence` builds metadata.source_catalog.license from them, so that a loader never
writes a licence string of its own (two loaders once wrote "government standard terms" for publishers whose terms
need prior consent).
"""

import csv
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
DECLARED = ROOT / "data" / "flow_sources.yaml"
LEDGER = ROOT / "data" / "flow_retrievals.csv"
LEGACY_YEAR = 2024  # the one year loaded from the loaders' own directories: its file layout, not a year to load by default
# orchestration/pgdt_loaders.py SKIPPED: a recorded hold ends the task skipped, not failed
SKIPPED = 99


class Held(SystemExit):
    """A hold recorded in data/flow_sources.yaml: a ruling, not a fault. The loader exits SKIPPED; the text is printed and is str()."""

    def __init__(self, text):
        super().__init__(SKIPPED)
        self.text = text
        print(text, file=sys.stderr)

    def __str__(self):
        return self.text


def load(path=DECLARED):
    return yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))


def fiscal_year_arg(argv):
    """`--fiscal-year=N` or `--fiscal-year N` from a loader's arguments. There is no default: a run loads only the year a
    release event or a person names (#1418)."""
    for i, a in enumerate(argv):
        if a.startswith("--fiscal-year="):
            v = a.split("=", 1)[1]
        elif a == "--fiscal-year":
            if i + 1 >= len(argv):
                raise SystemExit("--fiscal-year needs a year")
            v = argv[i + 1]
        else:
            continue
        if not v.isdigit():
            raise SystemExit(f"--fiscal-year {v!r} is not a year")
        return int(v)
    raise SystemExit("--fiscal-year N is required: no loader defaults a year")


STAGE = "--stage"


def stage_arg(argv):
    """True when a loader's arguments hold `--stage`: it writes the year into public_data.flow_measured_audit, for the audit, and
    dt.ingest.flow_publish publishes it (Write-Audit-Publish, #1460). Without it a load writes flow_measured as it always did."""
    return STAGE in argv


def strip_fiscal_year_arg(argv):
    """The arguments without `--fiscal-year[=N]` and `--stage`, for a loader that reads utility names from the rest."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a == "--fiscal-year":
            skip = True
            continue
        if a.startswith("--fiscal-year=") or a == STAGE:
            continue
        out.append(a)
    return out


def source(declared, utility, fiscal_year):
    """The one declaration block of (utility, fiscal_year), or SystemExit."""
    hits = [
        s
        for s in declared.get("sources") or []
        if s.get("utility") == utility and s.get("fiscal_year") == fiscal_year
    ]
    if len(hits) != 1:
        raise SystemExit(
            f"{utility} FY{fiscal_year} is not declared exactly once in data/flow_sources.yaml; "
            f"a year other than FY{LEGACY_YEAR} is loaded only from its declaration"
        )
    return hits[0]


def retrieval_dates(filenames, utility, fiscal_year, ledger=LEDGER):
    """{filename: latest retrieval date (YYYY-MM-DD)} from the retrieval log, or SystemExit naming the
    files with no retrieval: a file nobody recorded fetching has no provenance to load."""
    rows = []
    p = pathlib.Path(ledger)
    if p.exists():
        with open(p, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    latest = {}
    for r in rows:
        if r.get("utility") == utility and str(r.get("fiscal_year")) == str(fiscal_year):
            latest[r["filename"]] = max(
                latest.get(r["filename"], ""), r.get("retrieved_at", "")[:10]
            )
    missing = sorted(set(filenames) - set(latest))
    if missing:
        raise SystemExit(
            f"{utility} FY{fiscal_year}: no retrieval recorded in data/flow_retrievals.csv for {missing}"
        )
    return {f: latest[f] for f in filenames}


def hold_text(declared, utility, fiscal_year, stage=False):
    """The text of the hold that keeps (utility, fiscal_year) out of public_data.flow_measured, or None. A utility's own hold stops
    every year other than FY2024, staging included; a year's hold stops its publish, and lets it be staged (`stage`) for the audit."""
    hold = collection(declared, utility).get("hold")
    if hold:
        return f"{utility} FY{fiscal_year}: on hold in data/flow_sources.yaml: {hold}"
    s = source(declared, utility, fiscal_year)
    if s.get("hold") and not stage:
        return f"{utility} FY{fiscal_year}: declared for collection and held from load: {s['hold']}"
    return None


def files_for(
    utility, fiscal_year, legacy_files, declared=None, root=ROOT, ledger=LEDGER, stage=False
):
    """(paths, declaration block or None, download date or None) for one load.

    FY2024: `legacy_files`, the loader's own list, unchanged, with no block. Any other year: the
    declared files in the declared fetch_dir, verbatim, refused if one is missing on disk or has no
    recorded retrieval; the date is the latest retrieval of those files. A hold refuses (hold_text);
    a year's own hold lets a `stage` load through, since only the publish writes flow_measured."""
    if fiscal_year == LEGACY_YEAR:
        return list(legacy_files), None, None
    declared = declared if declared is not None else load()
    held = hold_text(declared, utility, fiscal_year, stage)
    if held:
        raise Held(held)
    s = source(declared, utility, fiscal_year)
    require_corrections_ruled(s)
    names = [f["filename"] for f in s.get("files") or []]
    if not names:
        raise SystemExit(f"{utility} FY{fiscal_year}: the declaration lists no files")
    paths = [pathlib.Path(root) / "data" / s["fetch_dir"] / n for n in names]
    absent = [str(p) for p in paths if not p.is_file()]
    if absent:
        raise SystemExit(f"{utility} FY{fiscal_year}: declared files are not on disk: {absent}")
    dates = retrieval_dates(names, utility, fiscal_year, ledger)
    return [str(p) for p in paths], s, max(dates.values())


def spans_years(block):
    """True when a block's files are a publisher archive that spans several years: its fetch_dir is named for that
    span (fy2018-fy2024, fy2021-fy2025), as the declaration's header says. A load of one year from such a block keeps
    only that year's rows; the other years are loaded by their own blocks, so none is counted twice."""
    return block is not None and bool(
        re.fullmatch(r"fy\d{4}-fy\d{4}", pathlib.PurePosixPath(block["fetch_dir"]).name)
    )


_PUBLISHER_TS = re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2}) (\d{1,2}):(\d{2})")
CORRECTION_FIELDS = ("file", "from", "to", "shift_years", "rows", "evidence", "validator_ruling")


def _publisher_ts(s):
    import datetime

    m = _PUBLISHER_TS.fullmatch(str(s).strip())
    if not m:
        raise SystemExit(
            f"date correction: {s!r} is not a timestamp as the publisher writes it (YYYY/M/D H:MM)"
        )
    return datetime.datetime(*map(int, m.groups()))


def date_corrections(block):
    """{file name: entry} of the block's declared date corrections, each checked for its fields, or SystemExit.

    An entry (data/flow_sources.yaml, `date_corrections:` in a year block) names one file, a range of rows by the
    publisher's own timestamps (`from`, `to`, inclusive, as written in the file), the whole years to add to them
    (`shift_years`), the number of rows it moves (`rows`, every column of every hour in the range), the evidence, and the
    Validator's ruling. A load refuses a block unless every entry's ruling begins `accepted`. Entries are the only way a row
    dated outside its year is loaded at all (flow_reload.outside_the_year and spill_plan refuse the rest), and the batch records them in
    full, so each corrected row's publisher label is the stored timestamp less `shift_years`, inside the shifted range."""
    out = {}
    for e in (block or {}).get("date_corrections") or []:
        missing = [k for k in CORRECTION_FIELDS if e.get(k) in (None, "")]
        if missing:
            raise SystemExit(f"date correction {e.get('file')!r}: fields missing {missing}")
        if e["file"] in out:
            raise SystemExit(f"date correction {e['file']!r}: declared twice in one block")
        if (
            not isinstance(e["shift_years"], int)
            or e["shift_years"] == 0
            or not isinstance(e["rows"], int)
            or e["rows"] <= 0
        ):
            raise SystemExit(
                f"date correction {e['file']!r}: shift_years must be a non-zero whole number and rows positive"
            )
        if _publisher_ts(e["from"]) > _publisher_ts(e["to"]):
            raise SystemExit(
                f"date correction {e['file']!r}: from {e['from']} is after to {e['to']}"
            )
        if e["file"] not in [f["filename"] for f in block.get("files") or []]:
            raise SystemExit(f"date correction {e['file']!r}: not a declared file of this block")
        out[e["file"]] = e
    return out


def accepted(entry):
    """True when the Validator's recorded ruling on a date correction accepts it. The ruling is kept word for word, so
    only one that begins "accepted" counts; "pending", "rejected, ..." or anything else does not."""
    return str(entry.get("validator_ruling") or "").strip().lower().startswith("accepted")


def require_corrections_ruled(block):
    """SystemExit unless the Validator has accepted every one of the block's date corrections."""
    refused = {
        f: e["validator_ruling"]
        for f, e in sorted(date_corrections(block).items())
        if not accepted(e)
    }
    if refused:
        raise SystemExit(
            f"{block['utility']} FY{block['fiscal_year']}: date corrections not accepted by the Validator "
            f"(a ruling must begin 'accepted'): {refused}"
        )


def correct_dates(block, filename, parsed):
    """(parsed with the file's declared correction applied, rows moved). `parsed` is a loader's parse output: tuples whose
    last element is the series [(ts, value)]. A file with no entry is returned as it is. SystemExit when the rows in the
    range differ from the declared count, when a moved hour lands on an hour the same column already has (the
    publisher's label could then not be told back), or when a corrected column is not hourly from its first hour to its
    last, with no gap and no repeat (the Validator's condition on the first correction, 2026-10-30)."""
    e = date_corrections(block).get(filename)
    if e is not None and not accepted(e):
        raise SystemExit(
            f"{filename}: date correction not accepted by the Validator: {e['validator_ruling']!r}"
        )
    if e is None:
        return parsed, 0
    lo, hi, k = _publisher_ts(e["from"]), _publisher_ts(e["to"]), e["shift_years"]
    out, moved = [], 0
    for item in parsed:
        series = item[-1]
        kept = {ts for ts, _ in series if not lo <= ts <= hi}
        new = []
        for ts, v in series:
            if lo <= ts <= hi:
                try:
                    ts = ts.replace(year=ts.year + k)
                except ValueError:
                    raise SystemExit(
                        f"date correction {filename!r}: {ts} has no date {k:+d} years on"
                    ) from None
                if ts in kept:
                    raise SystemExit(
                        f"date correction {filename!r}: column {item[1]} already has {ts}; the shift would hide a label"
                    )
                moved += 1
            new.append((ts, v))
        hours = sorted(ts for ts, _ in new)
        step = [
            (a, b)
            for a, b in zip(hours, hours[1:], strict=False)
            if (b - a).total_seconds() != 3600
        ]
        if step:
            raise SystemExit(
                f"date correction {filename!r}: column {item[1]} is not hourly after the shift ({step[0][0]} "
                f"to {step[0][1]}, {len(step)} breaks)"
            )
        out.append(item[:-1] + (new,))
    if moved != e["rows"]:
        raise SystemExit(
            f"date correction {filename!r}: {moved:,} rows in {e['from']}..{e['to']}, declared {e['rows']:,}"
        )
    return out, moved


def collection(declared, utility):
    """The utility's collection entry ({status, ...}); `{"status": "not declared"}` when there is none."""
    return (declared.get("collection") or {}).get(utility) or {"status": "not declared"}


def require_collection_allowed(declared, utility):
    """Raise unless the utility's terms, as recorded, let a program collect its files."""
    c = collection(declared, utility)
    if c.get("status") != "allowed":
        raise SystemExit(
            f"[fetch] {utility}: automated collection is {c.get('status')!r} in data/flow_sources.yaml "
            f"({c.get('basis', 'no basis recorded')}); nothing is fetched"
        )
    return c


LICENCE_FIELDS = ("terms", "terms_read", "terms_sha256", "clause", "clause_en")


def licence(declared, utility):
    """metadata.source_catalog.license for the utility: the terms page, when it was read and the sha256 of that
    snapshot, the governing clause verbatim and in English. SystemExit if any of them is missing, so a loader cannot
    fall back to a string of its own."""
    c = collection(declared, utility)
    missing = [k for k in LICENCE_FIELDS if not c.get(k)]
    if missing or not isinstance(c.get("clause"), list):
        raise SystemExit(
            f"{utility}: data/flow_sources.yaml records no terms to cite ({missing or ['clause is not a list']}); "
            "nothing is written to the catalogue"
        )
    quoted = " / ".join(f'"{q}"' for q in c["clause"])
    return f"{c['terms']} (read {c['terms_read']}, sha256 {c['terms_sha256']}): {quoted} In English: {c['clause_en']}"
