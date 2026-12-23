"""The record a build leaves in the publication database: metadata.build_info (one row per run) and metadata.build_definition (named definitions and
counts the run was built with). The record's rule, `info` and `file_sha256`, is loaded by file path by dbt's stage dbt/models/pub_build/stg_pub__build_info.py,
which pub_build_info merges into the run's row first, as its own step (tag pub_record); the champion's commit and version reach it as the one JSON line of
`python -m dt model-registry resolve --provenance` (`champion_provenance`), so MLflow is read here alone. The definitions' rule, `parse_values`, `NAMED`
and `definitions`, is loaded by file path by dbt's stage dbt/models/pub_build/stg_pub__build_values.py, which pub_build_definition merges into the
run's rows (#1791).

Nothing here touches a database. A figure is never typed here: the counts come from the Operator's output of db/pub/build_values.sql (`name|value|unit` lines), the two
hashes are of the files themselves, the commit and the estimate version are the champion's (`champion_provenance`: the run behind `models:/<engine>@champion`, decision
0082 point 2), and the only values written in this module are the build definitions that are choices rather than measurements (NAMED).

The file hash rule (IWA-136) lives here, and every reader of a file digest imports it from here (governance/golden.py, governance/data_files.py,
dt/training/regen_check.py, db/pub/hash_fill1.py, dt/registry/tracking.py). `dbt build --target pub --select tag:pub_build` cannot import it: its stage
dbt/models/pub_build/stg_pub__key_number.sql restates "lf" in SQL for docs/key_numbers.json, and tests/unit/test_pub_key_number.py holds the two equal:

    "lf"     a file with no NUL byte is read with every CRLF as LF; a lone CR is kept, and a file with a NUL byte is hashed as it is. It is a
             heuristic for the committed form, not git's object, and it consults neither .gitattributes nor core.autocrlf. For a file git stores
             with LF it gives the content git stores, so a Windows checkout (CRLF on disk) and a Linux one give one digest for one content.
    "bytes"  the file exactly as it sits on disk: the rule of every record written before 2026-09-13; a record that names no rule was written with it.
"""

import hashlib
import pathlib
import re

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,99}")
HEX40 = re.compile(r"[0-9a-f]{40}")
CHATTER = {"BEGIN", "SET", "ROLLBACK", "COMMIT"}  # what psql prints around a read-only query
FOOTER = "--- stderr"
# The definitions that are choices, not measurements; the words of the claim are the Validator's (PGDT_state/validator/headroom_claim_text_2026-10-23.md). The claim names no estimate tag.
NAMED = {
    "opening_finding_margin_pp": (
        "2",
        "percentage points",
    ),  # Lead's ruling: areas within this many points of the leader are named in the opening finding
    "opening_finding_agreed": (
        "1",
        "flag",
    ),  # the Lead's confirmation of 2026-10-22: the opening finding's rule is agreed
    "share_below_zero_rule_agreed": ("1", "flag"),  # likewise the share-below-zero rule
    "headroom_claim_id": ("headroom-indicative", None),
    "headroom_claim": (
        "Indicative headroom is a screening value from each substation's operating capacity and this project's estimated hourly net flow; it is not an "
        "engineering study and not the available capacity a utility publishes.",
        None,
    ),
}
REPO = pathlib.Path(__file__).resolve().parents[2]
CHANGELOG = REPO / "docs" / "changelog" / "estimate.md"
TAG = re.compile(r"estimate-\d+\.\d+\.\d+")
VERSION = re.compile(r"[A-Za-z0-9_.+-]{1,64}")
HASH_RULES = ("lf", "bytes")
DEFAULT_RULE = "lf"


class RecordStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def parse_values(text):
    """[(name, value, unit)] from the output of build_values.sql. Comment lines (#) and the psql chatter are skipped; any other line that is not `name|value|unit` stops
    the build (a line is never dropped quietly), and so does a repeated name or an empty value."""
    out, seen = [], set()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(
            FOOTER
        ):  # the Operator's capture footer: stderr notices and the exit code; a failed query stops the build
            tail = [x.strip() for x in lines[i + 1 :] if x.strip()]
            if not tail or tail[-1] != "rc 0":
                raise RecordStop("stop: the query output ends with a non-zero or missing exit code")
            lines = lines[:i]
            break
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#") or line in CHATTER:
            continue
        parts = line.split("|")
        if len(parts) != 3 or not NAME.fullmatch(parts[0]) or not parts[1].strip():
            raise RecordStop(
                f"stop: line {number} is not a build value (name|value|unit): {line[:80]!r}"
            )
        if parts[0] in seen:
            raise RecordStop(f"stop: the build value {parts[0]!r} appears twice")
        seen.add(parts[0])
        out.append((parts[0], parts[1].strip(), parts[2].strip() or None))
    if not out:
        raise RecordStop("stop: the values file holds no build value")
    return out


def refuse_tag_in_text(name, text):
    """A claim's words name no estimate tag: a tag in the text would claim a version the data may not be."""
    found = TAG.findall(text)
    if found:
        raise RecordStop(
            f"stop: the text of {name!r} names the estimate tag {found[0]!r}; a claim never names a version"
        )


def estimate_definitions(changelog_text):
    """The definitions derived from the changelog, never typed: the run ids the estimate is made of (area=run, sorted by area name) and the sha256 of the changelog."""
    from dt.publish import hourly_export

    ids = hourly_export.run_ids_from_changelog(changelog_text)
    ordered = ";".join(f"{a}={ids[a]}" for a in sorted(ids))
    return {
        "estimate_run_ids": (ordered, None),
        "estimate_changelog_sha256": (
            hashlib.sha256(changelog_text.encode("utf-8")).hexdigest(),
            None,
        ),
    }


def definitions(values, changelog_text=None):
    """The rows of metadata.build_definition (sans run id): the measured values, the named choices and (given the changelog) the estimate's run ids and changelog hash, sorted by name;
    a name in two sources stops, and so does a claim text that names an estimate tag."""
    named = dict(NAMED)
    if changelog_text is not None:
        named.update(estimate_definitions(changelog_text))
    clash = sorted({n for n, _, _ in values} & set(named))
    if clash:
        raise RecordStop(
            f"stop: {clash[0]!r} is a named definition of the build and must not come from the values file too"
        )
    for name in ("headroom_claim", "headroom_claim_id"):
        refuse_tag_in_text(name, named[name][0])
    rows = [{"name": n, "value": v, "unit": u} for n, v, u in values] + [
        {"name": n, "value": v, "unit": u} for n, (v, u) in sorted(named.items())
    ]
    return sorted(rows, key=lambda r: r["name"].encode("utf-8"))


def content_bytes(data, rule=DEFAULT_RULE):
    """The bytes a digest is taken over, under `rule` (HASH_RULES)."""
    if rule == "bytes":
        return data
    if rule == "lf":
        return data if b"\0" in data else data.replace(b"\r\n", b"\n")
    raise ValueError(f"unknown file hash rule {rule!r}; one of {HASH_RULES}")


def file_sha256(path, rule="bytes"):
    """The digest of the file, or None when it is missing. `bytes` (the default) is the file as it sits on disk: the tier notes are not in git, and their digest is
    the one the export manifests carry. `lf` reads CRLF as LF, so a Windows checkout and the committed blob give one value: for a file that git stores, docs/key_numbers.json."""
    p = pathlib.Path(path)
    return hashlib.sha256(content_bytes(p.read_bytes(), rule)).hexdigest() if p.is_file() else None


def champion_provenance(engine, client=None):
    """(main_sha, estimate_version) of `engine`'s champion: the git sha tag (`mlflow.source.git.commit`) of the run `models:/<engine>@champion` was logged from, and
    the registered model's name and version, `<engine>.<version>`. Read through the alias, never typed, never `git rev-parse` or the changelog (decision 0082 point 2).
    Stops when the registry has no champion or its run records no commit."""
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException

    from dt.registry import model_registry as R

    client = client or MlflowClient()
    try:
        version, run_id, _ = R.resolve(engine, client=client)
    except MlflowException as e:
        raise RecordStop(
            f"stop: models:/{engine}@{R.CHAMPION} does not resolve ({e.message}); the build records the champion's commit and version"
        ) from e
    sha = client.get_run(run_id).data.tags.get(R.GIT_TAG, "") if run_id else ""
    if not HEX40.fullmatch(sha):
        raise RecordStop(
            f"stop: the run behind models:/{engine}@{R.CHAMPION} records no full commit hash ({R.GIT_TAG})"
        )
    return sha, f"{engine}.{version}"


def export_year(manifest):
    """The fiscal year the run's hourly export records in its manifest (dt/publish/hourly_export.py); the record keeps it, and every reader of the
    build takes the year from the record. A manifest without one stops: the year is never assumed."""
    year = manifest.get("fiscal_year") if isinstance(manifest, dict) else None
    if type(year) is not int:
        raise RecordStop(f"stop: the export's manifest records no fiscal_year ({year!r})")
    return year


def info(run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256, fiscal_year):
    if type(fiscal_year) is not int:
        raise RecordStop(f"stop: the fiscal year {fiscal_year!r} is not an integer")
    if not HEX40.fullmatch(main_sha):
        raise RecordStop(f"stop: main sha {main_sha!r} is not a full 40-character hash")
    for label, sha in (("tier notes", tier_notes_sha256), ("key numbers", key_numbers_sha256)):
        if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
            raise RecordStop(f"stop: the {label} sha256 is not 64 hex characters")
    if not VERSION.fullmatch(estimate_version):
        raise RecordStop(f"stop: estimate version {estimate_version!r} is not a plain version name")
    return {
        "run_id": run_id,
        "main_sha": main_sha,
        "estimate_version": estimate_version,
        "tier_notes_sha256": tier_notes_sha256,
        "key_numbers_sha256": key_numbers_sha256,
        "fiscal_year": fiscal_year,
    }
