#!/usr/bin/env python3
"""The digest record of decision 0051, slice 2: what each merge to main built, named by content digest, kept on this host until the registry of slice 7.

    python conf/deploy/image_digests.py build --sha SHA --source URL --syft EXE --grype EXE [--run URL] [--summary FILE]
                                              [--artifacts DIR] [--glyph-cache DIR]   # the build workflow's one step
    python conf/deploy/image_digests.py show --sha SHA       # the record of one commit, as JSON
    python conf/deploy/image_digests.py pin --sha SHA        # the env-file lines that pin a stack to that commit's images by digest
    python conf/deploy/image_digests.py keep                 # every recorded digest, one per line: what no prune may remove
    python conf/deploy/image_digests.py prepare --glyphs DIR [--github-output FILE]   # the build inputs beyond the checkout; no Docker, no record folder
    python conf/deploy/image_digests.py published --sha SHA --api DIGEST --web DIGEST --engine DIGEST --out FILE [--run URL] [--summary FILE]   # the GHCR record; no record folder
    python conf/deploy/image_digests.py grype-config --out FILE [--summary FILE]   # .grype.yaml less its expired rules: what the promotion's scan reads
    python conf/deploy/image_digests.py findings [--summary FILE] grype-<image>.json ...   # the count of critical findings with a fix, per image

The GHCR record (#497; decision 0051, slice 7). The workflow's hosted `publish` job pushes the PUBLISHED images to REGISTRY, tagged by the commit, attests
their build provenance (GitHub artifact attestations) and writes `published`'s record, `image-digests.json`: the commit, and for each image its repository, its
manifest digest and the reference `<repository>@<digest>` a stack pins. It is the run's artifact `image-digests`, which a later job downloads by run id with
its own job token; `read_published` checks it. The host records below stay until the Windows staging and promotion retire (#803 and #799 slice 2).

Where. One JSON file per commit, `<sha>.json`, in the folder PGDT_IMAGE_RECORDS names: a folder of the host, outside the repository, set in the environment of the
runner that builds and of whoever reads. There is no default, so a record never lands in a guessed place. A record is written once: a second write for the same commit that
names other digests is refused, and `build` builds nothing for a commit that already has a record (build once).

What. For each image (pgdt-api, pgdt-web, pgdt-pubdb): the digest docker reports as the image ID, the repository digests it reports, the tag `<name>:<commit>` that keeps
the image named in its repository, and the commit that built it. pgdt-pubdb is built only when no recorded pgdt-pubdb was built from the same db/Dockerfile (its git blob is
recorded); otherwise the record carries that one forward, so every record names all three.

The pin. A stack names an image by digest as `<name>@sha256:<hex>` (PGDT_API_IMAGE, PGDT_WEB_IMAGE, PGDT_PUBDB_IMAGE in its env file; the compose files fall back to
`<name>:${PGDT_IMAGE_TAG}` when a pin is unset). This host's Docker keeps images in the containerd image store: an image pulled by digest has that digest as its ID (the
RELEASE.txt of grid-0.6.0 shows it for postgres and Keycloak). There a local build's ID is its manifest digest, and `<name>@<digest>` resolves in the local store while an
image of that repository holds the digest, which the `<name>:<commit>` tag guarantees. A bare image ID (`sha256:...`) is not used: it names no image, so neither a reader
nor `docker compose config` can tell which image a service runs, and slice 7 pulls `<registry>/<name>@<digest>` with the same digest. `build` checks the form on the runner
each time: the pin resolves to the same ID, and compose renders the committed `image:` lines of compose.lan.yaml to the pins (and to the tag when no pin is set).

Supply chain. The same record carries two more sections, added so that every older reader ignores them (schema 1 is unchanged; a record written before them still holds).
`provenance` says how the images were made: the commit, the workflow, its run id, attempt and URL, the runner, the base images each Dockerfile names (each pinned by
digest: `build` refuses a FROM that is not) and the sha256 of each lock file as committed. The host build is not attested; the GHCR images are (above).
`supply_chain` holds, for each image of the record, an SPDX JSON
SBOM made by syft from `docker save` of the image and grype's findings for that SBOM, both in the folder `<commit>/` beside `<commit>.json` (a subfolder, so `read_all`
never takes them for records), each named with its sha256, and the counts by severity, all and with a fix available. syft and grype are release binaries the workflow
fetches at an exact version and checks against a pinned sha256. grype reads the accepted risks of `.grype.yaml` (#1317), whose sha256 the section's `tools` carries.

Main's build reports only, so a new advisory never reddens main. The release gate is the promotion (#1414): promote.yml's plan verifies each GHCR digest's build
provenance, then scans it again with `grype-config`'s file and refuses a critical finding with a fix, before the approval. That file is `.grype.yaml` without the rules
whose `accepted until` date has passed, so an expired acceptance stops ignoring by itself at the next promotion; a rule without a date is refused. `findings` prints
the count of critical findings with a fix per image, in the promotion's summary and in the publish job's, whose scans read the same file and only report.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NL = chr(10)

SCHEMA = 1
ENV_NAME = "PGDT_IMAGE_RECORDS"
NAMES = ("pgdt-api", "pgdt-web", "pgdt-pubdb")
PIN_VARS = {"pgdt-api": "PGDT_API_IMAGE", "pgdt-web": "PGDT_WEB_IMAGE", "pgdt-pubdb": "PGDT_PUBDB_IMAGE"}
LABEL_REVISION = "org.opencontainers.image.revision"
LABEL_SOURCE = "org.opencontainers.image.source"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
LAN_COMPOSE = ROOT / "conf" / "gateway" / "compose.lan.yaml"
NO_PIN = ("the local image store does not resolve a pin by digest ({ref}): the stacks would not find the image. Docker's containerd image store is needed "
          "(Docker Desktop: Settings > General > Use containerd for pulling and storing images)")

# supply chain: the lock files whose committed bytes the provenance hashes, the SBOM format, grype's severities (most severe first) and the thresholds
LOCK_FILES = ("requirements_lock.txt", "dbt/uv.lock", "web/package-lock.json")
SBOM_FORMAT = "spdx-json"
SEVERITIES = ("critical", "high", "medium", "low", "negligible", "unknown")
ACCEPTED = re.compile(r"accepted until (\d{4}-\d{2}-\d{2}) \(#\d+\): .+")   # an ignore rule's reason in .grype.yaml (tests/unit/test_grype_accepted_risks.py)
BY_DIGEST = re.compile(r"\S+@sha256:[0-9a-f]{64}")
# the runner's own variables (GitHub sets them in every job); read into the provenance, never a value of a person
RUN_VARS = {"workflow": "GITHUB_WORKFLOW_REF", "run_id": "GITHUB_RUN_ID", "run_attempt": "GITHUB_RUN_ATTEMPT", "event": "GITHUB_EVENT_NAME"}
RUNNER_VARS = {"name": "RUNNER_NAME", "os": "RUNNER_OS", "arch": "RUNNER_ARCH"}
# the GHCR record: the registry namespace (lower case, as GHCR requires; the workflow's REGISTRY), the images pushed, the run artifact and its one file
REGISTRY = "ghcr.io/zetrach-solution"
PUBLISHED = {"pgdt-api": "api", "pgdt-web": "web", "pgdt-substation-load": "engine"}   # image -> `published` flag; the engine's digest is what dt/registry/model_registry.py `register` takes
PUBLISHED_ARTIFACT = "image-digests"
PUBLISHED_FILE = "image-digests.json"


class RecordError(Exception):
    """A record that is missing, unreadable or inconsistent, or a build whose result cannot be recorded. Nothing is written when one is raised."""


def log(msg):
    print(f"[images] {msg}", flush=True)


# ---- the record: where, read, write (no docker) -----------------------------------------------------------------------------------------------------------------------------

def inside_repository(path) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(ROOT)]) == os.path.realpath(ROOT)
    except ValueError:                      # another drive on Windows: not inside
        return False


def records_dir(environ=None) -> pathlib.Path:
    """The folder PGDT_IMAGE_RECORDS names. Unset, or inside the repository, is refused: a record is host state, never a file git could add."""
    folder = (os.environ if environ is None else environ).get(ENV_NAME, "")
    if not folder:
        raise RecordError(f"{ENV_NAME} is not set: name the host folder that holds the image records (outside the repository) in this account's environment")
    if inside_repository(folder):
        raise RecordError(f"{ENV_NAME} is inside the repository: the records are host state and stay outside it")
    return pathlib.Path(folder)


def record_path(folder, sha) -> pathlib.Path:
    if not COMMIT.fullmatch(sha or ""):
        raise RecordError(f"{sha!r} is not a full 40-character commit")
    return pathlib.Path(folder) / f"{sha}.json"


def pin(name, digest) -> str:
    return f"{name}@{digest}"


def problems(rec) -> list[str]:
    """What is wrong with a record; empty when nothing is."""
    if not isinstance(rec, dict):
        return ["the record is not a JSON object"]
    out = []
    if rec.get("schema") != SCHEMA:
        out.append(f"schema is not {SCHEMA}")
    if not COMMIT.fullmatch(str(rec.get("commit", ""))):
        out.append("commit is not a full 40-character commit")
    images = rec.get("images")
    if not isinstance(images, dict):
        return out + ["images is not an object"]
    for name in NAMES:
        e = images.get(name)
        if not isinstance(e, dict):
            out.append(f"{name} is not recorded")
            continue
        if not DIGEST.fullmatch(str(e.get("digest", ""))):
            out.append(f"{name}: digest is not sha256:<64 hex>")
        if not COMMIT.fullmatch(str(e.get("built_by", ""))):
            out.append(f"{name}: built_by is not a full commit")
        elif e.get("tag") != f"{name}:{e['built_by']}":
            out.append(f"{name}: tag is not {name}:<the commit that built it>")
        if name == "pgdt-pubdb" and not COMMIT.fullmatch(str(e.get("dockerfile_blob", ""))):
            out.append("pgdt-pubdb: dockerfile_blob is not the git blob of db/Dockerfile")
    unknown = sorted(set(images) - set(NAMES))
    if unknown:
        out.append(f"images this repository does not build: {unknown}")
    if "provenance" in rec:
        out += provenance_problems(rec["provenance"], rec.get("commit"))
    if "supply_chain" in rec:
        out += supply_chain_problems(rec["supply_chain"], rec.get("commit"))
    return out


def provenance_problems(prov, commit) -> list[str]:
    """What is wrong with a record's provenance section (absent from records written before it existed, which still hold)."""
    if not isinstance(prov, dict):
        return ["provenance is not an object"]
    out = []
    if prov.get("commit") != commit:
        out.append("provenance: commit is not the record's commit")
    if not isinstance(prov.get("runner"), dict):
        out.append("provenance: runner is not an object")
    bases = prov.get("base_images")
    if not isinstance(bases, dict) or set(bases) != set(NAMES):
        out.append("provenance: base_images does not name each image")
    else:
        for name, refs in bases.items():
            if not isinstance(refs, list) or not all(BY_DIGEST.fullmatch(str(r)) for r in refs):
                out.append(f"provenance: base images of {name} are not references by digest")
    locks = prov.get("lock_files")
    if not isinstance(locks, dict) or set(locks) != set(LOCK_FILES) or not all(DIGEST.fullmatch(str(v)) for v in locks.values()):
        out.append("provenance: lock_files is not the sha256 of each lock file")
    return out


def _file_problems(what, entry, commit) -> list[str]:
    if "error" in entry:
        return [] if isinstance(entry["error"], str) and entry["error"] else [f"{what}: error is empty"]
    out = []
    if not str(entry.get("file", "")).startswith(f"{commit}/"):
        out.append(f"{what}: file is not in the folder {str(commit)[:10]}.../")
    if not DIGEST.fullmatch(str(entry.get("sha256", ""))):
        out.append(f"{what}: sha256 is not sha256:<64 hex>")
    return out


def supply_chain_problems(sc, commit) -> list[str]:
    """What is wrong with a record's supply_chain section: an SBOM and a scan for each image, each either made (its file, sha256 and counts) or an error."""
    if not isinstance(sc, dict) or not isinstance(sc.get("images"), dict):
        return ["supply_chain: images is not an object"]
    out = []
    if set(sc["images"]) != set(NAMES):
        out.append("supply_chain: images does not name each image")
    for name, e in sc["images"].items():
        if not isinstance(e, dict) or not isinstance(e.get("sbom"), dict) or not isinstance(e.get("scan"), dict):
            out.append(f"supply_chain: {name} has no sbom and scan")
            continue
        out += _file_problems(f"supply_chain: {name} sbom", e["sbom"], commit)
        out += _file_problems(f"supply_chain: {name} scan", e["scan"], commit)
        if "error" not in e["scan"]:
            for key in ("counts", "fixable"):
                got = e["scan"].get(key)
                if not isinstance(got, dict) or set(got) != set(SEVERITIES) or not all(isinstance(v, int) and v >= 0 for v in got.values()):
                    out.append(f"supply_chain: {name} scan {key} is not a count per severity")
    return out


def _load(path) -> dict:
    try:
        rec = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecordError(f"{pathlib.Path(path).name} cannot be read: {e}") from None
    bad = problems(rec)
    if bad:
        raise RecordError(f"{pathlib.Path(path).name}: " + "; ".join(bad))
    return rec


def read(folder, sha) -> dict | None:
    """The record of one commit, or None when there is none. A record that exists and does not hold is an error, never None."""
    path = record_path(folder, sha)
    if not path.exists():
        return None
    rec = _load(path)
    if rec["commit"] != sha:
        raise RecordError(f"{path.name} records the commit {rec['commit'][:10]}, not {sha[:10]}")
    return rec


def read_all(folder) -> list[dict]:
    """Every record of the folder, oldest first (by built_at). One that does not hold stops the read: a reader that skipped it could remove what it names."""
    folder = pathlib.Path(folder)
    if not folder.is_dir():
        return []
    recs = [_load(p) for p in sorted(folder.glob("*.json"))]
    return sorted(recs, key=lambda r: str(r.get("built_at", "")))


def write(folder, rec) -> pathlib.Path:
    """Write the record of its commit, once. The same digests again is a no-op; other digests for a recorded commit are refused. The file appears whole or not at all."""
    bad = problems(rec)
    if bad:
        raise RecordError("the record does not hold: " + "; ".join(bad))
    path = record_path(folder, rec["commit"])
    old = read(folder, rec["commit"])
    if old is not None:
        if {n: e["digest"] for n, e in old["images"].items()} == {n: e["digest"] for n, e in rec["images"].items()}:
            return path
        raise RecordError(f"{path.name} already records other digests for this commit: a record is written once (build once)")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps(rec, indent=1, sort_keys=True) + NL).encode("utf-8"))
    os.replace(tmp, path)
    return path


def carried_pubdb(records, blob) -> dict | None:
    """The newest recorded pgdt-pubdb built from this db/Dockerfile blob, as its own record names it (so a carried entry is never carried from a carried one)."""
    for rec in reversed(records):
        e = rec["images"]["pgdt-pubdb"]
        if e.get("dockerfile_blob") == blob and e["built_by"] == rec["commit"]:
            return dict(e)
    return None


def pin_lines(rec) -> list[str]:
    return [f"{PIN_VARS[n]}={pin(n, rec['images'][n]['digest'])}" for n in NAMES]


def kept_digests(folder) -> set[str]:
    """Every digest any record names. Raises when a record cannot be read: then nothing may be removed."""
    return {e["digest"] for rec in read_all(folder) for e in rec["images"].values()}


def may_remove(image, folder=None) -> bool:
    """Whether a prune may remove this image (an ID, `sha256:...`, or a reference `<name>@sha256:...`). Fails closed: no record folder, a record that cannot be read or a
    value that names no digest all answer False."""
    m = DIGEST.search(str(image))
    if not m:
        return False
    try:
        return m.group(0) not in kept_digests(folder if folder is not None else records_dir())
    except (RecordError, OSError):
        return False


def summary(rec, already=False) -> str:
    head = f"### Images of {rec['commit'][:10]}" + (": recorded by an earlier run, built once and not again" if already else "")
    lines = [head, "", "| image | digest | pin for an env file | built by |", "|---|---|---|---|"]
    for name in NAMES:
        e = rec["images"][name]
        by = "this commit" if e["built_by"] == rec["commit"] else f"{e['built_by'][:10]} (db/Dockerfile unchanged since)"
        lines.append(f"| {name} | `{e['digest']}` | `{PIN_VARS[name]}={pin(name, e['digest'])}` | {by} |")
    lines += ["", f"The record is `{rec['commit']}.json` in the host folder `${ENV_NAME}`. "
              f"`python conf/deploy/image_digests.py pin --sha {rec['commit']}` prints the env-file lines.", ""]
    sc = rec.get("supply_chain")
    if not sc:
        lines += ["This record was written before the SBOM and the scan existed: it has neither.", ""]
        return NL.join(lines)
    lines += ["#### SBOM and vulnerability scan", "",
              "| image | SBOM (SPDX JSON) | critical | high | medium | low | fix available: critical | fix available: high |",
              "|---|---|---|---|---|---|---|---|"]
    for name in NAMES:
        e = sc["images"][name]
        sbom = f"error: {e['sbom']['error']}" if "error" in e["sbom"] else f"`{e['sbom']['file']}`"
        if "error" in e["scan"]:
            lines.append(f"| {name} | {sbom} | scan error: {e['scan']['error']} | | | | | |")
        else:
            c, f = e["scan"]["counts"], e["scan"]["fixable"]
            lines.append(f"| {name} | {sbom} | {c['critical']} | {c['high']} | {c['medium']} | {c['low']} | {f['critical']} | {f['high']} |")
    lines += ["", "Report only: the release gate is the promotion's scan of the GHCR digests (a critical finding with a fix refuses it; #1414)."]
    lines += [f"The SBOMs and the findings are in the folder `{rec['commit']}/` beside the record, and in the run's artifact.", ""]
    return NL.join(lines)


# ---- the GHCR record: what the hosted job pushed, read by a later job from the run's artifact (no docker, no record folder) ---------------------------------------------

def published_problems(rec) -> list[str]:
    """What is wrong with a GHCR record; empty when nothing is."""
    if not isinstance(rec, dict):
        return ["the record is not a JSON object"]
    out = [] if rec.get("schema") == SCHEMA else [f"schema is not {SCHEMA}"]
    if not COMMIT.fullmatch(str(rec.get("commit", ""))):
        out.append("commit is not a full 40-character commit")
    images = rec.get("images")
    if not isinstance(images, dict) or set(images) != set(PUBLISHED):
        return out + [f"images does not name exactly {list(PUBLISHED)}"]
    for name in PUBLISHED:
        e = images[name]
        if not isinstance(e, dict) or e.get("image") != f"{REGISTRY}/{name}":
            out.append(f"{name}: image is not {REGISTRY}/{name}")
        elif not DIGEST.fullmatch(str(e.get("digest", ""))):
            out.append(f"{name}: digest is not sha256:<64 hex>")
        elif e.get("ref") != f"{e['image']}@{e['digest']}":
            out.append(f"{name}: ref is not <image>@<digest>")
    return out


def published_record(sha, digests, run_url="") -> dict:
    """The GHCR record of one commit from the digests build-push-action reported (name -> sha256:...). Refused when it does not hold."""
    rec = {"schema": SCHEMA, "commit": sha, "run": run_url,
           "images": {n: {"image": f"{REGISTRY}/{n}", "digest": digests.get(n, ""), "ref": f"{REGISTRY}/{n}@{digests.get(n, '')}"} for n in PUBLISHED}}
    bad = published_problems(rec)
    if bad:
        raise RecordError("the GHCR record does not hold: " + "; ".join(bad))
    return rec


def read_published(path, sha) -> dict:
    """The GHCR record a later job downloaded, checked, and checked to be this commit's: a deploy never takes the digests of another commit."""
    try:
        rec = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecordError(f"{pathlib.Path(path).name} cannot be read: {e}") from None
    bad = published_problems(rec)
    if bad:
        raise RecordError(f"{pathlib.Path(path).name}: " + "; ".join(bad))
    if rec["commit"] != sha:
        raise RecordError(f"{pathlib.Path(path).name} records the commit {rec['commit'][:10]}, not {str(sha)[:10]}")
    return rec


def published_summary(rec) -> str:
    lines = [f"### Published to GHCR: {rec['commit'][:10]}", "", "| image | digest | reference |", "|---|---|---|"]
    lines += [f"| {n} | `{e['digest']}` | `{e['ref']}` |" for n, e in rec["images"].items()]
    lines += ["", f"The record is `{PUBLISHED_FILE}` in this run's artifact `{PUBLISHED_ARTIFACT}`. "
              f"`gh attestation verify oci://<reference> --repo <this repository>` checks an image's build provenance.", ""]
    return NL.join(lines)


def grype_config(source=None, today=None) -> tuple[dict, list[str]]:
    """`.grype.yaml` as grype reads it at a promotion: (config, the dropped rules). A rule whose `accepted until` date has passed is dropped; one without a date
    is refused. today: the date in Japan, as tests/unit/test_grype_accepted_risks.py judges it."""
    doc = yaml.safe_load(pathlib.Path(source or ROOT / ".grype.yaml").read_text(encoding="utf-8")) or {}
    today = today or dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    kept, dropped = [], []
    for rule in doc.get("ignore") or []:
        m = ACCEPTED.fullmatch(str(rule.get("reason", "")))
        if not m:
            raise RecordError(f"the .grype.yaml rule {rule.get('vulnerability')} has no reason `accepted until YYYY-MM-DD (#NNNN): <why>`")
        (kept if dt.date.fromisoformat(m.group(1)) >= today else dropped).append(rule)
    return {**doc, "ignore": kept}, [f"{r['vulnerability']} {(r.get('package') or {}).get('name')} ({r['reason']})" for r in dropped]


def findings_summary(paths) -> str:
    """The count of critical (and high) findings with a fix, per image, from grype's JSON files named `grype-<image>.json`: the promotion's gate and the publish
    job's report. A file that is missing or unreadable is a scan that did not finish, named as such and never counted as zero."""
    lines = ["### Critical findings with a fix, per image", "", "| image | critical with a fix | high with a fix |", "|---|---|---|"]
    for path in map(pathlib.Path, paths):
        name = path.stem.removeprefix("grype-")
        try:
            f = findings(json.loads(path.read_text(encoding="utf-8")))["fixable"]
        except (OSError, ValueError) as e:
            lines.append(f"| {name} | no findings: the scan did not finish ({type(e).__name__}) | |")
            continue
        lines.append(f"| {name} | {f['critical']} | {f['high']} |")
    return NL.join(lines + ["", ""])


# ---- docker and git (injected in tests) --------------------------------------------------------------------------------------------------------------------------------------

def _run(cmd, env=None):
    full = dict(os.environ, MSYS_NO_PATHCONV="1", **(env or {}))
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", env=full)


class Docker:
    """The few docker calls the record needs. `run` returns an object with returncode and stdout, as subprocess.run does."""

    def __init__(self, run=None):
        self.run = run or _run

    def inspect(self, ref) -> dict | None:
        r = self.run(["docker", "image", "inspect", ref])
        if r.returncode != 0:
            return None
        got = json.loads(r.stdout)
        return got[0] if got else None

    def image_id(self, ref) -> str | None:
        info = self.inspect(ref)
        return info.get("Id") if info else None

    def compose_images(self, compose_file, env) -> list[str]:
        r = self.run(["docker", "compose", "-p", "pgdt_image_probe", "-f", compose_file, "config", "--images"], env=env)
        if r.returncode != 0:
            raise RecordError(f"docker compose could not render the image lines of compose.lan.yaml: {(r.stderr or r.stdout).strip()[:300]}")
        return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def git(*args) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout.strip()


def git_blob(sha, path) -> bytes:
    """A file's bytes as committed at `sha`: what a hash of it means does not depend on how the checkout ends its lines."""
    return subprocess.run(["git", "-C", str(ROOT), "cat-file", "blob", f"{sha}:{path}"], check=True, capture_output=True).stdout


def sha256_file(path) -> str:
    with open(path, "rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


class Scanner:
    """syft and grype: the two release binaries the workflow fetched at an exact version and checked against a pinned sha256. Neither sends the image anywhere;
    grype downloads its vulnerability database (checked by grype against the database listing's checksum) into GRYPE_DB_CACHE_DIR when it is older than allowed."""

    def __init__(self, syft, grype, run=None):
        self.syft, self.grype, self.config = str(syft), str(grype), ROOT / ".grype.yaml"   # the config from the checkout, whatever the working directory
        self.run = run or _run

    def _version(self, exe) -> str:
        r = self.run([exe, "version", "-o", "json"])
        try:
            return str(json.loads(r.stdout).get("version", "")) if r.returncode == 0 else ""
        except ValueError:
            return ""

    def tools(self) -> dict:
        """The version each binary reports and its sha256. A binary that is not there stops the run before anything is built."""
        for exe in (self.syft, self.grype, self.config):
            if not pathlib.Path(exe).is_file():
                raise RecordError(f"{exe} is not there: the workflow's fetch step puts syft and grype in the runner's tool cache; .grype.yaml is the checkout's")
        return {**{name: {"version": self._version(exe), "sha256": sha256_file(exe)} for name, exe in (("syft", self.syft), ("grype", self.grype))},
                "grype_config": {"file": self.config.name, "sha256": sha256_file(self.config)}}

    def sbom(self, name, digest, tag, out):
        """An SPDX JSON SBOM of the image, from `docker save` of its tag (checked to name the digest first) read by syft as an archive: syft needs no daemon access."""
        with tempfile.TemporaryDirectory(prefix="pgdt-sbom-") as d:
            tar = pathlib.Path(d) / "image.tar"
            r = self.run(["docker", "save", "-o", tar, tag])
            if r.returncode != 0:
                raise RecordError(f"docker save {tag}: {(r.stderr or r.stdout).strip()[:300]}")
            r = self.run([self.syft, "scan", "--from", "docker-archive", tar, "--source-name", name, "--source-version", digest, "-q", "-o", f"{SBOM_FORMAT}={out}"])
            if r.returncode != 0:
                raise RecordError(f"syft: {(r.stderr or r.stdout).strip()[:300]}")

    def scan(self, sbom, out):
        r = self.run([self.grype, f"sbom:{sbom}", "-c", self.config, "-q", "-o", "json", "--file", out])
        if r.returncode != 0:
            raise RecordError(f"grype: {(r.stderr or r.stdout).strip()[:300]}")


# ---- provenance and the supply chain section (no docker: files, git and the scanner are injected in tests) -------------------------------------------------------------------

def base_images(text, path="Dockerfile") -> list[str]:
    """The images a Dockerfile's FROM lines name, with the global ARG defaults substituted, stage names and `scratch` left out. Each must be pinned by digest: a tag can
    move, so a base image named by tag alone cannot be named in the provenance, and the build is refused."""
    args, stages, refs, seen_from = {}, set(), set(), False
    for raw in text.splitlines():
        parts = raw.strip().split(None, 1)
        if not parts or parts[0].startswith("#"):
            continue
        kw, rest = parts[0].upper(), (parts[1] if len(parts) > 1 else "")
        if kw == "ARG" and not seen_from and "=" in (rest.split() or [""])[0]:
            key, value = rest.split()[0].split("=", 1)
            args[key] = value.strip("'\"")
        elif kw == "FROM":
            seen_from = True
            toks = [t for t in rest.split() if not t.startswith("--")]
            image = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: args.get(m.group(1) or m.group(2), m.group(0)), toks[0])
            if image.lower() not in stages and image != "scratch":
                if not BY_DIGEST.fullmatch(image):
                    raise RecordError(f"{path}: the base image {image} is not pinned by digest (<name>@sha256:<64 hex>)")
                refs.add(image)
            if len(toks) >= 3 and toks[1].upper() == "AS":
                stages.add(toks[2].lower())
    return sorted(refs)


def syntax_directive(text) -> str:
    """The BuildKit frontend a `# syntax=` parser directive names, or ''. It is an image too, so the provenance records it."""
    for raw in text.splitlines():
        m = re.fullmatch(r"#\s*syntax\s*=\s*(\S+)\s*", raw.strip(), re.I)
        if m:
            return m.group(1)
        if not raw.strip().startswith("#"):
            break
    return ""


def provenance(sha, run_url, dockerfiles, environ=None) -> dict:
    """How this commit's images were made, from the runner's own variables and the committed files: the facts an attestation would sign, kept in the record."""
    env = os.environ if environ is None else environ
    bases, frontends = {}, {}
    for name, path in dockerfiles.items():
        text = git_blob(sha, path).decode("utf-8")
        bases[name] = base_images(text, path)
        if syntax_directive(text):
            frontends[name] = syntax_directive(text)
    return {"commit": sha, "run_url": run_url, **{k: env.get(v, "") for k, v in RUN_VARS.items()},
            "runner": {k: env.get(v, "") for k, v in RUNNER_VARS.items()}, "base_images": bases, "frontends": frontends,
            "lock_files": {p: "sha256:" + hashlib.sha256(git_blob(sha, p)).hexdigest() for p in LOCK_FILES}}


def findings(doc) -> dict:
    """Counts by severity of grype's JSON `matches`, all and with a fix available, once per package and vulnerability; an accepted risk is in `ignoredMatches`."""
    counts, fixable, seen = dict.fromkeys(SEVERITIES, 0), dict.fromkeys(SEVERITIES, 0), set()
    for m in doc.get("matches") or []:
        v, a = m.get("vulnerability") or {}, m.get("artifact") or {}
        key = (v.get("id"), a.get("name"), a.get("version"), a.get("type"))
        if key in seen:
            continue
        seen.add(key)
        sev = str(v.get("severity") or "unknown").lower()
        sev = sev if sev in counts else "unknown"
        counts[sev] += 1
        if (v.get("fix") or {}).get("state") == "fixed":
            fixable[sev] += 1
    db = (doc.get("descriptor") or {}).get("db") or {}
    status = db.get("status") if isinstance(db.get("status"), dict) else db
    return {"counts": counts, "fixable": fixable, "db_built": str(status.get("built", "")), "db_schema": str(status.get("schemaVersion", ""))}


def supply_chain(folder, sha, images, scanner, docker, tools) -> dict:
    """The SBOM and the scan of each image, written into `<folder>/<sha>/`. A part that cannot be made is recorded as an error, never skipped.
    The image is saved by its tag `<name>:<commit>` after a check that the tag still names the recorded digest."""
    out_dir = pathlib.Path(folder) / sha
    out_dir.mkdir(parents=True, exist_ok=True)
    section = {"tools": tools, "sbom_format": SBOM_FORMAT, "images": {}}
    for name in NAMES:
        e = images[name]
        sbom_rel, scan_rel = f"{sha}/{name}.spdx.json", f"{sha}/{name}.grype.json"
        entry = {}
        tmp = out_dir / f"{name}.spdx.json.tmp"
        try:
            if docker.image_id(e["tag"]) != e["digest"]:
                raise RecordError(f"{e['tag']} does not name {e['digest'][:19]} in the local image store")
            scanner.sbom(name, e["digest"], e["tag"], tmp)
            os.replace(tmp, out_dir / f"{name}.spdx.json")
            entry["sbom"] = {"file": sbom_rel, "sha256": sha256_file(out_dir / f"{name}.spdx.json")}
        except (RecordError, OSError) as err:
            tmp.unlink(missing_ok=True)
            entry["sbom"] = {"error": str(err) or type(err).__name__}
        if "error" in entry["sbom"]:
            entry["scan"] = {"error": "no SBOM to scan"}
        else:
            tmp = out_dir / f"{name}.grype.json.tmp"
            try:
                scanner.scan(out_dir / f"{name}.spdx.json", tmp)
                os.replace(tmp, out_dir / f"{name}.grype.json")
                doc = json.loads((out_dir / f"{name}.grype.json").read_text(encoding="utf-8"))
                entry["scan"] = {"file": scan_rel, "sha256": sha256_file(out_dir / f"{name}.grype.json"), **findings(doc)}
            except (RecordError, OSError, ValueError) as err:
                tmp.unlink(missing_ok=True)
                entry["scan"] = {"error": str(err) or type(err).__name__}
        section["images"][name] = entry
        for part in ("sbom", "scan"):
            if "error" in entry[part]:
                log(f"{name}: the {part} could not be made: {entry[part]['error']}")
    return section


def export(folder, rec, dest) -> pathlib.Path:
    """A copy of the record and of its SBOMs and findings in `dest`, for the run's artifact; the host folder stays the record of truth."""
    dest = pathlib.Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(record_path(folder, rec["commit"]), dest / f"{rec['commit']}.json")
    files = pathlib.Path(folder) / rec["commit"]
    if files.is_dir():
        shutil.copytree(files, dest / rec["commit"], dirs_exist_ok=True)
    return dest


def build_bundle():
    """conf/deploy/build_bundle.py, which holds what the images are built from (OWN_IMAGES), the glyph folder and the dataset definitions cut."""
    spec = importlib.util.spec_from_file_location("build_bundle", HERE / "build_bundle.py")
    if spec is None or spec.loader is None:
        raise RecordError("conf/deploy/build_bundle.py cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def find_uv() -> str:
    """uv on PATH, or where a per-user or machine-wide install puts it (orchestration/setup_pgdt_env.ps1 looks in the same places)."""
    found = shutil.which("uv")
    if found:
        return found
    places = [pathlib.Path(os.environ.get("LOCALAPPDATA", "~")) / "Microsoft" / "WinGet" / "Links" / "uv.exe",
              pathlib.Path.home() / ".local" / "bin" / "uv.exe", pathlib.Path(os.environ.get("ProgramFiles", "~")) / "uv" / "uv.exe"]
    for p in places:
        if p.is_file():
            return str(p)
    raise RecordError("uv was not found for this account: the dataset definitions are cut with dbt's own locked environment (dbt/uv.lock)")


def ensure_dbt():
    """dbt/.venv from dbt/uv.lock, which a fresh checkout does not have (it is ignored by git)."""
    folder = ROOT / "dbt"
    if any((folder / ".venv" / p).is_file() for p in ("Scripts/dbt.exe", "bin/dbt")):
        return
    log("$ uv sync --frozen   (in dbt/: dbt's own locked environment)")
    subprocess.run([find_uv(), "sync", "--frozen"], check=True, cwd=folder)


def prepare_inputs(glyphs, bb=None) -> dict:
    """What `docker build` needs beyond the checkout, in this order: dbt's environment when missing, the dataset definitions the pgdt-api image copies
    (build_bundle.DATASETS) and the glyph folder pgdt-web takes as the build context `glyphs` (made once, or reused). No Docker and no record folder:
    `build` and a hosted runner (`prepare`) make them with this one function. A step that fails raises RecordError naming the step."""
    bb = bb or build_bundle()
    steps = (("dbt's environment", ensure_dbt), ("the dataset definitions", bb.dataset_definitions), ("the glyph folder", lambda: bb.glyph_folder(glyphs)))
    made = {}
    for what, step in steps:
        try:
            made[what] = step()
        except subprocess.CalledProcessError as e:
            raise RecordError(f"{what} could not be made: {e}") from e
        except SystemExit as e:                                                  # build_bundle's die(): its own message is on stderr already
            raise RecordError(f"{what} could not be made (build_bundle stopped with exit {e.code})") from e
    return {"datasets": bb.DATASETS, "glyphs": pathlib.Path(made["the glyph folder"]).resolve()}


# ---- the build workflow's step -----------------------------------------------------------------------------------------------------------------------------------------------

def entry_from_inspect(name, sha, info) -> dict:
    """The record entry of an image just built, from what `docker image inspect` reports. The revision label must name this commit."""
    if not info:
        raise RecordError(f"{name}:{sha} is not in the local image store after its build")
    labels = (info.get("Config") or {}).get("Labels") or {}
    if labels.get(LABEL_REVISION) != sha:
        raise RecordError(f"{name}:{sha} carries {LABEL_REVISION}={labels.get(LABEL_REVISION)!r}, not this commit")
    digest = str(info.get("Id", ""))
    if not DIGEST.fullmatch(digest):
        raise RecordError(f"{name}:{sha} has the ID {digest!r}, which is not sha256:<64 hex>")
    return {"digest": digest, "tag": f"{name}:{sha}", "repo_digests": sorted(info.get("RepoDigests") or []), "built_by": sha}


def check_pin(docker, name, digest):
    ref = pin(name, digest)
    if docker.image_id(ref) != digest:
        raise RecordError(NO_PIN.format(ref=ref))


def check_compose_renders(docker, images, tag):
    """compose.lan.yaml's own `image:` lines, rendered by docker compose: the pins when they are set, the tag when they are empty."""
    lan = yaml.safe_load(LAN_COMPOSE.read_text(encoding="utf-8"))
    probe = {"services": {s: {"image": lan["services"][s]["image"]} for s in ("api", "caddy")}}
    pins = {n: pin(n, images[n]["digest"]) for n in ("pgdt-api", "pgdt-web")}
    cases = [({PIN_VARS[n]: p for n, p in pins.items()}, sorted(pins.values())),
             ({PIN_VARS[n]: "" for n in pins}, sorted(f"{n}:{tag}" for n in pins))]
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "compose.yaml"
        f.write_text(yaml.safe_dump(probe), encoding="utf-8")
        for env, want in cases:
            got = sorted(i.removeprefix("docker.io/library/") for i in docker.compose_images(f, {**env, "PGDT_IMAGE_TAG": tag}))
            if got != want:
                raise RecordError(f"compose.lan.yaml renders {got}, not {want}: the pin form does not hold")


def build(sha, source, run_url, folder, glyph_cache=None, docker=None, bb=None, *, scanner, environ=None) -> tuple[dict, bool]:
    """Build pgdt-api and pgdt-web of this checkout once (and pgdt-pubdb when its Dockerfile has no recorded image), check the pins, make the SBOMs and the scans,
    write the record with its provenance. Returns (record, already): already is True when the commit had a record and nothing was built or scanned."""
    docker = docker or Docker()
    if not COMMIT.fullmatch(sha or ""):
        raise RecordError(f"{sha!r} is not a full 40-character commit")
    head = git("rev-parse", "HEAD")
    if head != sha:
        raise RecordError(f"this checkout is {head[:10]}, not {sha[:10]}")
    rec = read(folder, sha)
    if rec is not None:
        for name, e in rec["images"].items():
            if docker.image_id(pin(name, e["digest"])) != e["digest"]:
                raise RecordError(f"{name} of the record of {sha[:10]} is gone from the local image store: something removed a recorded image (no prune may: `image_digests.py keep`)")
        log(f"{sha[:10]} is recorded already: built once, not again")
        return rec, True
    blob = git("rev-parse", f"{sha}:db/Dockerfile")
    carried = carried_pubdb(read_all(folder), blob)
    if carried and docker.image_id(pin("pgdt-pubdb", carried["digest"])) != carried["digest"]:
        log(f"the recorded pgdt-pubdb of {carried['built_by'][:10]} is gone from the local image store: building it again")
        carried = None
    bb = bb or build_bundle()
    prov = provenance(sha, run_url, {n: bb.OWN_IMAGES[n][0] for n in NAMES}, environ)      # before any build: a base image named by tag stops it here
    tools = scanner.tools()                                                                   # and so does a scanner that is not there
    # build_bundle's own default (Zetrach-Solution/power-grid-dt-history#1864): the glyph cache under PGDT_RELEASE_DIR
    glyphs = prepare_inputs(glyph_cache or f"{bb.release_dir()}/_cache/glyphs", bb)["glyphs"]
    names = ["pgdt-api", "pgdt-web"] + ([] if carried else ["pgdt-pubdb"])
    bb.build_images(sha, glyphs, names=names, labels={LABEL_REVISION: sha, LABEL_SOURCE: source})
    images = {}
    for name in names:
        entry = entry_from_inspect(name, sha, docker.inspect(f"{name}:{sha}"))
        check_pin(docker, name, entry["digest"])
        if name == "pgdt-pubdb":
            entry["dockerfile_blob"] = blob
        images[name] = entry
    if carried:
        images["pgdt-pubdb"] = carried
        log(f"pgdt-pubdb: db/Dockerfile is the one {carried['built_by'][:10]} built from; its image is carried, not built")
    check_compose_renders(docker, images, sha)
    sc = supply_chain(folder, sha, images, scanner, docker, tools)
    rec = {"schema": SCHEMA, "commit": sha, "source": source, "run": run_url, "images": images,
           "built_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "provenance": prov, "supply_chain": sc}
    path = write(folder, rec)
    log(f"recorded {path.name}: " + ", ".join(f"{n} {images[n]['digest'][:19]}" for n in NAMES))
    return rec, False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split(NL)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sha", required=True)
    b.add_argument("--source", required=True, help="the repository URL, for org.opencontainers.image.source")
    b.add_argument("--run", default="", help="the workflow run's URL, kept in the record")
    b.add_argument("--summary", default="", help="a file the summary table is appended to (the job summary)")
    b.add_argument("--syft", required=True, help="the syft binary the workflow fetched and checked")
    b.add_argument("--grype", required=True, help="the grype binary the workflow fetched and checked")
    b.add_argument("--artifacts", default="", help="a folder the record, its SBOMs and its findings are copied to, for the run's artifact")
    b.add_argument("--glyph-cache", default="")
    for name in ("show", "pin"):
        sub.add_parser(name).add_argument("--sha", required=True)
    sub.add_parser("keep")
    p = sub.add_parser("prepare")
    p.add_argument("--glyphs", required=True, help="the folder the glyph files are made in, or reused from")
    p.add_argument("--github-output", default="", help="a file the two lines are appended to ($GITHUB_OUTPUT)")
    g = sub.add_parser("published")
    g.add_argument("--sha", required=True)
    for name, flag in PUBLISHED.items():
        g.add_argument(f"--{flag}", required=True, help=f"the manifest digest build-push-action reported for {name}")
    g.add_argument("--out", required=True, help=f"the file the record is written to ({PUBLISHED_FILE}, uploaded as the artifact {PUBLISHED_ARTIFACT})")
    g.add_argument("--run", default="", help="the workflow run's URL, kept in the record")
    g.add_argument("--summary", default="", help="a file the table is appended to (the job summary)")
    c = sub.add_parser("grype-config")
    c.add_argument("--out", required=True, help="the effective grype configuration, for anchore/scan-action's `config`")
    c.add_argument("--summary", default="", help="a file the dropped (expired) rules are appended to (the job summary)")
    s = sub.add_parser("findings")
    s.add_argument("files", nargs="+", help="grype's JSON findings, one file per image, named grype-<image>.json")
    s.add_argument("--summary", default="", help="a file the table is appended to (the job summary)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "findings":
            text = findings_summary(a.files)
            print(text, end="", flush=True)
            if a.summary:
                with open(a.summary, "a", encoding="utf-8") as f:
                    f.write(text)
            return 0
        if a.cmd == "grype-config":
            config, dropped = grype_config()
            pathlib.Path(a.out).write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
            text = f"grype-config: {len(config['ignore'])} accepted risks kept; expired, so no longer ignored: " + ("; ".join(dropped) or "none") + NL
            log(text.strip())
            if a.summary:
                with open(a.summary, "a", encoding="utf-8") as f:
                    f.write(text)
            return 0
        if a.cmd == "published":
            rec = published_record(a.sha, {name: getattr(a, flag) for name, flag in PUBLISHED.items()}, a.run)
            out = pathlib.Path(a.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes((json.dumps(rec, indent=1, sort_keys=True) + NL).encode("utf-8"))
            if a.summary:
                with open(a.summary, "a", encoding="utf-8") as f:
                    f.write(published_summary(rec))
            log(f"recorded {out.name}: " + ", ".join(e["ref"] for e in rec["images"].values()))
            return 0
        if a.cmd == "prepare":
            lines = [f"{k}={v}" for k, v in prepare_inputs(a.glyphs).items()]
            print(NL.join(lines), flush=True)
            if a.github_output:
                with open(a.github_output, "a", encoding="utf-8") as f:
                    f.write(NL.join(lines) + NL)
            return 0
        folder = records_dir()                                                   # every other command reads or writes the records
        if a.cmd == "build":
            rec, already = build(a.sha, a.source, a.run, folder, a.glyph_cache or None, scanner=Scanner(a.syft, a.grype))
            if a.summary:
                with open(a.summary, "a", encoding="utf-8") as f:
                    f.write(summary(rec, already))
            if a.artifacts:
                export(folder, rec, a.artifacts)
            for name, e in (rec.get("supply_chain") or {}).get("images", {}).items():
                for part in ("sbom", "scan"):
                    if "error" in e[part]:
                        print(f"::warning title={name} {part}::{e[part]['error']}", flush=True)
        elif a.cmd == "keep":
            print(NL.join(sorted(kept_digests(folder))))
        else:
            found = read(folder, a.sha)
            if found is None:
                raise RecordError(f"there is no record of {a.sha[:10]}: the build workflow did not build that commit")
            print(json.dumps(found, indent=1, sort_keys=True) if a.cmd == "show" else NL.join(pin_lines(found)))
    except RecordError as e:
        print(f"[images] STOP: {e}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
