#!/usr/bin/env python3
"""The release bundle (Zetrach-Solution/power-grid-dt-history#1649): the serving stack of one tag, as one folder that runs on any Docker host with nothing but Docker.

    python conf/deploy/build_bundle.py --tag TAG --run-id RUN --basemap FILE.pmtiles [--basemap-sha256 HEX] [--out DIR] [--no-drill] [--from-record]

It builds (or, with --from-record, takes the images the build workflow recorded), packages and checks. It pushes nothing, uploads nothing and writes nothing to any database (the snapshot step only reads `pgdt_pub`). Everything goes into DIR
(default <PGDT_RELEASE_DIR>/TAG, the host setting of dt/paths.py, which must not exist, and must be outside the repository):

    images/pgdt-api.tar, pgdt-web.tar, pgdt-pubdb.tar   `docker save` of the three images of the tag, each tagged TAG (the PGDT_IMAGE_TAG the compose file requires);
                                                         the API image carries the published dataset definitions, cut from a `dbt parse` of the tag (dbt/.venv must exist)
    images/<name>.tar                                    `docker save` of every third-party image the compose file names by digest (Keycloak, PostgreSQL)
    stack/                                               the files of conf/gateway/ at the tag, as the repository holds them (the compose file, the env template, the Caddyfile,
                                                         the realm, the start script and its checks), without the files only the image builds read
    snapshot/                                            db/pub/make_snapshot.py: one sealed run of the publication database, with its own SHA256SUMS, and the basemap tiles
    load.sh                                              on the target host: check MANIFEST.sha256, then `docker load` every archive
    README.md, RELEASE.txt                               how to use it; the tag, the commit, the run and the image ids it was built from
    MANIFEST.sha256                                      the sha256 of every other file, in `sha256sum -c` form

The bundle is private: it holds the members' content (the `pub_internal` rows too), so it stays on hosts the project controls. It holds no password and no key:
secrets live in the env file of each environment, outside the bundle. It is not encrypted at rest; that is a chosen policy, stated in its README.

Before it writes anything: the tag exists, the checkout is that tag with no change to a tracked file, and the destination is new. After it builds: the restore drill runs the pub image
that was just built against the snapshot that was just made, on a throwaway container with no network, and the bundle is written only if the restore says "restored and verified".

--from-record (decision 0051, slice 2): build nothing. The images are the ones .github/workflows/build_images.yml built from the tag's commit when it merged, read from that
commit's record (conf/deploy/image_digests.py, the folder PGDT_IMAGE_RECORDS names). Each is found in the local store by its pin `<name>@<digest>`, tagged TAG (a tag that
already names another image is refused: a tag is never moved) and saved; RELEASE.txt names the record's run. A commit with no record stops the bundle.

The build path (no --from-record: the glyph folder, the dataset definitions and `docker build` of the three images here) is the fallback until one release bundle has been
made from a record; staging runs the recorded digests since slice 3 of decision 0051. Retire condition: once one release bundle has been made with --from-record, the next change removes
the build path and the flag, and the recorded images become the only source of a bundle.
"""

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
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from dt import paths  # noqa: E402  (standard library only)

NL = chr(10)

# the three images this repository builds, and how: name -> (Dockerfile, context, extra build arguments)
OWN_IMAGES = {
    "pgdt-api": ("conf/deploy/api.Dockerfile", ".", []),
    "pgdt-web": ("conf/gateway/Dockerfile.web", ".", ["--build-context", "glyphs={glyphs}"]),
    "pgdt-pubdb": ("db/Dockerfile", "db", []),
}
# files of conf/gateway/ that only an image build reads: they stay out of the stack folder
BUILD_ONLY = ("conf/gateway/Dockerfile.web", "conf/gateway/Dockerfile.web.dockerignore", "conf/gateway/prepare_glyphs.sh")
GLYPH_FILES = 256                                                  # web/scripts/glyphs.manifest.json lists 256 files; the web build checks each one against it
SECRETISH = re.compile(r"(secret|[.]pem$|[.]key$|password)", re.I)    # a file of the stack folder whose name says it is a credential stops the build
RELEASE_SETTING = "PGDT_RELEASE_DIR"     # the host setting of the folder that holds the bundles (<it>/TAG) and the glyph cache (<it>/_cache/glyphs)
# The dataset definitions the API image carries (dt/api/datasets.py, PGDT_DBT_MANIFEST in the image): dbt's manifest of the tagged checkout, cut to the published sources.
# `dbt parse` renders the profile and never connects, so the connection settings below are placeholders and no database is read. The host and port are the
# warehouse of record's, the port read from dbt's pin, because the parse renders the on-run-start guard too (governance/declared_tables.py, PARSE_ENV, says why).
DATASETS = "dbt/target/datasets.json"
PARSE_ENV = {"DBT_PROFILES_DIR": ".", "DBT_HOST": "127.0.0.1",
             "DBT_PORT": re.search(r"^\s+pinned_port:\s*(\d+)\s*$", (ROOT / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"), re.M).group(1),
             "DBT_ENV_SECRET_PASSWORD": "", "DBT_DBNAME": "parse_only"}


def log(msg):
    print(f"[bundle] {msg}", flush=True)


def die(msg):
    print(f"[bundle] STOP: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def run(cmd, **kw):
    """Run a command, echo it, stop on a non-zero exit. The environment keeps MSYS from rewriting container paths."""
    log("$ " + " ".join(str(c) for c in cmd))
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    return subprocess.run([str(c) for c in cmd], check=True, env=env, **kw)


def out_of(cmd, **kw):
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, env=env, **kw).stdout


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# ---- what the tag and the compose file say (pure: no docker, no git) ------------------------------------------------------------------------------------------------------------

def compose_images(text):
    """The `image:` values of a compose file, in file order."""
    return [m.group(1) for m in re.finditer(r"^[ ]+image:[ ]*([^ #" + NL + "]+)", text, re.M)]


def third_party_images(text):
    """The images the compose file pins by digest (those are not built here); our own are tagged with the release instead."""
    return [i for i in compose_images(text) if re.search(r"@sha256:[0-9a-f]{64}$", i)]


def own_images_named(text):
    """Our images by name: `pgdt-api:${PGDT_IMAGE_TAG...}`, or the same as the default of a pin (`${PGDT_API_IMAGE:-pgdt-api:${PGDT_IMAGE_TAG...}}`)."""
    found = [re.search(r"(?:^|:-)(pgdt-[a-z]+):", i) for i in compose_images(text)]
    return [m.group(1) for m in found if m]


def archive_name(ref):
    """images/<name>.tar for a reference: the repository's last path part, without tag or digest."""
    last = ref.split("@")[0].split("/")[-1].split(":")[0]
    return f"{last}.tar"


def stack_files(tracked):
    """The files of conf/gateway/ that go to the target host, from the list of tracked paths. Its archive/ (retired stacks) stays behind."""
    keep = [p for p in tracked if p.startswith("conf/gateway/") and p not in BUILD_ONLY and "__pycache__" not in p and not p.startswith("conf/gateway/archive/")]
    return sorted(keep)


def manifest_lines(root):
    """`sha256  relative/path` for every file under root except the manifest itself, sorted by the path as text."""
    root = pathlib.Path(root)
    rels = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.name != "MANIFEST.sha256")     # by the path as text: the same order on every platform
    return [f"{sha256_file(root / rel)}  {rel}" for rel in rels]


def readme(tag, run_id, commit):
    return NL.join([
        f"# PGDT release bundle {tag}",
        "",
        f"Built from commit {commit} of the repository, tagged {tag}. The data is the sealed run {run_id}.",
        "",
        "This folder is everything the serving stack needs on a host that has Docker and nothing else: the images, the compose file and its configuration, the data of one sealed run and the basemap tiles.",
        "",
        "## Use it",
        "",
        "1. Copy the folder to the host. Check it and load the images: `sh load.sh` (it runs `sha256sum -c MANIFEST.sha256`, then `docker load` of every archive in images/).",
        "2. Follow stack/README.md: one env file per environment (names in stack/env.template), then the start script of the stack. The compose file reads the tag from PGDT_IMAGE_TAG, which is " + tag + ".",
        "3. The stack's restore step checks snapshot/SHA256SUMS, restores the run into an empty database, proves it against the source's own row counts and checksums, and puts the basemap in place. It stops on the first difference.",
        "",
        "## Rules that hold",
        "",
        "- The bundle is private. It holds the members' content, including the rows behind the internal view. Keep it on hosts the project controls; do not publish or upload it.",
        "- It holds no password and no key. The passwords of the database roles and of Keycloak are in each environment's own env file, which is not part of the bundle.",
        "- It is not encrypted at rest. That is the chosen policy for a private bundle on controlled hosts; if it must travel somewhere else, encrypt that copy and keep MANIFEST.sha256 beside it.",
        "- Never `docker compose down -v` on a host that holds a stack: the volumes are the data.",
        "",
    ]) + NL


# ---- git ------------------------------------------------------------------------------------------------------------------------------------------------------------------------

def git(*args):
    return out_of(["git", "-C", ROOT, *args]).decode("utf-8")


def check_tag(tag):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", tag):
        die(f"the tag {tag!r} is not a valid image tag (letters, digits, dot, dash, underscore; at most 80)")
    try:
        want = git("rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        die(f"{tag} is not a tag of this repository")
    head = git("rev-parse", "HEAD").strip()
    if head != want:
        die(f"the checkout is {head[:8]} but the tag {tag} is {want[:8]}: check out the tag first")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        die("a tracked file differs from the tag: a bundle is built from the tag as committed")
    return head


def check_out_dir(out):
    out = pathlib.Path(out).resolve()
    try:
        out.relative_to(ROOT)
        die(f"{out} is inside the repository: a bundle holds the members' content and must not sit where git can add it")
    except ValueError:
        pass
    if out.exists():
        die(f"{out} exists: a bundle is never overwritten")
    return out


# ---- the steps ------------------------------------------------------------------------------------------------------------------------------------------------------------

def sh_path():
    for c in (shutil.which("sh"), "C:/Program Files/Git/usr/bin/sh.exe", "/bin/sh"):
        if c and os.path.exists(c):
            return c
    die("no POSIX sh on this machine (the glyph preparation is a shell script)")


def glyph_folder(cache):
    """The 256 Noto Sans JP files the web build takes as a named context: kept in the cache folder, made once with network by prepare_glyphs.sh (every file checked against the manifest)."""
    cache = pathlib.Path(cache)
    if cache.is_dir() and len([p for p in cache.iterdir() if p.is_file()]) == GLYPH_FILES:
        log(f"glyph folder {cache} already holds {GLYPH_FILES} files (the web build checks each against web/scripts/glyphs.manifest.json)")
        return cache
    log("making the glyph folder once (prepare_glyphs.sh)")
    run([sh_path(), ROOT / "conf" / "gateway" / "prepare_glyphs.sh", cache])
    return cache


def dataset_definitions():
    """`dbt deps` (the packages of dbt/package-lock.yml, which a parse needs) and `dbt parse` of the tagged checkout with dbt's own locked environment
    (dbt/.venv, from dbt/uv.lock), then the manifest cut to the published datasets
    (dt/api/datasets.py `published_manifest`), written where the API image build copies it from. A broken or missing definition stops the build here, not in
    the running API. Returns the number of published datasets."""
    folder = ROOT / "dbt"
    exe = next((p for p in (folder / ".venv" / "Scripts" / "dbt.exe", folder / ".venv" / "bin" / "dbt") if p.is_file()), None)
    if exe is None:
        die("dbt/.venv holds no dbt: run `uv sync --frozen` in dbt/ once (it installs dbt/uv.lock), then build again")
    for step in (["deps"], ["parse", "--no-partial-parse"]):
        log(f"$ {exe} {' '.join(step)}   (in dbt/, no database is read)")
        subprocess.run([str(exe), *step], check=True, cwd=folder, env=dict(os.environ, **PARSE_ENV))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from dt.api import datasets
    try:
        cut = datasets.published_manifest(json.loads((folder / "target" / "manifest.json").read_text(encoding="utf-8")))
    except ValueError as e:
        die(f"the dataset definitions do not hold: {e}")
    (ROOT / DATASETS).write_bytes((json.dumps(cut, indent=1) + NL).encode("utf-8"))     # unsorted: a column's place is part of the definition (dbt's yml order)
    log(f"{len(cut['sources'])} published dataset definitions in {DATASETS}")
    return len(cut["sources"])


# An image holds no environment-specific value (decision 0051, point 2; twelve-factor III): a build argument that names an environment, or the port of one, is refused.
ENVIRONMENT_WORDS = ("staging", "members", "drill", "lan", "production", "prod", "dev")


def identity_ports():
    """The proxy port of every committed identity file (conf/gateway/env/*.env)."""
    ports = set()
    for f in sorted((ROOT / "conf" / "gateway" / "env").glob("*.env")):
        m = re.search(r"^GATEWAY_PORT=(\d+)\s*$", f.read_text(encoding="utf-8"), re.M)
        if m:
            ports.add(m.group(1))
    return ports


def environment_build_args(args, ports=None):
    """The `--build-arg` values of a docker build argument list that name an environment (a word of ENVIRONMENT_WORDS) or an identity's port."""
    ports = identity_ports() if ports is None else ports
    values = [a.split("=", 1)[1] for a in args if a.startswith("--build-arg=")]
    values += [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--build-arg"]
    bad = []
    for v in values:
        words = set(re.split(r"[^a-z0-9]+", v.lower()))
        if words & set(ENVIRONMENT_WORDS) or words & set(ports):
            bad.append(v.split("=", 1)[0])
    return bad


def build_images(tag, glyphs, names=None, labels=None):
    """`docker build` of each image named (all three by default), tagged `<name>:<tag>`, with the given labels (the build workflow gives the commit and the source)."""
    ids = {}
    label_args = [a for key, value in (labels or {}).items() for a in ("--label", f"{key}={value}")]
    for name in names or OWN_IMAGES:
        dockerfile, context, extra = OWN_IMAGES[name]
        args = [a.format(glyphs=glyphs) for a in extra]
        bad = environment_build_args(args)
        if bad:
            die(f"{name}: the build argument(s) {bad} name an environment: an image holds no environment-specific value; it comes from the identity or the secrets file")
        run(["docker", "build", "-f", ROOT / dockerfile, *args, *label_args, "-t", f"{name}:{tag}", ROOT / context])
        ids[name] = out_of(["docker", "image", "inspect", "--format", "{{.Id}}", f"{name}:{tag}"]).decode().strip()
    return ids


def image_digests():
    spec = importlib.util.spec_from_file_location("image_digests", HERE / "image_digests.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def local_id(ref):
    """The ID of an image of the local store, or None when the reference names none."""
    done = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", ref], capture_output=True, env=dict(os.environ, MSYS_NO_PATHCONV="1"))
    return done.stdout.decode().strip() if done.returncode == 0 else None


def recorded_images(tag, commit, folder=None):
    """The images the build workflow recorded for this commit, found by digest and tagged TAG for the compose file: (name -> digest, the record). Builds nothing."""
    digests = image_digests()
    try:
        folder = folder if folder is not None else digests.records_dir()
        rec = digests.read(folder, commit)
    except digests.RecordError as e:
        die(str(e))
    if rec is None:
        die(f"there is no image record of {commit[:10]}: the build workflow did not build this commit (build without --from-record: the fallback until the first bundle from a record)")
    ids = {}
    for name in OWN_IMAGES:
        digest = rec["images"][name]["digest"]
        ref = digests.pin(name, digest)
        if local_id(ref) != digest:
            die(f"{ref} is not in the local image store: the recorded image is gone, and a bundle is never made from another image under its name")
        have = local_id(f"{name}:{tag}")
        if have is None:
            run(["docker", "tag", ref, f"{name}:{tag}"])
        elif have != digest:
            die(f"{name}:{tag} already names another image ({have[:19]}): a tag is never moved")
        ids[name] = digest
    return ids, rec


def save_images(tag, third_party, out):
    images = out / "images"
    images.mkdir(parents=True)
    ids = {}
    for name in OWN_IMAGES:
        run(["docker", "save", "-o", images / f"{name}.tar", f"{name}:{tag}"])
    for ref in third_party:
        have = subprocess.run(["docker", "image", "inspect", ref], capture_output=True).returncode == 0
        if not have:
            log(f"{ref} is not on this host: pulling it by digest")
            run(["docker", "pull", ref])
        run(["docker", "save", "-o", images / archive_name(ref), ref])
        ids[ref] = out_of(["docker", "image", "inspect", "--format", "{{.Id}}", ref]).decode().strip()
    return ids


def write_stack(tag, out):
    tracked = git("ls-files", "conf/gateway").splitlines()
    files = stack_files(tracked)
    if "conf/gateway/compose.yaml" not in files:
        die("conf/gateway/compose.yaml is not in the tag: the stack has no compose file")
    for rel in files:
        if SECRETISH.search(pathlib.PurePosixPath(rel).name) and not rel.endswith(("env.template",)):
            die(f"{rel} is named like a credential: nothing of that kind goes into a bundle")
        dest = out / "stack" / rel[len("conf/gateway/"):]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(out_of(["git", "-C", ROOT, "show", f"{tag}:{rel}"]))     # the committed bytes (line feeds), not a Windows checkout's
    return (out / "stack" / "compose.yaml").read_text(encoding="utf-8")


def make_snapshot(run_id, out, basemap, basemap_sha256):
    if basemap_sha256:
        got = sha256_file(basemap)
        if got != basemap_sha256:
            die(f"the basemap file has sha256 {got}, not the {basemap_sha256} that was asked for")
    run([sys.executable, ROOT / "db" / "pub" / "make_snapshot.py", "--run-id", run_id, "--out", out / "_snap", "--basemap", basemap, "--basemap-as", "basemap.pmtiles"])
    (out / "_snap" / "snapshot").rename(out / "snapshot")
    (out / "_snap").rmdir()


def drill(tag, out):
    """Restore the snapshot into a throwaway container of the pub image just built: no network, throwaway passwords, removed at the end."""
    name = f"pgdt_bundle_drill_{int(time.time())}"
    pw = "drill-" + hashlib.sha256(name.encode()).hexdigest()[:20]
    run(["docker", "run", "-d", "--rm", "--name", name, "--network", "none", "-e", f"POSTGRES_PASSWORD={pw}", f"pgdt-pubdb:{tag}"], stdout=subprocess.DEVNULL)
    try:
        for _ in range(60):
            if subprocess.run(["docker", "exec", name, "pg_isready", "-q", "-h", "localhost"], capture_output=True).returncode == 0:
                break
            time.sleep(2)
        else:
            die("the throwaway database did not come up in 120 seconds")
        time.sleep(3)                                                # the image restarts once after its init scripts: wait for the second start
        for _ in range(60):
            if subprocess.run(["docker", "exec", name, "pg_isready", "-q", "-h", "localhost"], capture_output=True).returncode == 0:
                break
            time.sleep(2)
        run(["docker", "exec", "-e", f"PGPASSWORD={pw}", name, "psql", "-h", "localhost", "-U", "postgres", "-qc", "CREATE DATABASE pgdt_pub"])
        run(["docker", "cp", out / "snapshot", f"{name}:/snapshot"])
        done = subprocess.run(["docker", "exec", "-e", f"PUB_DB_PASSWORD={pw}", "-e", f"PGPASSWORD={pw}", "-e", "PGHOST=localhost",
                               "-e", "PUB_API_RO_PASSWORD=drill-ro", "-e", "PUB_API_INTERNAL_PASSWORD=drill-internal", "-e", "PUB_LOG_W_PASSWORD=drill-log",
                               "-e", "BASEMAP_DIR=/basemap", name, "/bin/sh", "-c", "mkdir -p /basemap && /bin/sh /snapshot/pub-restore.sh"],
                              capture_output=True, text=True, env=dict(os.environ, MSYS_NO_PATHCONV="1"))
        print(done.stdout[-1500:], flush=True)
        if done.returncode != 0 or "restored and verified" not in done.stdout:
            print(done.stderr[-1500:], file=sys.stderr)
            die("the restore drill did not end in 'restored and verified': no bundle is written")
        log("restore drill: restored and verified")
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


LOAD_SH = NL.join([
    "#!/bin/sh",
    "# Check this bundle and load its images into the local Docker. Run it from the folder it sits in:  sh load.sh",
    "set -eu",
    'cd "$(dirname "$0")"',
    'echo "checking MANIFEST.sha256 (every file of the bundle)"',
    "sha256sum -c MANIFEST.sha256 --quiet",
    "for archive in images/*.tar; do",
    '  echo "loading $archive"',
    '  docker load -i "$archive"',
    "done",
    'echo "done: follow stack/README.md"',
    "",
])


def release_dir():
    """The folder of release bundles: the host setting PGDT_RELEASE_DIR. Unset, the build stops before it writes anything."""
    try:
        return paths.setting(RELEASE_SETTING)
    except paths.Unset as e:
        die(str(e))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split(NL)[0])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--run-id", required=True, help="the sealed run the snapshot holds")
    ap.add_argument("--basemap", required=True, help="the .pmtiles file the web asks for; it goes into the bundle as basemap.pmtiles")
    ap.add_argument("--basemap-sha256", default="", help="refuse any other file")
    ap.add_argument("--out", default="", help=f"default: <{RELEASE_SETTING}>/TAG")
    ap.add_argument("--glyph-cache", default="", help=f"default: <{RELEASE_SETTING}>/_cache/glyphs")
    ap.add_argument("--no-drill", action="store_true")
    ap.add_argument("--from-record", action="store_true", help="save the images the build workflow recorded for the tag's commit instead of building (decision 0051, slice 2)")
    a = ap.parse_args(argv)

    commit = check_tag(a.tag)
    out = check_out_dir(a.out or f"{release_dir()}/{a.tag}")
    glyph_cache = a.glyph_cache or ("" if a.from_record else f"{release_dir()}/_cache/glyphs")     # resolved before anything is written
    if not pathlib.Path(a.basemap).is_file():
        die(f"{a.basemap} is not a file")
    started = time.time()
    out.mkdir(parents=True)
    try:
        record = None
        if a.from_record:
            ids, record = recorded_images(a.tag, commit)
        else:
            glyphs = glyph_folder(glyph_cache)
            dataset_definitions()
            ids = build_images(a.tag, glyphs)
        compose = write_stack(a.tag, out)
        unknown = sorted(set(own_images_named(compose)) - set(OWN_IMAGES))
        if unknown:
            die(f"the compose file names images this script does not build: {unknown}")
        third = third_party_images(compose)
        ids.update(save_images(a.tag, third, out))
        make_snapshot(a.run_id, out, a.basemap, a.basemap_sha256)
        if not a.no_drill:
            drill(a.tag, out)
        (out / "load.sh").write_bytes(LOAD_SH.encode("utf-8"))
        (out / "README.md").write_bytes(readme(a.tag, a.run_id, commit).encode("utf-8"))
        info = {"tag": a.tag, "commit": commit, "run_id": a.run_id, "built_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "images": ids, "restore_drill": "not run" if a.no_drill else "restored and verified",
                "images_from": f"the record of the build workflow, {record.get('run') or 'run not named'}" if record else "built here"}
        (out / "RELEASE.txt").write_bytes((json.dumps(info, indent=2, sort_keys=True) + NL).encode("utf-8"))
        (out / "MANIFEST.sha256").write_bytes((NL.join(manifest_lines(out)) + NL).encode("utf-8"))
    except BaseException:
        log(f"the build did not finish: removing the unfinished {out}")
        shutil.rmtree(out, ignore_errors=True)
        raise
    log(f"bundle {a.tag}: {out} ({len(manifest_lines(out))} files, {int(time.time() - started)} s)")
    log("MANIFEST.sha256 sha256 " + sha256_file(out / "MANIFEST.sha256"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
