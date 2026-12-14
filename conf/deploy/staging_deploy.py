#!/usr/bin/env python3
"""Staging runs the release images (decision 0051, slice 3): the digests the build workflow recorded for the merged commit, started as the committed `staging` identity on
the members' site's own compose file, then probed and recorded.

    python conf/deploy/staging_deploy.py deploy --sha SHA [--record] [--summary FILE]
    python conf/deploy/staging_deploy.py bundle --dir RELEASE_BUNDLE      # staging on a user-space host (ESI): switch to a release bundle's digests
    python conf/deploy/staging_deploy.py rollback                         # ... back to the release served before, read from the deploy log
    python conf/deploy/staging_deploy.py show                             # ... what is served, what a rollback would serve, the volumes (read-only)
    python conf/deploy/staging_deploy.py rebuild                          # ... the served release's database volume made again from its bundle; the old one is kept in quarantine
    python conf/deploy/staging_deploy.py expire [--apply]                 # ... the quarantine volumes 14 days old or more removed (a dry run without --apply)
    python conf/deploy/staging_deploy.py images --api REF@sha256:D --web REF@sha256:D   # ... the API and web images from GHCR by digest, provenance verified first
    python conf/deploy/staging_deploy.py bundle --environment production --dir RELEASE_BUNDLE   # the same three for production on ESI (PROFILES)

Run by the `deploy` job of .github/workflows/build_images.yml after its `build` job, on every push to main, with `--record`. Run by hand from a clean checkout of an
earlier recorded commit to put that commit's images back on staging (the rollback: a redeploy of a recorded digest, never a build).

What it does, in order; any check that fails stops it before anything is started:
  1. the checkout is the commit (the compose file and the identity file come from the same commit as the images);
  2. the record of that commit (conf/deploy/image_digests.py, the folder PGDT_IMAGE_RECORDS names) exists, and its pgdt-api and pgdt-web pins resolve in the local store;
  3. conf/gateway/env/staging.env names the compose file env/lan.env names, binds 127.0.0.1 and port 18443;
  4. no container of another compose project publishes 18443 (until the Operator has retired it, the old stack `pgdt_gateway_dryrun` does), and the staging Keycloak
     volume exists (the Operator makes it once: RUNBOOK, "Retire the dryrun staging stack"), so a first run never starts Keycloak on an empty store by accident;
  5. with --record: a GitHub Deployment in the environment `staging`, task `deploy:images`, ref the commit, both digests in its payload, status in_progress;
  6. `conf/gateway/release_up.sh staging up` with PGDT_API_IMAGE and PGDT_WEB_IMAGE set to the pins and PGDT_IMAGE_TAG to the commit (the record's tag `<name>:<commit>`
     names the same two images). Compose takes these from the environment before any env file, and env_check.py refuses them in the staging secrets file;
  7. the availability probe of RUNBOOK "Service levels" against https://localhost:18443, retried while the proxy starts; then the status success, or failure.

A failed deploy is not rolled back by itself: the stack is left as compose left it, the record says failure, and the run fails. The way back is this command for the
previous recorded commit (RUNBOOK, "Staging deploys itself"). It never calls the folder swap of conf/deploy/staging_web.py, and it holds no secret: the secrets file is
the operator's, named by PGDT_ENV_DIR in the runner's environment, and release_up.sh reads it.

Staging on a user-space host (RUNBOOK, "Staging on ESI"): `bundle`, `rollback` and `show`, run by the Lead as the staging account of the ESI server. There staging is three
user units of conf/deploy/host_tasks.yaml (user_host_services, `staging`): the publication database, the API and the proxy, each a container of one release pinned by
digest, on rootless Docker, with only the proxy published, on 127.0.0.1:18443, which the Lead reaches with `ssh -L`. The units read what they run from the served file
(~/pgdt/staging/current.env: the tag, the three pins, the database volume and the basemap volume) and nothing else; this script is the only writer of that file.
  bundle    takes a release bundle (conf/deploy/build_bundle.py, copied to the host), refused while group or other may read any part of it: every file against
            MANIFEST.sha256; the tag, the commit, the run and the three digests
            from RELEASE.txt; `docker load` of pgdt-api, pgdt-web and pgdt-pubdb, and each pin must then resolve to its digest in the local store (Docker's containerd
            image store). Then the bundle's snapshot is restored into volumes of the release's own, pgdt-stg-pub-<tag> (the database) and
            pgdt-stg-basemap-<tag> (the basemap files), by the snapshot's own pub-restore.sh on a throwaway database container on an internal network: only the
            publication surface (the schemas pub, pub_internal, metadata and tenancy of one sealed run; nothing of the warehouse), proved
            against the source's own counts and checksums ("restored and verified"); a volume this run made and could not fill is removed again. Then the served
            file is written, the three units are restarted, and the availability probe asks https://localhost:18443 for the public copy (the API and the database)
            and the web shell. A deploy whose probe fails puts the previous release back; a failed first deploy, with none to put back, stops the three units.
  rollback  serves the release that was served before the current one, read from the deploy log (~/pgdt/staging/deploys.jsonl), never typed: its pins and its
            two volumes, which a deploy never removes. A second rollback goes one release further back. It builds, loads and restores nothing.
  rebuild   restores the served release's database volume from the bundle folder its deploy log entry names (checked against MANIFEST.sha256): the units are
            stopped and no container may mount the volume; it is copied to <volume>-quarantine-<UTC stamp> by a throwaway container of the release's pubdb image
            and the copy proved (files, bytes, sorted sha256 list), else nothing changes; the volume is removed and restored from the snapshot (the basemap volume
            is only verified); the units are started and probed. A failed restore or probe puts the quarantine copy back into a fresh volume of the original
            name. The log gets action `rebuild` with `quarantine` and, as `previous`, the served entry; a rollback still goes to the release before the tag.
  expire    removes the quarantine volumes under the profile's database prefix that are at least QUARANTINE_KEEP_DAYS (14) old by the stamp in their name (decision
            0055): a dry run unless --apply. Never the served entry's volumes, the rollback target's, a volume any container mounts, or a name whose stamp does not
            parse. More than QUARANTINE_EXPIRE_MAX (2) selected: none is removed, they are named, exit 1. Each removal is `docker volume rm` and one `expire` line
            of the deploy log (no tag: served_entry, rollback_target and show skip it). The timer pgdt-prd-quarantine-expiry of host_tasks.yaml runs it.
  images    (#497, slice 3; used once the publishing job pushes images to GHCR) takes two ghcr.io references pinned by @sha256: (a tag is refused),
            verifies each digest's build provenance (verify_command: `gh attestation verify oci://<ref> --repo` this repository) and refuses on a
            failure before anything is pulled, pulls both by digest (each must then carry that digest in its RepoDigests, as in_store checks; the image
            Id is the config digest), then serves them in place of the served release's API and web pins: the database pin and both volumes stay as
            served. The probe asks /healthz for 200 with a body and the public copy for 200; a failed one serves the previous
            pins again (switch). The log line is action `images`, its tag `img-<hash of the two digests>`, `replaced` the tag it was served over.
  show      prints the served release (or that none is, and why), the rollback target and the staging volumes that neither of them uses; it changes nothing.
Each `bundle` and `rollback` appends one line to the deploy log: the time, the action, the outcome, the release's tag, commit, run, pins and volumes, and the
line it would roll back to. The passwords never reach this script: the database steps run under `sops exec-env` (the encrypted ~/.config/pgdt/staging.sops.env,
the age key ~/.config/sops/age/keys.txt), and `docker run --env NAME` passes each by name. Docker itself keeps a running container's environment in clear
(`docker inspect`, its config.v2.json), which only this account and root may read. It refuses a secrets file that holds a value in clear, and a key or a
secrets file that another account may read. Every `docker run` of a pinned image has `--pull never`: an image that is not in the local store is an error, never a
download.

Production on ESI (RUNBOOK, "Production on ESI") is the same mechanism under another profile: `--environment production` on `bundle`, `rollback` and `show`
(PROFILES; staging is the default, so every staging command is unchanged). Run as the production account pgdt-prd, it reads and writes ~/pgdt/production,
restarts the units pgdt-prd-pubdb, pgdt-prd-api and pgdt-prd-web of host_tasks.yaml prd_host_services (never pgdt-prd-kcdb or pgdt-prd-keycloak: a deploy does
not touch the accounts), decrypts ~/.config/pgdt/production.sops.env, which must also hold the Keycloak names, and names its volumes pgdt-prd-pub-<tag> and
pgdt-prd-basemap-<tag>. Its probe asks the members' origin for the public copy, the Keycloak sign-in page and the web shell. The served values that are the
host's come from the account's host env file at each switch, never from the deploy log and never from this repository: the origin PGDT_MEMBERS_SITE_ORIGIN
(https://<host>:8443, no path; the units take it and its host name from the served file), the bind address PGDT_MEMBERS_SITE_ADDRESS, which
conf/gateway/preflight.py must admit (a plain IPv4 address of this host, never the loopback), and the paths of the site's certificate and key,
PGDT_MEMBERS_SITE_CERT and PGDT_MEMBERS_SITE_KEY, each a file that exists, the key readable by this account alone. A missing or refused one stops the run
before anything is loaded or restarted.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import NamedTuple

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GW = ROOT / "conf" / "gateway"
NL = chr(10)

ENVIRONMENT = "staging"
TASK = "deploy:images"                 # GitHub's `deploy:<what>` form; Actions' own deployment of a job's environment is task `deploy`
PORT = "18443"
BIND = "127.0.0.1"
ORIGIN = f"https://localhost:{PORT}"
SERVED = ("pgdt-api", "pgdt-web")      # what compose.lan.yaml runs of ours; it has no publication database, so no pgdt-pubdb
GIT_BASH_RELATIVE = (("Git", "bin", "bash.exe"), ("Git", "usr", "bin", "bash.exe"))
WSL_LAUNCHER_PARTS = ("system32", "sysnative", "windowsapps")


class Stop(Exception):
    """A check said no, or a step failed. The message names no secret."""


def log(msg, env=ENVIRONMENT):
    print(f"[{env}] {msg}", flush=True)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise Stop(f"{path.name} cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


digests = load("image_digests", HERE / "image_digests.py")
promote = load("promote", HERE / "promote.py")
env_check = load("env_check", GW / "env_check.py")
gateway_preflight = load("gateway_preflight", GW / "preflight.py")   # the bind rule (bind_ok, members_site_problem): production's bind address
host_paths = load("pgdt_host_paths", ROOT / "dt" / "paths.py")      # host settings: the environment, else the account's host env file
probes = promote.load(promote.PROBES)                 # orchestration/availability_ping.py, the one probe module
PROBE = tuple(ORIGIN + p for p in promote.PROBE_PATHS)   # the deploy-time probe's paths, on staging


# ---- the rules (pure; the tests call these) --------------------------------------------------------------------------------------------------------------------------------

def identity(name) -> dict:
    return env_check.parse((GW / "env" / f"{name}.env").read_text(encoding="utf-8"))


def identity_problems(staging, lan) -> list[str]:
    """Staging is the members' site's stack definition with its own identity: the same compose file, the loopback, port 18443."""
    out = []
    if not lan.get("GATEWAY_COMPOSE_FILE") or staging.get("GATEWAY_COMPOSE_FILE") != lan.get("GATEWAY_COMPOSE_FILE"):
        out.append("env/staging.env does not name the compose file env/lan.env names: staging runs prod's stack definition")
    if staging.get("GATEWAY_BIND") != BIND:
        out.append(f"env/staging.env does not bind {BIND}")
    if staging.get("GATEWAY_PORT") != PORT:
        out.append(f"env/staging.env does not publish port {PORT}")
    if staging.get("GATEWAY_PROJECT") == lan.get("GATEWAY_PROJECT") or staging.get("KEYCLOAK_VOLUME") == lan.get("KEYCLOAK_VOLUME"):
        out.append("env/staging.env shares a project or a volume with env/lan.env")
    return out


def release_env(rec) -> dict:
    """The values the deploy hands compose: the two pins, and the commit as the tag (the record keeps `<name>:<commit>` on the same images)."""
    out = {digests.PIN_VARS[n]: digests.pin(n, rec["images"][n]["digest"]) for n in SERVED}
    out["PGDT_IMAGE_TAG"] = rec["commit"]
    return out


def foreign_holders(projects, own) -> list[str]:
    """The compose projects (or `(no project)`) of the containers that publish the port, other than this stack's own."""
    return sorted({p or "(no project)" for p in projects} - {own})


def deployment_body(rec, run_url) -> dict:
    images = {n: rec["images"][n]["digest"] for n in SERVED}
    return {"ref": rec["commit"], "task": TASK, "environment": ENVIRONMENT, "production_environment": False, "transient_environment": False,
            "auto_merge": False, "required_contexts": [],
            "payload": {"commit": rec["commit"], "images": images, "pins": {digests.PIN_VARS[n]: digests.pin(n, d) for n, d in images.items()},
                        "record_run": rec.get("run", ""), "run_url": run_url},
            "description": " ".join(f"{n} {d[:19]}" for n, d in images.items())}


def summary(rec, state, detail) -> str:
    lines = [f"### Staging (https://localhost:{PORT}) at {rec['commit'][:10]}: {state}", "", "| image | digest |", "|---|---|"]
    lines += [f"| {n} | `{rec['images'][n]['digest']}` |" for n in SERVED]
    lines += ["", detail, ""]
    return NL.join(lines)


def is_wsl_launcher(path) -> bool:
    return bool({p.lower() for p in pathlib.PureWindowsPath(str(path)).parts} & set(WSL_LAUNCHER_PARTS))


def git_bash(which=shutil.which, environ=None, windows=None, exists=os.path.isfile):
    """Git Bash on Windows (never the WSL launcher, which cannot open Windows paths), else `bash`. None when there is none."""
    environ = os.environ if environ is None else environ
    windows = (os.name == "nt") if windows is None else windows
    if not windows:
        return which("bash")
    for root in dict.fromkeys(r for r in (environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")) if r):
        for rel in GIT_BASH_RELATIVE:
            exe = str(pathlib.PureWindowsPath(root, *rel))
            if exists(exe):
                return exe
    found = which("bash")
    return None if found is None or is_wsl_launcher(found) else found


# ---- the host (injected in tests) -----------------------------------------------------------------------------------------------------------------------------------------

class Host:
    """docker, git and release_up.sh. `run` returns an object with returncode, stdout and stderr, as subprocess.run does."""

    def __init__(self, run=None):
        self.run = run or digests._run

    def head(self) -> str:
        r = self.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
        return r.stdout.strip() if r.returncode == 0 else ""

    def image_id(self, ref):
        return digests.Docker(self.run).image_id(ref)

    def port_projects(self, port) -> list[str]:
        r = self.run(["docker", "ps", "--filter", f"publish={port}", "--format", '{{.Label "com.docker.compose.project"}}'])
        if r.returncode != 0:
            raise Stop(f"docker could not list the containers that publish {port}: {(r.stderr or r.stdout).strip()[:200]}")
        return [line.strip() for line in r.stdout.splitlines()]

    def volume_exists(self, name) -> bool:
        return self.run(["docker", "volume", "inspect", name]).returncode == 0

    def release_up(self, env) -> int:
        bash = git_bash()
        if not bash:
            raise Stop("no usable bash (Git Bash on Windows) to run release_up.sh")
        venv = ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
        full = {**os.environ, **env, "PATH": str(venv) + os.pathsep + os.environ.get("PATH", ""), "MSYS_NO_PATHCONV": "1"}
        return subprocess.run([bash, str(GW / "release_up.sh"), ENVIRONMENT, "up"], env=full).returncode


def probe(urls=PROBE, attempts=12, wait=10, check=None, sleep=time.sleep, connect=None):
    """RUNBOOK's availability probe through the probe module's probe_urls, with the members' site's timeout and User-Agent, retried while the proxy
    makes its certificate: (ok, detail). connect ({host: address}, Profile.probe_connect) is probe_urls' own."""
    check = check or (lambda: probes.probe_urls(urls, promote.PROBE_TIMEOUT, promote.PROBE_AGENT, connect=connect))
    ok, detail = False, "not run"
    for i in range(attempts):
        ok, detail = check()
        if ok:
            return True, detail
        if i + 1 < attempts:
            sleep(wait)
    return False, detail


# ---- the command -----------------------------------------------------------------------------------------------------------------------------------------------------------

def deploy(sha, folder, host, gh=None, run_url="", prober=probe) -> dict:
    """Start staging at the recorded digests of `sha` and probe it. Returns the record. Raises Stop on any refusal or failure (with gh, the deployment says failure)."""
    if not digests.COMMIT.fullmatch(sha or ""):
        raise Stop(f"{sha!r} is not a full 40-character commit")
    head = host.head()
    if head != sha:
        raise Stop(f"this checkout is {head[:10] or 'unreadable'}, not {sha[:10]}: the compose and identity files come from the commit that is deployed")
    try:
        rec = digests.read(folder, sha)
    except digests.RecordError as e:
        raise Stop(str(e)) from None
    if rec is None:
        raise Stop(f"there is no image record of {sha[:10]}: the build job did not build this commit")
    staging = identity("staging")
    bad = identity_problems(staging, identity("lan"))
    if bad:
        raise Stop("; ".join(bad))
    for name in SERVED:
        digest = rec["images"][name]["digest"]
        if host.image_id(digests.pin(name, digest)) != digest:
            raise Stop(f"{digests.pin(name, digest)} is not in the local image store: a recorded image is gone (no prune may remove it: `image_digests.py keep`)")
    others = foreign_holders(host.port_projects(PORT), staging["GATEWAY_PROJECT"])
    if others:
        raise Stop(f"port {PORT} is published by another stack ({', '.join(others)}): the Operator retires it first (RUNBOOK, \"Retire the dryrun staging stack\")")
    if not host.volume_exists(staging["KEYCLOAK_VOLUME"]):
        raise Stop(f"the staging Keycloak volume {staging['KEYCLOAK_VOLUME']} does not exist: the Operator makes it once (RUNBOOK, \"Retire the dryrun staging stack\"), "
                   "so that Keycloak never starts on an empty store by accident")
    deployment_id = None
    if gh is not None:
        made = gh.call("POST", "/deployments", deployment_body(rec, run_url))
        if "id" not in made:
            raise Stop(f"the staging deployment was not recorded: {json.dumps(made)[:200]}")
        deployment_id = made["id"]
        set_status(gh, deployment_id, "in_progress", f"starting {sha[:10]} on {PORT}", run_url)

    def fail(msg):
        if deployment_id is not None:
            set_status(gh, deployment_id, "failure", msg, run_url)
        raise Stop(msg)

    log(f"release_up.sh staging up at {sha[:10]}: " + ", ".join(f"{n} {rec['images'][n]['digest'][:19]}" for n in SERVED))
    code = host.release_up(release_env(rec))
    if code != 0:
        fail(f"release_up.sh staging up exited {code}")
    ok, detail = prober()
    if not ok:
        fail(f"the availability probe on {PORT} did not answer 200 on both URLs: {detail}")
    if deployment_id is not None:
        set_status(gh, deployment_id, "success", f"{sha[:10]} serves on {PORT}; probe {detail}", run_url)
    log(f"{sha[:10]} is served on {ORIGIN}; probe {detail}")
    return rec


def set_status(gh, deployment_id, state, description, run_url):
    gh.call("POST", f"/deployments/{deployment_id}/statuses",
            {"state": state, "description": description[:140], "log_url": run_url, "environment": ENVIRONMENT, "environment_url": ORIGIN, "auto_inactive": True})


# ---- staging on a user-space host (RUNBOOK, "Staging on ESI"): a release bundle, rootless Docker, the account's systemd, sops ----------------------------------------

OWN = ("pgdt-api", "pgdt-web", "pgdt-pubdb")                       # the three images of a release bundle; staging on the host runs all three
STAGE_DIR = "~/pgdt/staging"                                       # the served file and the deploy log; the bundles are copied to <it>/releases/<tag>
SERVED_FILE = "current.env"                                        # what the units read (EnvironmentFile=), written only here
DEPLOY_LOG = "deploys.jsonl"                                       # one line per bundle and rollback
SECRETS_FILE = "~/.config/pgdt/staging.sops.env"                   # the four passwords, encrypted to the account's age key (dotenv, made by the Lead)
AGE_KEY = "~/.config/sops/age/keys.txt"                            # the account's age key, mode 0600, made by the Lead on the host; never in the repository
SOPS = "~/.local/bin/sops"                                         # installed by orchestration/host/install_user_env.sh, checksum pinned
DOCKER = "~/bin/docker"                                            # rootless Docker's client
USER_UNITS = ("pgdt-stg-pubdb.service", "pgdt-stg-api.service", "pgdt-stg-web.service")   # host_tasks.yaml user_host_services `staging`
SECRET_NAMES = ("PUB_DB_PASSWORD", "PUB_API_RO_PASSWORD", "PUB_API_INTERNAL_PASSWORD", "PUB_LOG_W_PASSWORD")   # pub-restore.sh's and the units' names
SERVED_VARS = ("PGDT_STG_TAG", "PGDT_API_IMAGE", "PGDT_WEB_IMAGE", "PGDT_PUBDB_IMAGE", "PGDT_STG_PUB_VOLUME", "PGDT_STG_BASEMAP_VOLUME")
PUB_VOLUME_PREFIX = "pgdt-stg-pub-"                                # + the tag: one database volume per release, kept for the rollback
BASEMAP_VOLUME_PREFIX = "pgdt-stg-basemap-"                       # + the tag: the basemap files pub-restore puts in place; the proxy mounts it read-only
LOAD_NETWORK = "pgdt-stg-load"                                     # internal: the throwaway database of a restore reaches nothing outside it
LOAD_DB = "pgdt-stg-load-db"
USER_PROBE = (ORIGIN + promote.API_PROBE_PATH, ORIGIN + "/")       # the public copy (the API, its roles and the database) and the web shell; no Keycloak here
RESTORED = "restored and verified"                                 # pub-restore.sh's last line when the proof held
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")               # conf/deploy/build_bundle.py check_tag: also a valid volume name after the prefix
ENCRYPTED = re.compile(r"ENC\[AES256_GCM,")
STAMP = "%Y-%m-%dT%H:%M:%SZ"
QUARANTINE_INFIX = "-quarantine-"                                  # <database volume>-quarantine-<UTC stamp>: what `rebuild` keeps of the old volume
QUARANTINE_STAMP = "%Y%m%dT%H%MZ"
QUARANTINE = re.compile(r"-quarantine-\d{8}T\d{4}Z")
QUARANTINE_KEEP_DAYS = 14                                          # a quarantine copy is removed by `expire` once its stamp is this old (decision 0055, point 4)
QUARANTINE_EXPIRE_MAX = 2                                          # the breaker: more selected than this, `expire` removes none (decision 0055, point 3)
QUARANTINE_RULE = f"quarantine, {QUARANTINE_KEEP_DAYS} days (decision 0055)"
FINGERPRINT = ('cd /v && echo "files $(find . -type f | wc -l)" && echo "bytes $(find . -type f -exec wc -c {} + | awk \'$2 != "total" {s += $1} END {print s + 0}\')"'
               " && find . -type f -exec sha256sum {} + | LC_ALL=C sort")
PLAIN = re.compile(r"[A-Za-z0-9@:._-]+")                          # a served value the units expand in a shell: name characters only
PLAIN_PATH = re.compile(r"/[A-Za-z0-9@:._/-]+")                   # a served path (a file of Profile.host_values): an absolute path of the same characters
PLAIN_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*@sha256:[0-9a-f]{64}")   # a served pin: a local name or a registry path (`images`), always by digest
REGISTRY_REF = re.compile(r"ghcr\.io/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}")   # what `images` takes: a GHCR image by digest, never a tag
ATTESTATION_REPO = "Zetrach-Solution/power-grid-digital-twin"     # the repository whose build workflow attests the images (decision 0051)
HEALTHZ = "/healthz"
SITE_ORIGIN = re.compile(r"https://([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*):(8443)")   # the proxy publishes 8443


class Profile(NamedTuple):
    """One environment served on a user-space host by `bundle`, `rollback` and `show`. Staging and production run the same code; only these values differ.
    The units of an environment are those of conf/deploy/host_tasks.yaml that read its served file; a test holds each profile to them."""
    name: str
    stage_dir: str                     # the served file and the deploy log
    secrets: str                       # the encrypted secrets file the database steps decrypt
    units: tuple                       # what a switch restarts: the publication database, the API and the proxy, never anything else
    secret_names: tuple                # every name the secrets file must hold encrypted (the restore passes SECRET_NAMES only)
    served_vars: tuple                 # the served file's names: the tag, the three pins, the database volume, the basemap volume, then host_values' own
    pub_volume_prefix: str
    basemap_volume_prefix: str
    load_network: str
    load_db: str
    origin: str                        # "" when the origin is a host setting: the served value of the kind "origin"
    probe_paths: tuple                 # the paths the deploy-time probe asks on the origin, each to answer 200
    host_values: tuple = ()            # (served name, host setting, kind): read from the account's host env file at each switch; kind "origin",
                                       # "origin_host" (that origin's host name), "bind", "file" or "key"

    def origin_in(self, values) -> str:
        """The origin: the profile's own, else the served value of the kind "origin" in `values` (host_served's)."""
        return self.origin or next(values[s] for s, _, kind in self.host_values if kind == "origin")

    def probe_urls(self, values) -> tuple:
        return tuple(self.origin_in(values) + p for p in self.probe_paths)

    def probe_connect(self, values) -> dict | None:
        """{origin host: bind address} when the profile serves on a host's bind address: the probe reaches the listener the units publish, whatever
        the host name resolves to on the host (curl --resolve). None otherwise."""
        by_kind = {kind: values[s] for s, _, kind in self.host_values}
        return {by_kind["origin_host"]: by_kind["bind"]} if "bind" in by_kind else None


STAGING = Profile(name=ENVIRONMENT, stage_dir=STAGE_DIR, secrets=SECRETS_FILE, units=USER_UNITS, secret_names=SECRET_NAMES, served_vars=SERVED_VARS,
                  pub_volume_prefix=PUB_VOLUME_PREFIX, basemap_volume_prefix=BASEMAP_VOLUME_PREFIX, load_network=LOAD_NETWORK, load_db=LOAD_DB,
                  origin=ORIGIN, probe_paths=(promote.API_PROBE_PATH, "/"))
PRODUCTION = Profile(
    name="production", stage_dir="~/pgdt/production", secrets="~/.config/pgdt/production.sops.env",
    units=("pgdt-prd-pubdb.service", "pgdt-prd-api.service", "pgdt-prd-web.service"),          # host_tasks.yaml prd_host_services; never the two Keycloak units
    secret_names=SECRET_NAMES + ("KEYCLOAK_DB_PASSWORD", "KEYCLOAK_ADMIN", "KEYCLOAK_ADMIN_PASSWORD"),   # the Keycloak units decrypt the same file
    served_vars=("PGDT_PRD_TAG", "PGDT_API_IMAGE", "PGDT_WEB_IMAGE", "PGDT_PUBDB_IMAGE", "PGDT_PRD_PUB_VOLUME", "PGDT_PRD_BASEMAP_VOLUME",
                 "PGDT_PRD_ORIGIN", "PGDT_PRD_HOST", "PGDT_PRD_BIND", "PGDT_PRD_TLS_CERT", "PGDT_PRD_TLS_KEY"),
    pub_volume_prefix="pgdt-prd-pub-", basemap_volume_prefix="pgdt-prd-basemap-", load_network="pgdt-prd-load", load_db="pgdt-prd-load-db",
    origin="",                                                                                  # the host's: PGDT_MEMBERS_SITE_ORIGIN, never written here
    probe_paths=(*promote.PROBE_PATHS, "/"),                                                    # the public copy, the Keycloak sign-in page, the web shell
    host_values=(("PGDT_PRD_ORIGIN", "PGDT_MEMBERS_SITE_ORIGIN", "origin"), ("PGDT_PRD_HOST", "PGDT_MEMBERS_SITE_ORIGIN", "origin_host"),
                 ("PGDT_PRD_BIND", gateway_preflight.MEMBERS_SITE_SETTING, "bind"),
                 ("PGDT_PRD_TLS_CERT", "PGDT_MEMBERS_SITE_CERT", "file"), ("PGDT_PRD_TLS_KEY", "PGDT_MEMBERS_SITE_KEY", "key")))
PROFILES = {p.name: p for p in (STAGING, PRODUCTION)}


def expand(path) -> pathlib.Path:
    return pathlib.Path(os.path.expanduser(str(path)))


def manifest_problems(folder) -> list[str]:
    """What MANIFEST.sha256 of a bundle does not hold: a listed file missing or with another sha256, a file of the folder it does not list."""
    folder = pathlib.Path(folder)
    man = folder / "MANIFEST.sha256"
    if not man.is_file():
        return [f"{folder} has no MANIFEST.sha256: it is not a release bundle"]
    out, listed = [], set()
    for line in man.read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  (\S.*)", line)
        if not m or ".." in pathlib.PurePosixPath(m.group(2)).parts or m.group(2).startswith("/"):
            out.append(f"MANIFEST.sha256: a line that is not `<sha256>  <relative path>`: {line[:80]!r}")
            continue
        rel = m.group(2)
        listed.add(rel)
        f = folder / rel
        if not f.is_file():
            out.append(f"{rel} is listed in MANIFEST.sha256 and missing")
            continue
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for block in iter(lambda fh=fh: fh.read(8 * 1024 * 1024), b""):
                h.update(block)
        if h.hexdigest() != m.group(1):
            out.append(f"{rel} does not have the sha256 MANIFEST.sha256 records")
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and p.name != "MANIFEST.sha256"}
    out += [f"{rel} is in the bundle and not in MANIFEST.sha256" for rel in sorted(present - listed)]
    return out


def read_release(folder) -> dict:
    """{tag, commit, run_id, images: {name: digest}} of a bundle, from RELEASE.txt and the snapshot's manifest. Raises Stop on anything missing or malformed."""
    folder = pathlib.Path(folder)
    try:
        rel = json.loads((folder / "RELEASE.txt").read_text(encoding="utf-8"))
        snap = json.loads((folder / "snapshot" / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Stop(f"{folder}: RELEASE.txt or snapshot/manifest.json cannot be read ({e.__class__.__name__}): it is not a release bundle") from None
    tag, commit, run_id = str(rel.get("tag", "")), str(rel.get("commit", "")), str(rel.get("run_id", ""))
    if not TAG.fullmatch(tag) or not digests.COMMIT.fullmatch(commit) or not run_id:
        raise Stop("RELEASE.txt does not name a valid tag, a full commit and a run")
    if snap.get("run_id") != run_id:
        raise Stop(f"the snapshot holds the run {snap.get('run_id')!r}, not the {run_id!r} RELEASE.txt names")
    images = rel.get("images") or {}
    bad = [n for n in OWN if not digests.DIGEST.fullmatch(str(images.get(n, "")))]
    if bad:
        raise Stop(f"RELEASE.txt names no sha256 digest for {', '.join(bad)}")
    for n in OWN:
        if not (folder / "images" / f"{n}.tar").is_file():
            raise Stop(f"the bundle has no images/{n}.tar")
    if not (folder / "snapshot" / "pub-restore.sh").is_file():
        raise Stop("the bundle's snapshot has no pub-restore.sh")
    return {"tag": tag, "commit": commit, "run_id": run_id, "images": {n: images[n] for n in OWN}}


def pub_volume(tag, profile=STAGING) -> str:
    if not TAG.fullmatch(tag or ""):
        raise Stop(f"{tag!r} is not a release tag")
    return profile.pub_volume_prefix + tag


def basemap_volume(tag, profile=STAGING) -> str:
    return profile.basemap_volume_prefix + pub_volume(tag, profile)[len(profile.pub_volume_prefix):]


def served_values(entry, profile=STAGING, host=None) -> dict:
    """The served file's values for a deploy log entry: the tag, the three pins, the database volume and the basemap volume, in the profile's names,
    then the values the profile reads from the host env file (`host`, from host_served; none for staging)."""
    pins = entry["images"]
    values = [entry["tag"], pins["pgdt-api"], pins["pgdt-web"], pins["pgdt-pubdb"], entry["volume"], entry["basemap"]]
    return {**dict(zip(profile.served_vars[:len(values)], values, strict=True)), **(host or {})}


def served_text(entry, profile=STAGING, host=None) -> str:
    values = served_values(entry, profile, host)
    paths_ = {name for name, _, kind in profile.host_values if kind in ("file", "key")}
    origins = {name for name, _, kind in profile.host_values if kind == "origin"}
    pins = set(profile.served_vars[1:4])
    missing = [n for n in profile.served_vars if n not in values]
    if missing:
        raise Stop(f"the served file of {profile.name} would have no {', '.join(missing)}")
    for name, value in values.items():
        if not (PLAIN_PATH if name in paths_ else SITE_ORIGIN if name in origins else PLAIN_PIN if name in pins else PLAIN).fullmatch(value):
            raise Stop(f"{name}={value!r} is not a plain value")        # the units expand these in a shell: nothing but name characters
    head = (f"# Written by conf/deploy/staging_deploy.py (bundle or rollback): the release the {profile.name} units run. No secret. Edited by nothing else;"
            " the deploy log beside it records each change.")
    return NL.join([head] + [f"{n}={values[n]}" for n in profile.served_vars]) + NL


def host_served(profile, setting=None, environ=None, posix=None) -> dict:
    """The served values `profile` reads from the account's host env file (Profile.host_values), each checked: an origin https://<host>:8443 with no
    path (and its host name, for the proxy), a bind address that
    conf/gateway/preflight.py admits and that is not the loopback (the members' site address), and files that exist, the key's mode 0600 on POSIX
    (read by stat; the file is never opened). Raises Stop naming every one that is missing or refused, before anything is changed. `setting` is
    dt/paths.setting (the tests give their own)."""
    posix = (os.name == "posix") if posix is None else posix
    setting = setting or (lambda name: host_paths.setting(name, required=False, environ=environ))
    out, bad = {}, []
    for served, name, kind in profile.host_values:
        value = (setting(name) or "").strip()
        if not value:
            bad.append(f"the host setting {name} is not set (~/.config/pgdt/host.env; RUNBOOK, \"Production on ESI\")")
        elif kind in ("origin", "origin_host"):
            m = SITE_ORIGIN.fullmatch(value)
            if not m:
                bad.append(f"{name}={value!r} is not the members' site origin https://<host>:8443 (a host name, port 8443, no path)")
            elif kind == "origin_host":
                value = m.group(1)
        elif kind == "bind":
            problem = gateway_preflight.members_site_problem(value)
            if problem or not gateway_preflight.bind_ok(value, environ={**(environ or os.environ), name: value}):
                bad.append(f"{name}={value!r} is refused by conf/gateway/preflight.py: {problem or 'not an admitted bind'}")
        elif not pathlib.PurePosixPath(value).is_absolute() and not pathlib.Path(value).is_absolute():
            bad.append(f"{name} is not an absolute path")
        elif not pathlib.Path(value).is_file():
            bad.append(f"{name} names {value}, which is not a file here (the site's certificate and key are placed by the Lead: RUNBOOK, \"Production on ESI\")")
        elif kind == "key" and posix and stat.S_IMODE(pathlib.Path(value).stat().st_mode) & 0o077:
            bad.append(f"{name} names a key another account may read: chmod 600 {value}")
        out[served] = value
    if bad:
        raise Stop("; ".join(dict.fromkeys(bad)))                       # a setting two served values read is named once
    return out


def read_log(path) -> list[dict]:
    path = pathlib.Path(path)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def tagged(entries) -> list[dict]:
    """The entries that name a release: every line of the deploy log but the `expire` lines, which carry no tag."""
    return [e for e in entries if e.get("action") != "expire"]


def served_entry(entries) -> dict | None:
    """The entry staging serves: the newest one whose outcome is `served`."""
    return next((e for e in reversed(tagged(entries)) if e.get("outcome") == "served"), None)


def rollback_target(entries) -> dict:
    """The entry a rollback serves: the one the served entry names as `previous`, going further back past entries of the same tag (a `rebuild` names
    the entry of its own tag as its previous). Raises Stop when there is none."""
    entries = tagged(entries)
    now = served_entry(entries)
    if now is None:
        raise Stop("nothing has been served from the deploy log yet: there is nothing to roll back")
    at = now
    for _ in range(len(entries) + 1):
        if at.get("previous") is None:
            raise Stop(f"{now['tag']} is the first release served here: there is no earlier one to roll back to")
        found = [e for e in entries if e.get("id") == at["previous"]]
        if not found:
            raise Stop(f"the deploy log has no entry {at['previous']}, which the entry {at.get('id')} names as its previous")
        at = found[0]
        if at["tag"] != now["tag"]:
            return at
    raise Stop("the deploy log's previous entries loop")


def secrets_problems(secrets, key, posix=None, names=SECRET_NAMES) -> list[str]:
    """What is wrong with the encrypted secrets file and the age key, read without decrypting anything: each exists and only this account may read it,
    and the secrets file is sops's dotenv form with every one of `names` (a profile's secret_names) encrypted (sops leaves the names in clear, never a value)."""
    posix = (os.name == "posix") if posix is None else posix
    out = []
    for what, path in (("the age key", key), ("the secrets file", secrets)):
        path = pathlib.Path(path)
        if not path.is_file():
            out.append(f"{what} {path} is not there (RUNBOOK, \"Staging on ESI\", the secrets)")
        elif posix and stat.S_IMODE(path.stat().st_mode) & 0o077:
            out.append(f"{what} {path} may be read by another account: chmod 600 {path}")
    if out:
        return out
    lines = dict(line.split("=", 1) for line in pathlib.Path(secrets).read_text(encoding="utf-8").splitlines() if "=" in line and not line.startswith("#"))
    if "sops_mac" not in lines or not any(k.startswith("sops_age__") for k in lines):
        out.append(f"{secrets} is not a sops file encrypted to an age key: make it with the command of RUNBOOK, \"Staging on ESI\"")
    for name in names:
        if name not in lines:
            out.append(f"{secrets} names no {name}")
        elif not ENCRYPTED.match(lines[name]):
            out.append(f"{secrets} holds {name} in clear: encrypt the file again with sops; a value in clear is never used")
    return out


def bundle_problems(folder, posix=None) -> list[str]:
    """The parts of a release bundle that group or other may read, write or enter: a bundle holds the members' content, so it is this account's alone."""
    posix = (os.name == "posix") if posix is None else posix
    if not posix:
        return []
    folder = pathlib.Path(folder)
    out = [p for p in [folder, *folder.rglob("*")] if not p.is_symlink() and stat.S_IMODE(p.stat().st_mode) & 0o077]
    return [f"{len(out)} part(s) of {folder} may be read by another account, {out[0]} first: chmod -R go-rwx {folder.parent}"] if out else []


def load_db_command(docker, pin, volume, profile=STAGING) -> str:
    """The shell command sops exec-env runs to start the throwaway database of a restore: the password reaches docker by name only."""
    return ("export POSTGRES_PASSWORD=\"$PUB_DB_PASSWORD\"; exec " + " ".join(shlex.quote(str(a)) for a in [
        docker, "run", "--pull", "never", "--detach", "--rm", "--name", profile.load_db, "--network", profile.load_network, "--network-alias", "pub-db",
        "--shm-size", "256m", "--env", "POSTGRES_PASSWORD", "--env", "POSTGRES_DB=pgdt_pub", "--volume", f"{volume}:/var/lib/postgresql/data", pin]))


def restore_command(docker, pin, snapshot, basemap, profile=STAGING) -> str:
    """The shell command sops exec-env runs for the bundle's own restore (pub-restore.sh), with the four passwords passed by name (SECRET_NAMES only:
    a profile's other secrets, Keycloak's, never reach the restore)."""
    env = [a for n in SECRET_NAMES for a in ("--env", n)]
    return "exec " + " ".join(shlex.quote(str(a)) for a in [
        docker, "run", "--pull", "never", "--rm", "--network", profile.load_network, *env, "--volume", f"{snapshot}:/snapshot:ro", "--volume",
        f"{basemap}:/basemap", "--entrypoint", "/bin/sh", pin, "/snapshot/pub-restore.sh"])


class UserHost:
    """Rootless Docker, the account's systemd and sops on a user-space host. `run(argv, env=None)` returns returncode, stdout and stderr, as subprocess.run does."""

    def __init__(self, docker=DOCKER, sops=SOPS, secrets=SECRETS_FILE, key=AGE_KEY, run=None):
        self.docker_bin = str(expand(docker)) if expand(docker).is_file() else "docker"
        self.sops, self.secrets, self.key = str(expand(sops)), str(expand(secrets)), str(expand(key))
        self.run = run or digests._run
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid() if hasattr(os, 'getuid') else 0}"
        self.env = {"DOCKER_HOST": os.environ.get("DOCKER_HOST") or f"unix://{runtime}/docker.sock", "SOPS_AGE_KEY_FILE": self.key}

    def docker(self, *args):
        return self.run([self.docker_bin, *args], env=self.env)

    def image_id(self, ref):
        r = self.docker("image", "inspect", "--format", "{{.Id}}", ref)
        return r.stdout.strip() if r.returncode == 0 else None

    def repo_digests(self, ref) -> list[str]:
        """The image's RepoDigests (`name@sha256:<manifest digest>`), what a pull by digest records; its Id is the config digest, never the manifest's."""
        r = self.docker("image", "inspect", "--format", "{{json .RepoDigests}}", ref)
        if r.returncode != 0:
            return []
        try:
            found = json.loads(r.stdout.strip() or "null")
        except ValueError:
            return []
        return [str(d) for d in found] if isinstance(found, list) else []

    def load(self, archive) -> bool:
        return self.docker("load", "--input", str(archive)).returncode == 0

    def volume_exists(self, name) -> bool:
        return self.docker("volume", "inspect", name).returncode == 0

    def volumes(self, prefix) -> list[str]:
        r = self.docker("volume", "ls", "--quiet", "--filter", f"name={prefix}")
        return sorted(v for v in r.stdout.split() if v.startswith(prefix)) if r.returncode == 0 else []

    def with_secrets(self, command):
        """`sops exec-env --same-process <secrets file> <command>`: the shell that runs the command has the decrypted values in its environment and
        nowhere else; the command names them, never holds them."""
        return self.run([self.sops, "exec-env", "--same-process", self.secrets, command], env=self.env)

    def verify(self, ref) -> tuple[bool, str]:
        """The build provenance of `ref` (verify_command): (ok, the verifier's last words)."""
        r = self.run(verify_command(ref), env=self.env)
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()[-300:]

    def pull(self, ref) -> bool:
        return self.docker("pull", ref).returncode == 0

    def restart(self, units) -> int:
        return self.run(["systemctl", "--user", "restart", *units], env=self.env).returncode

    def stop(self, units) -> int:
        return self.run(["systemctl", "--user", "stop", *units], env=self.env).returncode


def _now():
    return datetime.datetime.now(datetime.UTC).strftime(STAMP)


def write_served(stage, entry, profile=STAGING, host=None):
    stage = pathlib.Path(stage)
    stage.mkdir(parents=True, exist_ok=True)
    tmp = stage / (SERVED_FILE + ".writing")
    tmp.write_bytes(served_text(entry, profile, host).encode("utf-8"))
    os.replace(tmp, stage / SERVED_FILE)


def append_log(stage, entry):
    with open(pathlib.Path(stage) / DEPLOY_LOG, "a", encoding="utf-8", newline=NL) as f:
        f.write(json.dumps(entry, sort_keys=True) + NL)


def mounted_on(host, volumes) -> list[str]:
    """The containers (running or not) that have any of `volumes` mounted, by name; empty when none does."""
    out = []
    for v in volumes:
        r = host.docker("ps", "--all", "--filter", f"volume={v}", "--format", "{{.Names}}")
        if r.returncode != 0:
            raise Stop(f"docker could not list the containers that mount {v}: {(r.stderr or r.stdout).strip()[-200:]}")
        out += [f"{n} ({v})" for n in (r.stdout or "").split()]
    return out


def restore_pub(host, release, pin, volume, basemap, snapshot, profile=STAGING, served_volume=None, reuse_volume=False) -> dict:
    """The bundle's snapshot into the release's own database and basemap volumes, through its pub-restore.sh on a throwaway database container. A
    volume that already holds this snapshot is only verified (pub-restore.sh's own rule). A volume this run made and could not fill is removed again.
    Two servers on one volume corrupt it (postgres's lock check does not cross containers), so: production refuses an existing volume that is not
    the served one unless `reuse_volume`; when a volume exists the profile's units are stopped first; and a volume any container still mounts is
    refused, in every environment. Staging reuses an existing volume as before. Returns {"volume": "created" | "reused"}."""
    existing = [v for v in (volume, basemap) if host.volume_exists(v)]
    made = [v for v in (volume, basemap) if v not in existing]
    if existing and profile.name == "production" and not reuse_volume and volume != served_volume:
        raise Stop(f"the volume {', '.join(existing)} already exists and is not the one served: a failed or interrupted deploy left it, and a restore "
                   "into it risks a second server on its files. Inspect it, remove it (docker volume rm) or, if it is right to reuse, pass --reuse-volume")
    if not existing:                                                      # a volume this run creates cannot be mounted by anything
        return fill_volumes(host, release, pin, volume, basemap, snapshot, profile, existing, made)
    if host.stop(profile.units) != 0:
        raise Stop(f"the {profile.name} units could not be stopped (systemctl --user status): not restoring into {', '.join(existing)}")
    try:
        holders = mounted_on(host, existing)
        if holders:
            raise Stop(f"{', '.join(holders)} still has the volume mounted: a restore beside another server on it would corrupt it. Stop and remove "
                       "that container (docker ps --all --filter volume=<volume>), then deploy again")
        return fill_volumes(host, release, pin, volume, basemap, snapshot, profile, existing, made)
    except Stop as e:
        # The units were stopped for this restore only: a refusal or a failed restore must not leave the release before it unserved.
        if served_volume is None:
            raise Stop(f"{e}; there was no release before it, so the {profile.name} units stay stopped") from None
        back = (f"; the {profile.name} units serve the release before it again" if host.restart(profile.units) == 0
                else f"; starting the {profile.name} units again failed: systemctl --user status")
        raise Stop(f"{e}{back}") from None


def fill_volumes(host, release, pin, volume, basemap, snapshot, profile, existing, made) -> dict:
    """restore_pub's restore once the volumes are safe to write: create the missing ones, start the throwaway load server on them, run
    pub-restore.sh, stop the load server, and remove again a volume this run made and could not fill."""
    for v in made:
        if host.docker("volume", "create", "--label", f"pgdt.{profile.name}.tag={release['tag']}", "--label", f"pgdt.{profile.name}.run={release['run_id']}",
                       v).returncode != 0:
            raise Stop(f"docker could not create the volume {v}")
    host.docker("rm", "--force", profile.load_db)                        # a throwaway left by an interrupted run; never the served database
    if host.docker("network", "inspect", profile.load_network).returncode != 0:
        host.docker("network", "create", "--internal", profile.load_network)
    ok, detail = False, ""
    try:
        r = host.with_secrets(load_db_command(host.docker_bin, pin, volume, profile))
        if r.returncode != 0:
            raise Stop(f"the throwaway database did not start: {(r.stderr or r.stdout).strip()[-300:]}")
        r = host.with_secrets(restore_command(host.docker_bin, pin, snapshot, basemap, profile))
        print((r.stdout or "")[-1500:], flush=True)
        ok = r.returncode == 0 and RESTORED in (r.stdout or "")
        detail = (r.stderr or r.stdout or "").strip()[-500:]
    finally:
        host.docker("stop", "--time", "60", profile.load_db)
        if not ok:
            for v in made:
                host.docker("volume", "rm", v)
    if not ok:
        raise Stop(f"the restore of {release['run_id']} into {volume} did not end in '{RESTORED}'"
                   + (f"; the volume(s) this run made were removed ({', '.join(made)})" if made else "") + f": {detail}")
    return {"volume": "reused" if volume in existing else "created"}


def switch(stage, host, entry, before, prober, profile=STAGING, values=None) -> dict:
    """Serve `entry`: the served file, the profile's three units restarted, the probe. On a failed probe the entry `before` (if any) is served again. The
    outcome is appended to the deploy log either way; a failure raises Stop. `values` are the profile's host values (host_served), the same for both."""
    write_served(stage, entry, profile, values)
    code = host.restart(profile.units)
    ok, detail = (False, f"systemctl --user restart exited {code}") if code != 0 else prober()
    entry = dict(entry, outcome="served" if ok else "failed", detail=detail)
    append_log(stage, entry)
    if ok:
        log(f"{entry['tag']} ({entry['commit'][:10]}) is served on {profile.origin_in(values or {})}; probe {detail}", profile.name)
        return entry
    if before is not None:
        write_served(stage, before, profile, values)
        back = (f"; {before['tag']} is served again" if host.restart(profile.units) == 0
                else f"; putting {before['tag']} back failed too: systemctl --user status")
    else:
        (pathlib.Path(stage) / SERVED_FILE).unlink(missing_ok=True)      # the units read it (EnvironmentFile=): with it gone none can start an unserved release
        back = (f"; there was no release before it, so the {profile.name} units are stopped" if host.stop(profile.units) == 0
                else f"; there was no release before it, and stopping the {profile.name} units failed: systemctl --user status")
    raise Stop(f"{entry['action']} of {entry['tag']} failed: {detail}{back}")


def ensure_images(host, bundle, release) -> dict:
    """The pins of a bundle's three images, each resolving to its digest in the local store (loaded from the bundle when it does not yet)."""
    pins = {n: digests.pin(n, release["images"][n]) for n in OWN}
    for n in OWN:
        if host.image_id(pins[n]) != release["images"][n]:
            if not host.load(bundle / "images" / f"{n}.tar"):
                raise Stop(f"docker load of images/{n}.tar failed")
            if host.image_id(pins[n]) != release["images"][n]:
                raise Stop(digests.NO_PIN.format(ref=pins[n]) + "; on Linux, \"features\": {\"containerd-snapshotter\": true} in ~/.config/docker/daemon.json")
    return pins


def user_deploy(bundle, stage, host, prober=None, now=_now, profile=STAGING, values=None, reuse_volume=False) -> dict:
    """`bundle`: the profile's environment on the user-space host switched to a release bundle's digests and its data (see the module's docstring).
    `values`: the profile's host values; read and checked by host_served when None."""
    bundle, stage = pathlib.Path(bundle).resolve(), pathlib.Path(stage)
    bad = secrets_problems(host.secrets, host.key, names=profile.secret_names)
    if bad:
        raise Stop("; ".join(bad))
    if not pathlib.Path(host.sops).is_file():
        raise Stop(f"no sops at {host.sops}: run orchestration/host/install_user_env.sh")
    values = host_served(profile) if values is None else values
    prober = prober or (lambda: probe(profile.probe_urls(values), attempts=18, connect=profile.probe_connect(values)))
    entries = read_log(stage / DEPLOY_LOG)
    now_served = served_entry(entries)
    bad = bundle_problems(bundle)
    if bad:
        raise Stop("; ".join(bad))
    release = read_release(bundle)
    if now_served is not None and now_served["tag"] == release["tag"]:
        raise Stop(f"{release['tag']} is already served: nothing to do (a rollback goes to the release before it)")
    log(f"checking every file of {bundle} against MANIFEST.sha256")
    bad = manifest_problems(bundle)
    if bad:
        raise Stop("the bundle does not hold its manifest: " + "; ".join(bad[:5]))
    pins = ensure_images(host, bundle, release)
    volume, basemap = pub_volume(release["tag"], profile), basemap_volume(release["tag"], profile)
    log(f"restoring the run {release['run_id']} into {volume} and {basemap}", profile.name)
    restored = restore_pub(host, release, pins["pgdt-pubdb"], volume, basemap, bundle / "snapshot", profile,
                           served_volume=now_served["volume"] if now_served else None, reuse_volume=reuse_volume)
    entry = {"id": max([e.get("id", 0) for e in entries], default=0) + 1, "at": now(), "action": "deploy", "tag": release["tag"],
             "commit": release["commit"], "run_id": release["run_id"], "images": pins, "volume": volume, "basemap": basemap, "bundle": str(bundle),
             "volume_state": restored["volume"],
             "previous": now_served["id"] if now_served else None}
    return switch(stage, host, entry, now_served, prober, profile, values)


def quarantine_name(volume, now) -> str:
    return f"{volume}{QUARANTINE_INFIX}{datetime.datetime.strptime(now(), STAMP).strftime(QUARANTINE_STAMP)}"


def fingerprint(host, pin, volume) -> str:
    """What a volume holds, computed inside a throwaway container of the release's own pubdb image with the volume read-only: the number of files, their
    bytes, and the sorted sha256 list of every file (paths relative to the volume's root)."""
    r = host.docker("run", "--pull", "never", "--rm", "--user", "0", "--network", "none", "--entrypoint", "/bin/sh", "--volume", f"{volume}:/v:ro", pin,
                    "-c", FINGERPRINT)
    if r.returncode != 0 or not (r.stdout or "").startswith("files "):
        raise Stop(f"the files of {volume} could not be listed and summed: {(r.stderr or r.stdout or '').strip()[-200:]}")
    return r.stdout


def copy_volume(host, release, pin, src, dst, profile) -> None:
    """Make the volume `dst` (it must not exist) a copy of `src`, read-only there, and prove it: the same number of files, the same bytes and an equal
    sorted sha256 list. Raises Stop on a failure or a difference; `dst` is left for the caller to remove."""
    if host.volume_exists(dst):
        raise Stop(f"the volume {dst} already exists: it is not overwritten")
    if host.docker("volume", "create", "--label", f"pgdt.{profile.name}.tag={release['tag']}", "--label", f"pgdt.{profile.name}.copy-of={src}",
                   dst).returncode != 0:
        raise Stop(f"docker could not create the volume {dst}")
    r = host.docker("run", "--pull", "never", "--rm", "--user", "0", "--network", "none", "--entrypoint", "/bin/sh", "--volume", f"{src}:/from:ro",
                    "--volume", f"{dst}:/to", pin, "-c", "cp -a /from/. /to/")
    if r.returncode != 0:
        raise Stop(f"the copy of {src} to {dst} failed: {(r.stderr or r.stdout or '').strip()[-200:]}")
    a, b = fingerprint(host, pin, src), fingerprint(host, pin, dst)
    if a != b:
        la, lb = a.splitlines(), b.splitlines()
        what = [w for w, x, y in (("number of files", la[:1], lb[:1]), ("bytes", la[1:2], lb[1:2]), ("sha256 list", la[2:], lb[2:])) if x != y]
        raise Stop(f"the copy {dst} of {src} differs in its {', '.join(what)}")


def _units_again(host, profile) -> str:
    return (f"; the {profile.name} units are started again" if host.restart(profile.units) == 0
            else f"; starting the {profile.name} units again failed: systemctl --user status")


def user_rebuild(stage, host, prober=None, now=_now, profile=STAGING, values=None) -> dict:
    """`rebuild`: the served release's database volume made again from its bundle, the old one kept as a quarantine copy (see the module's docstring). The
    site is never left without a database: a failed restore or probe puts the quarantine copy back into a fresh volume of the original name."""
    stage = pathlib.Path(stage)
    bad = secrets_problems(host.secrets, host.key, names=profile.secret_names)
    if bad:
        raise Stop("; ".join(bad))
    if not pathlib.Path(host.sops).is_file():
        raise Stop(f"no sops at {host.sops}: run orchestration/host/install_user_env.sh")
    entries = read_log(stage / DEPLOY_LOG)
    current = served_entry(entries)
    if current is None:
        raise Stop("nothing has been served from the deploy log yet: there is no volume to rebuild (`bundle` serves a release first)")
    values = host_served(profile) if values is None else values
    prober = prober or (lambda: probe(profile.probe_urls(values), attempts=18, connect=profile.probe_connect(values)))
    if not current.get("bundle") or not pathlib.Path(current["bundle"]).is_dir():
        raise Stop(f"the bundle folder of {current['tag']} ({current.get('bundle') or 'not recorded'}) is not on this host: copy the bundle back first")
    bundle = pathlib.Path(current["bundle"]).resolve()
    bad = bundle_problems(bundle)
    if bad:
        raise Stop("; ".join(bad))
    release = read_release(bundle)
    if release["tag"] != current["tag"] or release["run_id"] != current["run_id"]:
        raise Stop(f"the bundle folder holds {release['tag']} (run {release['run_id']}), not the served {current['tag']} (run {current['run_id']})")
    log(f"checking every file of {bundle} against MANIFEST.sha256", profile.name)
    bad = manifest_problems(bundle)
    if bad:
        raise Stop("the bundle does not hold its manifest: " + "; ".join(bad[:5]))
    pins = ensure_images(host, bundle, release)
    if pins != current["images"]:
        raise Stop(f"the bundle's images are not the pins served ({current['tag']}): rebuild restores the served release only")
    volume, basemap = current["volume"], current["basemap"]
    missing = [v for v in (volume, basemap) if not host.volume_exists(v)]
    if missing:
        raise Stop(f"the volume {', '.join(missing)} of the served {current['tag']} does not exist: nothing to quarantine")
    quarantine = quarantine_name(volume, now)
    if host.volume_exists(quarantine):
        raise Stop(f"the volume {quarantine} already exists: wait a minute")
    pin = pins["pgdt-pubdb"]
    log(f"stopping the units; {volume} goes to {quarantine}, then {current['tag']} is restored from {bundle}", profile.name)
    if host.stop(profile.units) != 0:
        raise Stop(f"the {profile.name} units could not be stopped (systemctl --user status): nothing was changed{_units_again(host, profile)}")
    try:
        holders = mounted_on(host, (volume,))
        if holders:
            raise Stop(f"{', '.join(holders)} still has the volume mounted: stop and remove that container (docker ps --all --filter volume=<volume>), then rebuild again")
        try:
            copy_volume(host, release, pin, volume, quarantine, profile)
        except Stop:
            host.docker("volume", "rm", quarantine)                        # the partial copy this run made; the original is untouched
            raise
        if host.docker("volume", "rm", volume).returncode != 0:
            raise Stop(f"docker could not remove {volume}; it and its quarantine copy {quarantine} are kept")
    except Stop as e:
        raise Stop(f"{e}; {volume} is untouched{_units_again(host, profile)}") from None
    entry = {"id": max(e.get("id", 0) for e in entries) + 1, "at": now(), "action": "rebuild", "tag": current["tag"], "commit": current["commit"],
             "run_id": current["run_id"], "images": pins, "volume": volume, "basemap": basemap, "bundle": str(bundle), "volume_state": "created",
             "quarantine": quarantine, "previous": current["id"]}
    existing = [v for v in (volume, basemap) if host.volume_exists(v)]
    made = [v for v in (volume, basemap) if v not in existing]
    try:
        fill_volumes(host, release, pin, volume, basemap, bundle / "snapshot", profile, existing, made)
        write_served(stage, entry, profile, values)
        code = host.restart(profile.units)
        ok, detail = (False, f"systemctl --user restart exited {code}") if code != 0 else prober()
        if not ok:
            raise Stop(f"the probe after the restore failed: {detail}")
    except Stop as e:
        reason = str(e)
        write_served(stage, current, profile, values)
        host.stop(profile.units)
        back = f"{quarantine} is put back into a fresh {volume}"
        try:
            if mounted_on(host, (volume,)):
                raise Stop(f"a container still mounts {volume}")
            if host.volume_exists(volume) and host.docker("volume", "rm", volume).returncode != 0:
                raise Stop(f"the new {volume} could not be removed")
            copy_volume(host, release, pin, quarantine, volume, profile)
            back += _units_again(host, profile)
        except Stop as e2:
            host.docker("volume", "rm", volume)
            back = f"putting {quarantine} back failed ({e2}); the {profile.name} units stay stopped and {quarantine} holds the original files"
        append_log(stage, dict(entry, outcome="failed", detail=reason))
        raise Stop(f"rebuild of {current['tag']} failed: {reason}; {back}") from None
    entry = dict(entry, outcome="served", detail=detail)
    append_log(stage, entry)
    log(f"{entry['tag']} is rebuilt on {profile.origin_in(values)}; the old volume is kept as {quarantine}; probe {detail}", profile.name)
    return entry


def user_rollback(stage, host, prober=None, now=_now, profile=STAGING, values=None) -> dict:
    """`rollback`: the release served before the current one, from the deploy log; nothing is loaded, restored or built. The profile's host values
    are read again (host_served when `values` is None): they are the host's, never the log's."""
    stage = pathlib.Path(stage)
    entries = read_log(stage / DEPLOY_LOG)
    target = rollback_target(entries)
    values = host_served(profile) if values is None else values
    prober = prober or (lambda: probe(profile.probe_urls(values), attempts=18, connect=profile.probe_connect(values)))
    current = served_entry(entries)
    for ref in target["images"].values():
        if not in_store(host, ref):
            raise Stop(f"{ref} of {target['tag']} is no longer in the local image store: deploy its bundle again instead")
    for v in (target["volume"], target["basemap"]):
        if not host.volume_exists(v):
            raise Stop(f"the volume {v} of {target['tag']} is gone: deploy its bundle again instead")
    entry = {"id": max(e.get("id", 0) for e in entries) + 1, "at": now(), "action": "rollback", "tag": target["tag"], "commit": target["commit"],
             "run_id": target["run_id"], "images": dict(target["images"]), "volume": target["volume"], "basemap": target["basemap"],
             "bundle": target.get("bundle", ""),
             "previous": target.get("previous"), "rolled_back_from": current["tag"]}
    return switch(stage, host, entry, current, prober, profile, values)


def verify_command(ref) -> list[str]:
    """The provenance verifier of `images`: GitHub's build attestation of the digest, from this repository's workflows. The one place to change for
    `cosign verify-attestation`."""
    return ["gh", "attestation", "verify", f"oci://{ref}", "--repo", ATTESTATION_REPO]


def healthz_check(origin=ORIGIN, fetch=None) -> tuple[bool, str]:
    """GET <origin>/healthz answers 200 with a body that is not empty, and the public copy (the API behind the proxy) answers 200: (ok, detail)."""
    if fetch is None:
        ctx = probes.unverified_context()

        def fetch(req, timeout):
            return urllib.request.urlopen(req, context=ctx, timeout=timeout)
    req = urllib.request.Request(origin + HEALTHZ, method="GET", headers={"User-Agent": promote.PROBE_AGENT})
    try:
        with fetch(req, timeout=promote.PROBE_TIMEOUT) as r:
            status, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        return False, f"{HEALTHZ} answered {e.code}"
    except OSError as e:
        return False, f"{origin + HEALTHZ}: {e.__class__.__name__}"
    if status != 200 or not body.strip():
        return False, f"{HEALTHZ} answered {status} with {'an empty body' if not body.strip() else f'{len(body)} bytes'}"
    ok, detail = probes.probe_urls((origin + promote.API_PROBE_PATH,), promote.PROBE_TIMEOUT, promote.PROBE_AGENT, fetch=fetch)
    return ok, f"{HEALTHZ} answered 200 with {len(body)} bytes; {promote.API_PROBE_PATH} {detail}"


def images_tag(api, web) -> str:
    """The tag of an `images` entry: names the pair of digests, so a rollback (which skips entries of the served tag) goes back past it."""
    return "img-" + hashlib.sha256(f"{api} {web}".encode()).hexdigest()[:12]


def pulled_by_digest(ref, repo_digests) -> bool:
    """Whether a pulled image is the one `ref` pins: one of its RepoDigests ends with the reference's @sha256:<manifest digest>. Docker's image Id is
    the config digest, which never equals the registry's manifest digest, so it cannot tell."""
    want = "@" + ref.split("@", 1)[1]
    return any(str(d).endswith(want) for d in repo_digests)


def in_store(host, ref) -> bool:
    """Whether the local store holds the image `ref` pins: a registry pull (`images`) by its RepoDigests, a loaded bundle image by its Id (with
    Docker's containerd image store, a loaded image's Id is the digest its pin names)."""
    if REGISTRY_REF.fullmatch(ref):
        return pulled_by_digest(ref, host.repo_digests(ref))
    return host.image_id(ref) == ref.split("@", 1)[1]


def user_images(stage, host, api, web, prober=None, now=_now, profile=STAGING) -> dict:
    """`images`: the API and web images of the served release swapped for registry images pinned by digest, each verified for its build provenance
    before anything is pulled; the database, its pin and its volumes stay as served. On a failed probe the previous pins are served again (switch)."""
    stage = pathlib.Path(stage)
    refs = {"pgdt-api": api, "pgdt-web": web}
    bad = [f"--{n[5:]} {r!r}" for n, r in refs.items() if not REGISTRY_REF.fullmatch(r or "")]
    if bad:
        raise Stop(f"{', '.join(bad)} is not a ghcr.io image pinned by @sha256:<digest>: a tag is never deployed")
    entries = read_log(stage / DEPLOY_LOG)
    current = served_entry(entries)
    if current is None:
        raise Stop("nothing has been served from the deploy log yet: `bundle` serves a release first; `images` keeps its database")
    if all(current["images"][n] == r for n, r in refs.items()):
        raise Stop("these two digests are already served: nothing to do")
    values = host_served(profile)
    prober = prober or (lambda: probe(attempts=18, check=lambda: healthz_check(profile.origin_in(values))))
    for n, ref in refs.items():
        ok, detail = host.verify(ref)
        if not ok:
            raise Stop(f"the build provenance of {ref} does not verify ({' '.join(verify_command(ref)[:3])}): nothing was pulled; {detail}")
        log(f"{n}: provenance verified for {ref}", profile.name)
    for ref in refs.values():
        if not host.pull(ref):
            raise Stop(f"docker pull {ref} failed: nothing was switched")
        if not in_store(host, ref):
            raise Stop(f"after docker pull, no RepoDigests entry of {ref} ends with @{ref.split('@', 1)[1]}: nothing was switched")
    entry = {"id": max(e.get("id", 0) for e in entries) + 1, "at": now(), "action": "images", "tag": images_tag(api, web), "commit": "",
             "run_id": "", "images": {**current["images"], **refs}, "volume": current["volume"], "basemap": current["basemap"],
             "bundle": current.get("bundle", ""), "previous": current["id"], "replaced": current["tag"]}
    return switch(stage, host, entry, current, prober, profile, values)


def user_show(stage, host, profile=STAGING) -> list[str]:
    """What is served (or that nothing is, and why), what a rollback would serve, and the profile's volumes neither uses (a deploy never removes
    one). Changes nothing."""
    entries = read_log(pathlib.Path(stage) / DEPLOY_LOG)
    now_served = served_entry(entries)
    last = tagged(entries)[-1] if tagged(entries) else None
    failed = [f"last {last['action']}: {last['tag']} failed at {last['at']}: {last.get('detail', '')}"] if last and last.get("outcome") == "failed" else []
    if now_served is None:
        if failed:
            return [f"served: nothing; the {profile.name} units were stopped, as there was no release before the one that failed", *failed]
        return ["served: nothing yet"]
    lines = [f"served: {now_served['tag']} ({now_served['commit'][:10]}, run {now_served['run_id']}), {now_served['action']} at {now_served['at']}, "
             f"volumes {now_served['volume']} and {now_served['basemap']}", *failed]
    lines += [f"  {n}: {ref}" for n, ref in now_served["images"].items()]
    keep = {now_served["volume"], now_served["basemap"]}
    try:
        target = rollback_target(entries)
        lines.append(f"rollback would serve: {target['tag']} ({target['commit'][:10]}), volumes {target['volume']} and {target['basemap']}")
        keep |= {target["volume"], target["basemap"]}
    except Stop as e:
        lines.append(f"rollback: {e}")
    found = [v for prefix in (profile.pub_volume_prefix, profile.basemap_volume_prefix) for v in host.volumes(prefix) if v not in keep]
    spare = [v for v in found if not QUARANTINE.search(v)]
    lines.append(f"other {profile.name} volumes (neither served nor the rollback target): " + (", ".join(spare) if spare else "none"))
    held = [v for v in found if QUARANTINE.search(v)]
    if held:
        lines.append(f"quarantine volumes (kept by `rebuild`; rule: {QUARANTINE_RULE}, removed by `expire`, which logs it): "
                     + ", ".join(f"{v} (expires {when.strftime('%Y-%m-%d %H:%MZ')})" if (when := quarantine_expiry(v)) else f"{v} (stamp does not parse: kept)"
                                 for v in held))
    return lines


def quarantine_stamp(volume) -> datetime.datetime | None:
    """The UTC time in a quarantine volume's name (never Docker's creation time), or None when the name does not end in a stamp that parses."""
    m = QUARANTINE.search(volume)
    if not m or m.end() != len(volume):
        return None
    try:
        return datetime.datetime.strptime(m.group()[len(QUARANTINE_INFIX):], QUARANTINE_STAMP).replace(tzinfo=datetime.UTC)
    except ValueError:
        return None


def quarantine_expiry(volume) -> datetime.datetime | None:
    stamp = quarantine_stamp(volume)
    return stamp + datetime.timedelta(days=QUARANTINE_KEEP_DAYS) if stamp else None


def user_expire(stage, host, apply=False, now=_now, profile=STAGING) -> list[dict]:
    """`expire`: the quarantine volumes under the profile's database prefix that are at least QUARANTINE_KEEP_DAYS old by their stamp, never the served
    entry's or the rollback target's, never one a container mounts, never one whose stamp does not parse. A dry run (the default) only lists them. More
    than QUARANTINE_EXPIRE_MAX selected: none is removed and Stop is raised. Each removal is `docker volume rm` (never prune, never --force) and one line
    of the deploy log. Returns the removals' log lines (with `apply`), else what would be removed."""
    stage = pathlib.Path(stage)
    entries = read_log(stage / DEPLOY_LOG)
    keep = set()
    if (cur := served_entry(entries)) is not None:
        keep |= {cur["volume"], cur["basemap"]}
        try:
            target = rollback_target(entries)
            keep |= {target["volume"], target["basemap"]}
        except Stop:
            pass
    at = datetime.datetime.strptime(now(), STAMP).replace(tzinfo=datetime.UTC)
    chosen = []
    for v in host.volumes(profile.pub_volume_prefix):
        stamp = quarantine_stamp(v)
        if not QUARANTINE.search(v) or v in keep:
            continue
        if stamp is None:
            log(f"{v} is kept: its stamp does not parse", profile.name)
        elif at - stamp < datetime.timedelta(days=QUARANTINE_KEEP_DAYS):
            log(f"{v} is kept: it expires {(stamp + datetime.timedelta(days=QUARANTINE_KEEP_DAYS)).strftime('%Y-%m-%d %H:%MZ')}", profile.name)
        elif holders := mounted_on(host, (v,)):
            log(f"{v} is kept: {', '.join(holders)} mounts it", profile.name)
        else:
            chosen.append({"volume": v, "stamp": stamp.strftime(QUARANTINE_STAMP), "age_days": (at - stamp).days})
    if len(chosen) > QUARANTINE_EXPIRE_MAX:
        raise Stop(f"{len(chosen)} quarantine volumes are selected, more than the breaker's {QUARANTINE_EXPIRE_MAX}: none is removed ({', '.join(c['volume'] for c in chosen)}); "
                   "look at them, then remove by hand with a line in the deploy log")
    if not apply:
        for c in chosen:
            log(f"dry run: {c['volume']} would be removed ({c['age_days']} days old; rule: {QUARANTINE_RULE})", profile.name)
        if not chosen:
            log("dry run: no quarantine volume is due", profile.name)
        return chosen
    stage.mkdir(parents=True, exist_ok=True)
    done = []
    for c in chosen:
        ok = host.docker("volume", "rm", c["volume"]).returncode == 0
        entry = {"id": max([e.get("id", 0) for e in entries] + [0]) + 1, "at": now(), "action": "expire", "outcome": "removed" if ok else "failed",
                 **c, "rule": QUARANTINE_RULE}
        append_log(stage, entry)
        entries.append(entry)
        done.append(entry)
        log(f"{c['volume']} {'removed' if ok else 'could not be removed'} ({c['age_days']} days old)", profile.name)
    if not chosen:
        log("no quarantine volume is due", profile.name)
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split(NL)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("deploy")
    d.add_argument("--sha", required=True)
    d.add_argument("--record", action="store_true", help="record a GitHub Deployment in `staging` (needs GITHUB_TOKEN and GITHUB_REPOSITORY)")
    d.add_argument("--summary", default="", help="a file the result is appended to (the job summary)")
    b = sub.add_parser("bundle", help="an environment on a user-space host (--environment): switch to a release bundle's digests and data (RUNBOOK, \"Staging on ESI\", \"Production on ESI\")")
    b.add_argument("--dir", required=True, help="the release bundle's folder on this host, e.g. ~/pgdt/staging/releases/<tag>")
    b.add_argument("--reuse-volume", action="store_true", help="production only: restore into a database volume that already exists and is not the served one (a failed deploy left it)")
    r = sub.add_parser("rollback", help="an environment on a user-space host: serve the release served before the current one, from the deploy log")
    s = sub.add_parser("show", help="an environment on a user-space host: what is served and what a rollback would serve; changes nothing")
    rb = sub.add_parser("rebuild", help="an environment on a user-space host: restore the served release's database volume from its bundle, keeping the old volume as a quarantine copy")
    ex = sub.add_parser("expire", help=f"an environment on a user-space host: remove the quarantine volumes at least {QUARANTINE_KEEP_DAYS} days old (a dry run unless --apply)")
    ex.add_argument("--apply", action="store_true", help=f"remove them (at most {QUARANTINE_EXPIRE_MAX}), each with a line in the deploy log; without it nothing is changed")
    im = sub.add_parser("images", help="staging on a user-space host: serve the API and web images by registry digest, each verified for its build provenance first")
    im.add_argument("--api", required=True, help="ghcr.io/<owner>/<name>@sha256:<digest> of the API image")
    im.add_argument("--web", required=True, help="ghcr.io/<owner>/<name>@sha256:<digest> of the web image")
    im.add_argument("--stage-dir", default=None, help=f"the served file and the deploy log (default {STAGE_DIR})")
    im.add_argument("--docker", default=DOCKER, help=f"rootless Docker's client (default {DOCKER}, else docker on PATH)")
    for p in (b, r, s, rb, ex):
        p.add_argument("--environment", choices=sorted(PROFILES), default=ENVIRONMENT,
                       help=f"the environment of this account (PROFILES; default {ENVIRONMENT}): its folder, units, secrets file, volumes and probe")
        p.add_argument("--stage-dir", default=None, help=f"the served file and the deploy log (default: the environment's, {STAGE_DIR} for staging)")
        p.add_argument("--docker", default=DOCKER, help=f"rootless Docker's client (default {DOCKER}, else docker on PATH)")
    a = ap.parse_args(argv)
    if a.cmd == "images":
        try:
            user_images(expand(a.stage_dir or STAGE_DIR), UserHost(docker=a.docker), a.api, a.web)
        except (Stop, digests.RecordError) as e:
            print(f"[{ENVIRONMENT}] STOP: {e}", file=sys.stderr, flush=True)
            return 1
        return 0
    if a.cmd in ("bundle", "rollback", "show", "rebuild", "expire"):
        profile = PROFILES[a.environment]
        stage = expand(a.stage_dir or profile.stage_dir)
        try:
            host = UserHost(docker=a.docker, secrets=profile.secrets)
            if a.cmd == "bundle":
                user_deploy(expand(a.dir), stage, host, profile=profile, reuse_volume=a.reuse_volume)
            elif a.cmd == "rollback":
                user_rollback(stage, host, profile=profile)
            elif a.cmd == "rebuild":
                user_rebuild(stage, host, profile=profile)
            elif a.cmd == "expire":
                if any(e["outcome"] == "failed" for e in user_expire(stage, host, apply=a.apply, profile=profile) if "outcome" in e):
                    return 1
            else:
                print(NL.join(user_show(stage, host, profile)))
        except (Stop, digests.RecordError) as e:
            print(f"[{profile.name}] STOP: {e}", file=sys.stderr, flush=True)
            return 1
        return 0
    gh = None
    if a.record:
        repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
        if not repo or not token:
            print("[staging] STOP: --record needs GITHUB_REPOSITORY and GITHUB_TOKEN (the workflow sets both)", file=sys.stderr)
            return 1
        gh = promote.GitHub(repo, token)
    try:
        rec = deploy(a.sha.strip().lower(), digests.records_dir(), Host(), gh, os.environ.get("RUN_URL", ""))
        state, detail = "served", f"Recorded in the environment `{ENVIRONMENT}` (task `{TASK}`)." if gh else "Not recorded (no --record)."
    except (Stop, digests.RecordError) as e:
        print(f"[staging] STOP: {e}", file=sys.stderr, flush=True)
        if a.summary:
            with open(a.summary, "a", encoding="utf-8") as f:
                f.write(f"### Staging at {a.sha[:10]}: not served{NL}{NL}{e}{NL}")
        return 1
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write(summary(rec, state, detail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
