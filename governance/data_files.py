"""Contract C16b's rule: which data files Git may track, and which of them hold values per station.

The public repository (the plan of 2026-12-02, B4 to B6) is built from a cleaned HEAD of this one, and nothing checked whether a new file
carries per-station content: estimates, truth or scores keyed by station. This module is that check, in two parts.

The allowlist. Every tracked file under data/, artifacts/ and output/ is listed in governance/data_files_baseline.txt, and the list only
shrinks. A newly tracked file there that the list does not hold fails, named. A listed file that is no longer tracked fails too, so the
change that untracks a file deletes its line, and the list never goes stale. A line that the list's first committed version did not hold
fails as well (read from git, as C43's baseline is: governance/declared_tables.py first_version), so adding a line cannot let a file in.

The header sniff. Every tracked CSV, TSV, JSON or Parquet file anywhere in the repository is read cheaply (the first lines of a text file,
the schema in a Parquet file's footer) for a station key column beside a numeric column. The station keys are the names in KEY_COLUMNS:
the register's key columns (docs/DATA_CONTRACT.md: substation_master's station_id, station_key_map's src_name and key, the crosswalk's
station_key, the roster's national_id), the short forms the pipelines write (sid, name_norm), and the station name columns, since the
register's key is a station's normalised name. A JSON object keyed by an engine station id (`TEPCO|<name>`) counts too. A file the sniff
finds is per-station; the ones known today carry the mark `per-station` on their line of the baseline and are reported as the known set.
A new one fails, and so does a mark on a file the sniff no longer finds, so the marks shrink with the files. A mark that the first
committed version did not carry fails like a new line.

The required inputs. REQUIRED lists the tracked files a clone needs to run and check the engine (the migration audit of 2026-07-28); each
must stay tracked.

The private data root. PRIVATE lists the files that left Git but are kept at their paths in the private data root: the files of record that
hold estimates, truth or scores per station (the plan's group A), the register and topology files keyed by station name, code or
coordinates (group B), and the third-party file a build still reads (the plan's B5). Git does not
track them (.gitignore); they sit at the same paths, so no reader changed. A checkout has the private data root when any of them is present.
There, each file with a pin must be present and hash-equal to it, under the "lf" rule of dt/registry/fingerprint.py, so a changed or
missing copy fails as a changed tracked file used to. A public clone holds none of them, and the check reports them as absent. The pin of
station_levels_v6.csv is the golden reference's (artifacts/golden/fy2024.json), so it is kept in one place. A file without a pin is kept in
the private data root and read by nothing that must run (the archive). The third-party files with no redistribution right that no build
reads left Git with no entry in PRIVATE; THIRD_PARTY lists them, and data/MANIFEST.yaml fingerprints them with the rest of data/.

The restore. A pull or fast-forward across the change that untracked a file deletes it from that checkout's disk, and a new worktree or
clone never had it. restore() puts every file of PRIVATE and THIRD_PARTY back at its path, from one source: the folder the host setting
PGDT_PRIVATE_STORE names (the private store, a copy of the private data root kept outside every checkout), or, where that is not set, this
repository's history: the file as it was in the parent of the last commit that deleted it, written byte for byte. It never overwrites: a
present file whose hash under the "lf" rule equals its pin (or, unpinned, the source's) is kept; one that differs is refused, and both
hashes are named. Afterwards every pinned file must be present and hash-equal to its pin. It prints counts and hashes, never content.
`python governance/data_manifest.py --restore-private` runs it: host_tasks.py checkout --target clone after each move (a deploy), sync_clone.sh after a fast-forward.

check_contracts.py runs judge() as C16b; tests/unit/test_data_files.py plants each fault and restores a planted root.
"""
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "governance"))
import declared_tables  # noqa: E402  (first_version: the one way a baseline is read at its first commit)

BASELINE = ROOT / "governance" / "data_files_baseline.txt"
SCOPE = ("data/", "artifacts/", "output/")
MARK = "per-station"

REQUIRED = (
    "artifacts/fit/fit_regional_capacity_202409.csv",
    "artifacts/fit/fit_device_regional_2024.csv", "artifacts/fit/fit_jika_kensu_2024.csv",
    "artifacts/out/tepco_edges_raw.csv",
    # stage2_monthly_blind.csv stays required although persist stopped reading it (IWA-79, Zetrach-Solution/power-grid-dt-history#27): governance/golden.py's collect() and
    # dt/validate still read it, so it must be tracked for a clone to check and validate.
    "artifacts/out/stage2_monthly_blind.csv",
    "artifacts/out/national_verdict_v5.csv",
    "artifacts/out/monthly_factor_tepco.json", "artifacts/out/hourshape_factor_tepco.json",
    "artifacts/out/examiner_harmonized_fy2024.csv",
    "output/vendor/deckgl.min.js", "output/vendor/maplibre.js", "output/vendor/maplibre.css",
)

# The private data root: path -> its pin (sha256 under the "lf" rule), GOLDEN for the golden reference's pin, or None for a file kept but not
# pinned. Five of the pinned per-station files were REQUIRED until they left Git (the plan's pull request 2), and two more are read by the
# scorer's comparison and the published figures; five register and topology files (pull request 3) have a reader too. The unpinned ones
# have no reader that must run.
GOLDEN = "the golden reference"
GOLDEN_FILE = ROOT / "artifacts" / "golden" / "fy2024.json"
PRIVATE = {
    "artifacts/out/station_levels_v6.csv": GOLDEN,           # the engine's level per station; dt/calib/p0_phantom_lf.py writes it
    "artifacts/validation/h0/micro_accuracy.csv":            # gen_key_numbers' validation_entries (IWA-87); dt/validate/h0_rescore.py
        "42ca82a01f9fbe7ad0951fba075a4f7a905b7bcb64f81ed34eebbe663c55133c",
    "artifacts/out/micro_accuracy_v62.csv":                  # no generator; kept for dt/validate/h0_compare.py
        "721b690b502a795029f66e290927621562b1add74f0c023e008591e353646df4",
    "output/validation/val_daily_fy2024.json":               # daily estimate and truth per station; dt/validate/gen_val_daily_fy2024.py
        "80f7d05be505a3f1d52780ea75a045dd58d72a420ad20b767642440ee0d3f53a",
    "data/external/haihen_list_dem_dedup_shiftjis.csv":      # the internal station list (source catalogue row L1); build_canonical_roster
        "efbcd253eb553250d19299e17cef25c80503732517c910b52005e85e8ccb2a01",
    # The scorer's output of 2026-09-11 (h0_rescore); dt/validate/h0_compare.py reads it. The accuracy panel's manifest.json names an input
    # station_scores.csv with another hash: that is the panel run's own copy of a later scoring, not this file.
    "artifacts/validation/h0/station_scores.csv":
        "40cd76170b96220ce67e436a217081ffc138716f917157914c69e863f980c474",
    "artifacts/validation/accuracy_panel/accuracy_panel.json":   # the Validator's panel; gen_key_numbers' validation_panel (C15)
        "035593e05e89acddd6cb393ae7cb83a878c1626895b8effc2e08e2e6d8dd8e09",
    "artifacts/out/station_levels_v7.csv": None,             # the P5 experiment's levels, rejected (docs/REJECTED.md)
    "output/tepco_goldstd/national_haihen_list.tsv": None,   # archive: no reader (legacy/, its one reader, left main)
    "output/tepco_goldstd/haihen_master_list.tsv": None,     # archive: no reader
    "output/tepco_goldstd/national_explorer_prededup_20260707.html": None,   # archive: its one-off reader is retired
    # The third-party KML export of TEPCO's map (source catalogue row M1): no licence, and the author asks to be contacted before any
    # secondary use. dt/foundation/build_canonical_roster.py reads it. It was REQUIRED until it left Git (the plan's B5); its pin is its
    # data/MANIFEST.yaml entry, which hashes the same bytes.
    "data/matsuo_live/tepco.kml":
        "4d0ce2bb7dbebdf82c59b1cf24299a8b1b082c4f1df96c86cf2e8a698ee95e3c",
    # Group B (the plan's pull request 3): the register and topology files, keyed by station name, code or coordinates. The five with a
    # reader are pinned: dt/foundation/build_canonical_roster.py reads the three TEPCO voltage tables, and the two tables read off the
    # system diagrams (whose publisher forbids reproduction) feed dt/foundation/keitozu_far_solve.py and keitozu_integrate.py. Each reader
    # stops, naming RESTORE_COMMAND, when its file is absent.
    "output/tepco_goldstd/voltage_class_officialonly.tsv":
        "381a0698f3a6c54423b303869d4a6380bf55835360e49dbd35440280ed13a2c8",
    "output/tepco_goldstd/voltage_class_with_matsuo.tsv":
        "8af9930c7acae716a63b08ec7c2cbd0cc4bf00293d0e440af3546bfd8eaa8040",
    "output/tepco_goldstd/vpri_from_flow_fy2024.tsv":
        "6fef6a3b099f64115bde90859bcce1cdde48f76410b22cae6ff2f223017ee385",
    "artifacts/out/keitozu_labels.csv":                       # dt/foundation/keitozu_ocr.py writes it
        "61ddfccac54134bee63508c1dbe50bc7688c601901f6f774609bef997a461d46",
    "artifacts/out/keitozu_far_proposals.csv":                # dt/foundation/keitozu_far_solve.py writes it
        "33b5649f0358a580c83b5ce3bb300fd06deac13891c79f9afc3a4902db6909f0",
    # The rest have no reader in the code, and only the Kansai diff a writer; they are kept as the archive of how the register was built: the
    # utilities' official rosters against the register, the coordinate and deduplication audits, the isolated-station checks and the TEPCO
    # roster tables.
    "output/tepco_goldstd/chubu_official_coords_audit.tsv": None,
    "output/tepco_goldstd/chubu_official_roster_diff.tsv": None,
    "output/tepco_goldstd/chugoku_official_roster_diff.tsv": None,
    "output/tepco_goldstd/hokkaido_official_roster_diff.tsv": None,
    "output/tepco_goldstd/hokuriku_official_roster_diff.tsv": None,
    "output/tepco_goldstd/kansai_official_roster_diff.tsv": None,       # dt/ingest/ingest_kansai_official_roster.py writes it
    "output/tepco_goldstd/kyushu_official_roster_diff.tsv": None,
    "output/tepco_goldstd/okinawa_official_roster_diff.tsv": None,
    "output/tepco_goldstd/shikoku_official_roster_diff.tsv": None,
    "output/tepco_goldstd/tohoku_official_roster_diff.tsv": None,
    "output/tepco_goldstd/current_1417_for_diff.tsv": None,
    "output/tepco_goldstd/dedup_matsuo_audit.tsv": None,
    "output/tepco_goldstd/isolated_no_topology.tsv": None,
    "output/tepco_goldstd/isolated_verified_3tier.json": None,
    "output/tepco_goldstd/isolated_verified_3tier.tsv": None,
    "output/tepco_goldstd/matsuo_topo_candidates.tsv": None,
    "output/tepco_goldstd/official_gai_removed.tsv": None,
    "output/tepco_goldstd/osm_verify_audit.tsv": None,
    "output/tepco_goldstd/roster_ex_tepco.tsv": None,
}

# The other third-party files with no redistribution right that left Git (the plan's B5, Zetrach-Solution/power-grid-dt-history#2062): no build reads them, so they carry no pin
# (data/MANIFEST.yaml fingerprints them), but they stay in the private data root, and restore() brings them back with PRIVATE's.
THIRD_PARTY = (
    "data/_area_jukyu/chubu_2023.csv", "data/_area_jukyu/chugoku_2023.csv", "data/_area_jukyu/hokkaido_2023_demand.csv",
    "data/_area_jukyu/hokuriku_202304.csv", "data/_area_jukyu/hokuriku_202305.csv", "data/_area_jukyu/hokuriku_202306.csv",
    "data/_area_jukyu/hokuriku_202307.csv", "data/_area_jukyu/hokuriku_202308.csv", "data/_area_jukyu/hokuriku_202309.csv",
    "data/_area_jukyu/hokuriku_202310.csv", "data/_area_jukyu/hokuriku_202311.csv", "data/_area_jukyu/hokuriku_202312.csv",
    "data/_area_jukyu/hokuriku_202401.csv", "data/_area_jukyu/hokuriku_202402.csv", "data/_area_jukyu/hokuriku_202403.csv",
    "data/_area_jukyu/kansai_2023.csv", "data/_area_jukyu/okinawa_2023.csv", "data/_area_jukyu/okinawa_202402.csv",
    "data/_area_jukyu/okinawa_202403.csv", "data/_area_jukyu/shikoku_2023_fromxlsx.csv", "data/_area_jukyu/shikoku_202403.csv",
    "data/_area_jukyu/shikoku_juyo_2023.csv", "data/_area_jukyu/tepco_area-2023.csv", "data/_area_jukyu/tohoku_2023_1Q.csv",
    "data/_area_jukyu/tohoku_2023_2Q.csv", "data/_area_jukyu/tohoku_2023_3Q.csv", "data/_area_jukyu/tohoku_2023_4Q.csv",
    "data/_area_jukyu/tohoku_eria_202304.csv",
    "data/chubu/published/henden_01.csv", "data/chubu/published/henden_02.csv", "data/chubu/published/henden_03.csv",
    "data/chubu/published/henden_04.csv", "data/chubu/published/henden_05.csv", "data/chubu/published/henden_06.csv",
    "data/chubu/published/henden_07.csv",
    "data/chubu/published/zip/KRSIH010.zip", "data/chubu/published/zip/KRSIH011.zip", "data/chubu/published/zip/KRSIH012.zip",
    "data/chubu/published/zip/KRSIH013.zip", "data/chubu/published/zip/KRSIH014.zip", "data/chubu/published/zip/KRSIH015.zip",
    "data/chubu/published/zip/KRSIH016.zip",
    "data/external/tepco_grid_kml.kml",
    "data/matsuo_live/chubu.kml", "data/matsuo_live/chugoku.kml", "data/matsuo_live/hokkaido.kml", "data/matsuo_live/hokuriku.kml",
    "data/matsuo_live/kansai.kml", "data/matsuo_live/kyushu.kml", "data/matsuo_live/okinawa.kml", "data/matsuo_live/shikoku.kml",
    "data/matsuo_live/tohoku.kml", "data/matsuo_live/trunk_national.kml",
    "data/tohoku/published_hc/local01_tr.pdf", "data/tohoku/published_hc/local02_tr.pdf", "data/tohoku/published_hc/local03_tr.pdf",
    "data/tohoku/published_hc/local06_tr.pdf", "data/tohoku/published_hc/local07_tr.pdf",
)
# The host setting that names the private store, the copy of the private data root that a checkout is filled from (conf/deploy/host.env.template).
STORE_SETTING = "PGDT_PRIVATE_STORE"
# The one command that runs restore() (governance/verify.py, CLAUDE.md, governance/host_tasks.py prepare_clone and orchestration/wsl/sync_clone.sh run or name it).
RESTORE_COMMAND = "python governance/data_manifest.py --restore-private"

# The station key columns, compared lower-cased after stripping quotes and spaces. The two Japanese names (the haihen list's and the
# utilities' station name headers) are written as escapes, so that this file holds no CJK character (the english-only hook).
KEY_COLUMNS = frozenset({
    "key", "station_key", "sid", "name_norm",                                # the pipelines' and the engine's keys
    "station_id", "src_name", "national_id",                                 # the register's keys (substation_master, station_key_map, the roster)
    "register_key",                                                          # the register key as the accuracy panel writes it
    "station_name", "\u914d\u5909\u540d", "\u5909\u96fb\u6240\u540d",       # the station's name, which the register's key is normalised from
})
KEY_SUFFIXES = ("_sid", "_station_id", "_station_key", "_national_id")      # master_sid, survivor_sid and the like
UTILITIES = ("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")
TEXT_SUFFIXES = {".csv": "table", ".tsv": "table", ".json": "json", ".geojson": "json", ".jsonl": "json", ".ndjson": "json"}
SNIFF_SUFFIXES = (*TEXT_SUFFIXES, ".parquet")
TABLE_BYTES = 16384          # a header and a few rows
JSON_BYTES = 65536           # the first objects of a JSON file
HEADER_LINES = 12            # a header may follow a few lines of title (the utilities' published files)
SAMPLE_ROWS = 5

_NUMBER = re.compile(r"[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?")
_FLAT_OBJECT = re.compile(r"\{[^{}]*\}")
_FIELD = re.compile(r'"((?:[^"\\]|\\.)*)"\s*:\s*("(?:[^"\\]|\\.)*"|[-+\d.][^,}\]\s]*|\[|\{|true|false|null)')
# An object key that is an engine station id, `TEPCO|<name>`, with a value; `CHUBU|partial` (an area and a lower-case word: a stratum, not a
# station) is not one.
_STATION_ID_KEY = re.compile(r'"(?:' + "|".join(UTILITIES) + r')\|(?![a-z_]+")[^"]+"\s*:\s*[\[{\d-]')


def is_key(column):
    c = column.strip().strip('"').strip().lower()
    return c in KEY_COLUMNS or c.endswith(KEY_SUFFIXES)


def _is_number(value):
    return bool(_NUMBER.fullmatch(value.strip().strip('"').strip()))


def _decode(data, truncated):
    """Text of the first bytes of a file: UTF-8 (with or without a BOM), else Shift JIS (cp932); a cut file loses its partial last line."""
    if truncated and b"\n" in data:
        data = data[:data.rindex(b"\n")]
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _head(path, size):
    with open(path, "rb") as f:
        data = f.read(size + 1)
    return _decode(data[:size], len(data) > size)


def sniff_table(text):
    """(key columns, numeric columns) of the first header row that holds a station key, from the rows after it; ([], []) when none does."""
    lines = text.splitlines()
    for i, line in enumerate(lines[:HEADER_LINES]):
        delim = "\t" if line.count("\t") > line.count(",") else ","
        header = next(csv.reader(io.StringIO(line), delimiter=delim), [])
        keys = [h.strip() for h in header if is_key(h)]
        if not keys:
            continue
        rows = list(csv.reader(io.StringIO("\n".join(lines[i + 1:i + 1 + SAMPLE_ROWS])), delimiter=delim))
        numeric = []
        for j, h in enumerate(header):
            if is_key(h):
                continue
            vals = [r[j].strip() for r in rows if j < len(r) and r[j].strip()]
            if vals and all(_is_number(v) for v in vals):
                numeric.append(h.strip())
        return keys, numeric
    return [], []


def sniff_json(text):
    """(key fields, numeric fields) of the first flat object that holds a station key field beside a numeric one, or (["<UTILITY>|<name>"],
    ["(values)"]) when objects are keyed by an engine station id; ([], []) when neither is found in the text."""
    if _STATION_ID_KEY.search(text):
        return ["<UTILITY>|<name>"], ["(values)"]
    for obj in _FLAT_OBJECT.finditer(text):
        fields = _FIELD.findall(obj.group(0))
        keys = [k for k, _ in fields if is_key(k)]
        numeric = [k for k, v in fields if not is_key(k) and _is_number(v)]
        if keys and numeric:
            return keys, numeric
    return [], []


def sniff_parquet(path):
    """(key columns, numeric columns) from a Parquet file's schema, read from its footer only."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    schema = pq.read_schema(path)
    keys = [n for n in schema.names if is_key(n)]
    numeric = [f.name for f in schema if not is_key(f.name)
               and (pa.types.is_integer(f.type) or pa.types.is_floating(f.type) or pa.types.is_decimal(f.type))]
    return keys, numeric


def sniff(path):
    """(key columns, numeric columns) of one file, by its suffix; a file is per-station when both are non-empty."""
    path = pathlib.Path(path)
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return sniff_parquet(path)
    if TEXT_SUFFIXES.get(suffix) == "table":
        return sniff_table(_head(path, TABLE_BYTES))
    return sniff_json(_head(path, JSON_BYTES))


def per_station(root=ROOT, files=None):
    """({path: (key columns, numeric columns)} of the tracked files the sniff finds, [path: why] of those it could not read)."""
    files = tracked(root) if files is None else files
    found, unread = {}, []
    for f in files:
        if not f.lower().endswith(SNIFF_SUFFIXES):
            continue
        try:
            keys, numeric = sniff(pathlib.Path(root) / f)
        except FileNotFoundError:
            continue                                   # tracked but deleted in the working tree: the allowlist names it
        except Exception as e:                         # a file that cannot be read is reported, never passed as clean
            unread.append(f"{f}: {type(e).__name__}: {str(e)[:80]}")
            continue
        if keys and numeric:
            found[f] = (keys, numeric)
    return found, unread


def read_baseline(text):
    """({path: marked per-station}, problems) of the baseline's text."""
    entries, problems = {}, []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) > 2 or (len(parts) == 2 and parts[1] != MARK):
            problems.append(f"line {i} is not 'path' or 'path {MARK}': {line!r}")
            continue
        if parts[0] in entries:
            problems.append(f"line {i} lists {parts[0]} a second time")
        entries[parts[0]] = len(parts) == 2
    return entries, problems


def load(path=BASELINE):
    """The baseline as it is; an absent baseline lists nothing, so every tracked data file is new."""
    path = pathlib.Path(path)
    return read_baseline(path.read_text(encoding="utf-8")) if path.exists() else ({}, [f"{path.name} is missing"])


def first(path=BASELINE, root=ROOT):
    """The baseline of its first committed version, None when no commit holds it yet (then the list as it is counts as the first)."""
    text = declared_tables.first_version(path, root)
    return None if text is None else read_baseline(text)[0]


def pins(golden_file=GOLDEN_FILE, private=None):
    """{path: sha256 or None} of PRIVATE, with GOLDEN read from the golden reference. A pin the reference does not hold raises."""
    private = PRIVATE if private is None else private
    out = {}
    for path, pin in private.items():
        if pin == GOLDEN:
            ref = json.loads(pathlib.Path(golden_file).read_text(encoding="utf-8"))
            if ref.get("_meta", {}).get("inputs_hash_rule") != "lf":
                raise ValueError(f"{golden_file} pins {path} under a rule other than 'lf'")
            pin = ref["inputs_sha256"][path]
        out[path] = pin
    return out


def private_state(root=ROOT, golden_file=GOLDEN_FILE, private=None):
    """{path: (pin, sha256 now)} for each PRIVATE file; sha256 now is None when the file is absent from this checkout."""
    # The one hash rule (IWA-136), the golden reference's; imported here, so that the sniff alone needs no dt.
    from dt.registry.fingerprint import file_sha256
    return {path: (pin, file_sha256(pathlib.Path(root) / path, "lf")) for path, pin in pins(golden_file, private).items()}


def _lf_sha256(data):
    from dt.registry.fingerprint import content_bytes
    return hashlib.sha256(content_bytes(data, "lf")).hexdigest()


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True)


def tracked(root=ROOT):
    """The tracked files, as git lists them. A failure raises: a check that cannot list the files must not report none."""
    p = _git(root, "ls-files", "-z")
    if p.returncode != 0:
        raise RuntimeError("git ls-files failed: " + p.stderr.decode("utf-8", "replace").strip()[-200:])
    return [f for f in p.stdout.decode("utf-8").split("\0") if f]


def deleting_commits(root, paths):
    """{path: the last commit that deleted it} for those of `paths` some commit of this history deleted. One walk of the history for all of
    them: the walk `git log -1 --diff-filter=D -- <path>` takes for one path, newest first, so the first commit that names a path is its."""
    if not paths:
        return {}
    log = _git(root, "-c", "core.quotepath=off", "log", "--diff-filter=D", "--name-only", "--format=commit %H", "--", *paths)
    out, commit, wanted = {}, None, set(paths)
    for line in log.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("commit "):
            commit = line.split()[1]
        elif line in wanted and line not in out:
            out[line] = commit
    return out


def from_history(root, paths):
    """{path: its bytes in the parent of the last commit that deleted it} for those of `paths` that some commit of this history deleted, as
    git stores them (no text conversion). One `git cat-file --batch` reads them all."""
    deleted = deleting_commits(root, sorted(paths))
    if not deleted:
        return {}
    order = sorted(deleted)
    batch = subprocess.run(["git", "cat-file", "--batch"], cwd=root, capture_output=True,
                           input="".join(f"{deleted[p]}^:{p}\n" for p in order).encode("utf-8"))
    out, data, at = {}, batch.stdout, 0
    if batch.returncode:
        return out                                  # every path then reports that it has no source
    for path in order:
        end = data.index(b"\n", at)
        head = data[at:end].split()
        at = end + 1
        if len(head) == 3 and head[1] == b"blob":
            size = int(head[2])
            out[path] = data[at:at + size]
            at += size + 1                          # the blob and the newline after it
        elif len(head) == 3:
            at += int(head[2]) + 1                  # not a blob: skipped
    return out


def from_store(store, paths):
    """{path: its bytes in the private store} for those of `paths` the store holds."""
    found = {p: pathlib.Path(store) / p for p in paths}
    return {p: f.read_bytes() for p, f in found.items() if f.is_file()}


def store_setting():
    """The folder PGDT_PRIVATE_STORE names on this host, or None when it is not set."""
    sys.path.insert(0, str(ROOT))
    from dt import paths
    return paths.setting(STORE_SETTING, required=False)


def restore(root=ROOT, store=None, golden_file=GOLDEN_FILE, private=None, third_party=THIRD_PARTY):
    """Materialise the private data root in the checkout at `root`: ({count name: n}, [problem]), no problem when it is whole.

    Every path of PRIVATE and THIRD_PARTY that git does not track here is written from `store` (a folder) when it is given, else from this
    repository's history (from_history). A present file is never overwritten: kept when its hash under the "lf" rule equals its pin, or,
    with no pin, the source's; refused, with both hashes, when it differs. A source that differs from its pin is not written. Afterwards
    every pinned file must be present here and equal to its pin."""
    root = pathlib.Path(root)
    wanted = pins(golden_file, private)
    for path in third_party:
        wanted.setdefault(path, None)
    tracked = set(_git(root, "ls-files", "-z", "--", *sorted(wanted)).stdout.decode("utf-8").split("\0")) - {""}
    counts = dict.fromkeys(("paths", "restored", "in place", "tracked here", "refused", "no source", "pinned", "pinned hash-equal"), 0)
    counts["paths"] = len(wanted)
    problems = []
    now = {p: _lf_sha256((root / p).read_bytes()) for p in wanted if p not in tracked and (root / p).is_file()}
    need = [p for p in wanted if p not in tracked and not (wanted[p] and now.get(p) == wanted[p])]   # a pinned file in place needs no source
    sources = from_store(store, need) if store else from_history(root, need)
    for path, pin in sorted(wanted.items()):
        if path in tracked:
            counts["tracked here"] += 1
            continue
        source = sources.get(path)
        expected = pin or (None if source is None else _lf_sha256(source))
        if path in now:
            if expected is not None and now[path] == expected:
                counts["in place"] += 1
            elif expected is None:
                counts["no source"] += 1
                problems.append(f"{path}: present (sha256 {now[path]}), no source to compare it with; left as it is")
            else:
                counts["refused"] += 1
                problems.append(f"{path}: present with sha256 {now[path]}, expected {expected}; left as it is, not overwritten")
            continue
        if source is None:
            counts["no source"] += 1
            problems.append(f"{path}: absent, and {'the private store does not hold it' if store else 'no commit of this history deleted it'}")
            continue
        got = _lf_sha256(source)
        if pin and got != pin:
            counts["refused"] += 1
            problems.append(f"{path}: the source has sha256 {got}, its pin is {pin}; not written")
            continue
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".restore-part")
        part.write_bytes(source)
        os.replace(part, target)
        counts["restored"] += 1
    for path, (pin, sha) in private_state(root, golden_file, private).items():
        if pin and path not in tracked:
            counts["pinned"] += 1
            if sha == pin:
                counts["pinned hash-equal"] += 1
            elif not any(p.startswith(f"{path}:") for p in problems):
                problems.append(f"{path}: sha256 {sha or 'absent'} after the restore, its pin is {pin}")
    return counts, problems


def restore_report(counts, problems, source):
    """The lines restore() is reported in: counts, and each problem with its hashes; never a file's content."""
    lines = [f"[private] source: {source}",
             f"[private] {counts['paths']} paths: {counts['restored']} restored, {counts['in place']} already in place, "
             f"{counts['tracked here']} tracked here; {counts['refused']} refused, {counts['no source']} without a source",
             f"[private] pinned: {counts['pinned hash-equal']} of {counts['pinned']} hash-equal to their pins (the \"lf\" rule)"]
    return lines + [f"  {p}" for p in problems] + [f"[private] {'FAIL' if problems else 'PASS'}"]


def judge(tracked, baseline, first_baseline, found, unread=(), required=REQUIRED, private=None):
    """The verdict of C16b: {problem kind: sorted items}, empty when clean.

    `tracked`: the tracked paths; `baseline`: {path: marked} as it is; `first_baseline`: the same at its first commit (None: not committed
    yet); `found`: per_station()'s {path: (keys, numeric)}; `unread`: the files the sniff could not read; `private`: private_state()'s
    {path: (pin, sha256 now)}, None to leave the private data root unchecked."""
    tracked = set(tracked)
    in_scope = {f for f in tracked if f.startswith(SCOPE)}
    first_baseline = baseline if first_baseline is None else first_baseline
    marked = {p for p, m in baseline.items() if m}
    out = {
        "new tracked data file, not on governance/data_files_baseline.txt": sorted(in_scope - set(baseline)),
        "on the baseline but not tracked, delete the line": sorted(set(baseline) - tracked),
        "on the baseline but outside data/, artifacts/ and output/": sorted(p for p in baseline if not p.startswith(SCOPE)),
        "the baseline grew against its first committed version": sorted(set(baseline) - set(first_baseline)),
        f"marked {MARK} but not at its first committed version": sorted(p for p in marked if not first_baseline.get(p)),
        "new per-station file (a station key column beside numeric ones)": sorted(
            f"{p} ({', '.join(k[:2])} beside {', '.join(n[:3])})" for p, (k, n) in found.items() if p not in marked),
        f"marked {MARK} but the sniff finds no station key now, drop the mark": sorted(p for p in marked & tracked if p not in found),
        "could not be read by the sniff": sorted(unread),
        "required input not tracked": sorted(f for f in required if f not in tracked),
    }
    private = private or {}
    if any(now is not None for _, now in private.values()):          # this checkout has the private data root
        out[f"missing from the private data root, restore it: {RESTORE_COMMAND}"] = sorted(
            p for p, (pin, now) in private.items() if pin and now is None)
        out["in the private data root but not equal to its pin"] = sorted(
            p for p, (pin, now) in private.items() if pin and now is not None and now != pin)
    return {k: v for k, v in out.items() if v}


def self_test():
    """(ok, lines): plants each fault judge() must see and requires each to be caught, and a clean case to stay clean."""
    tracked = {"data/a.csv", "artifacts/s.csv", "docs/x.md"}
    base = {"data/a.csv": False, "artifacts/s.csv": True}
    found = {"artifacts/s.csv": (["key"], ["level"])}
    req = ("data/a.csv",)
    cases = [
        ("a clean tree", judge(tracked, base, base, found, required=req), None),
        ("a new data file", judge(tracked | {"output/new.json"}, base, base, found, required=req), "new tracked data file"),
        ("an untracked file left on the list", judge(tracked - {"data/a.csv"}, base, base, found, required=()), "on the baseline but not tracked"),
        ("a list that grew", judge(tracked | {"data/b.csv"}, {**base, "data/b.csv": False}, base, found, required=req), "the baseline grew"),
        ("a new per-station file", judge(tracked | {"dt/t.csv"}, base, base, {**found, "dt/t.csv": (["sid"], ["mw"])}, required=req),
         "new per-station file"),
        ("a mark added", judge(tracked, {**base, "data/a.csv": True}, base, {**found, "data/a.csv": (["sid"], ["mw"])}, required=req),
         f"marked {MARK} but not at its first"),
        ("a stale mark", judge(tracked, base, base, {}, required=req), "drop the mark"),
        ("a required input untracked", judge(tracked, base, base, found, required=req + ("data/gone.csv",)), "required input not tracked"),
        ("a clone without the private data root", judge(tracked, base, base, found, required=req,
                                                         private={"out/p.csv": ("aa", None), "out/q.csv": (None, None)}), None),
        ("the private data root as pinned", judge(tracked, base, base, found, required=req,
                                                  private={"out/p.csv": ("aa", "aa"), "out/q.csv": (None, "bb")}), None),
        ("a pinned private file missing", judge(tracked, base, base, found, required=req,
                                                private={"out/p.csv": ("aa", None), "out/q.csv": (None, "bb")}), "missing from the private"),
        ("a private file that moved from its pin", judge(tracked, base, base, found, required=req,
                                                         private={"out/p.csv": ("aa", "ab"), "out/q.csv": (None, "bb")}), "not equal to its pin"),
    ]
    ok, lines = True, []
    for label, got, want in cases:
        bites = (not got) if want is None else any(want in k for k in got)
        ok = ok and bites
        lines.append(f"  {'ok' if bites else 'FAILED'}: {label} -> {sorted(got) or 'clean'}")
    return ok, lines
