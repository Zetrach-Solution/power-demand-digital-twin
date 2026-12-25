#!/usr/bin/env python3
"""The digest records of decision 0051: the GHCR publish record of each merge to main (slice 7), and the host records of the retired Windows build (slice 2).

    python conf/deploy/image_digests.py show --sha SHA       # the record of one commit, as JSON
    python conf/deploy/image_digests.py pin --sha SHA        # the env-file lines that pin a stack to that commit's images by digest
    python conf/deploy/image_digests.py keep                 # every recorded digest, one per line: what no prune may remove
    python conf/deploy/image_digests.py prepare --glyphs DIR [--github-output FILE]   # the build inputs beyond the checkout; no Docker, no record folder
    python conf/deploy/image_digests.py published --sha SHA --api DIGEST --web DIGEST --engine DIGEST --out FILE [--run URL] [--summary FILE]   # the GHCR record; no record folder
    python conf/deploy/image_digests.py grype-config --out FILE [--summary FILE]   # .grype.yaml less its expired rules: what the promotion's scan reads

The GHCR record (#497; decision 0051, slice 7). The workflow's hosted `publish` job pushes the PUBLISHED images to REGISTRY, tagged by the commit, attests
their build provenance (GitHub artifact attestations) and writes `published`'s record, `image-digests.json`: the commit, and for each image its repository, its
manifest digest and the reference `<repository>@<digest>` a stack pins. It is the run's artifact `image-digests`, which a later job downloads by run id with
its own job token; `read_published` checks it.

The host records. The retired Windows build (#744) wrote one JSON file per commit, `<sha>.json`, in the host folder PGDT_IMAGE_RECORDS names (outside the
repository, no default): for pgdt-api, pgdt-web and pgdt-pubdb the image ID digest, the tag `<name>:<commit>` and the commit that built it, and the sections
`provenance` and `supply_chain` (SBOMs and grype findings in the folder `<commit>/` beside it, which `read_all` never takes for records). Nothing writes a new
one; build_bundle.py --from-record and pgdt-ops retention read them (`show`, `pin`, `keep`) until #744 slice 6 retires them, and `problems` still checks each.
A stack names an image by digest as `<name>@sha256:<hex>` (PGDT_API_IMAGE, PGDT_WEB_IMAGE, PGDT_PUBDB_IMAGE in its env file), which resolves in Docker's
containerd image store; `base_images` holds every Dockerfile's FROM lines to a pin by digest.

Main's build reports only, so a new advisory never reddens main. The release gate is the promotion (#1414): promote.yml's plan verifies each GHCR digest's build
provenance, then scans it again with `grype-config`'s file and refuses a critical finding with a fix, before the approval; production serves only the references it
passed (the production record's `ghcr`, read by staging_deploy.py `images --release`). That file is `.grype.yaml` without the rules
whose `accepted until` date has passed, so an expired acceptance stops ignoring by itself at the next promotion; a rule without a date is refused.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NL = chr(10)

SCHEMA = 1
ENV_NAME = "PGDT_IMAGE_RECORDS"
NAMES = ("pgdt-api", "pgdt-web", "pgdt-pubdb")
PIN_VARS = {"pgdt-api": "PGDT_API_IMAGE", "pgdt-web": "PGDT_WEB_IMAGE", "pgdt-pubdb": "PGDT_PUBDB_IMAGE"}
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
NO_PIN = ("the local image store does not resolve a pin by digest ({ref}): the stacks would not find the image. Docker's containerd image store is needed "
          "(Docker Desktop: Settings > General > Use containerd for pulling and storing images)")

# supply chain: the lock files whose committed bytes the provenance hashed, grype's severities (most severe first)
LOCK_FILES = ("requirements_lock.txt", "dbt/uv.lock", "web/package-lock.json")
SEVERITIES = ("critical", "high", "medium", "low", "negligible", "unknown")
ACCEPTED = re.compile(r"accepted until (\d{4}-\d{2}-\d{2}) \(#\d+\): .+")   # an ignore rule's reason in .grype.yaml (tests/unit/test_grype_accepted_risks.py)
BY_DIGEST = re.compile(r"\S+@sha256:[0-9a-f]{64}")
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


# ---- commands and Dockerfiles -------------------------------------------------------------------------------------------------------------------------------------------------

def _run(cmd, env=None):
    full = dict(os.environ, MSYS_NO_PATHCONV="1", **(env or {}))
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", env=full)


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


def build_bundle():
    """conf/deploy/build_bundle.py, which holds what the images are built from (OWN_IMAGES), the glyph folder and the dataset definitions cut."""
    spec = importlib.util.spec_from_file_location("build_bundle", HERE / "build_bundle.py")
    if spec is None or spec.loader is None:
        raise RecordError("conf/deploy/build_bundle.py cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def find_uv() -> str:
    """uv on PATH, as the hosted runner of build_images.yml `prepare` has it (the Windows install places retired with the Windows host, #744)."""
    found = shutil.which("uv")
    if found:
        return found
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
    the hosted runner's `prepare` makes them. A step that fails raises RecordError naming the step."""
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split(NL)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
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
    a = ap.parse_args(argv)
    try:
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
        folder = records_dir()                                                   # every other command reads the host records
        if a.cmd == "keep":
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
