#!/usr/bin/env python3
"""Production promotion as a record (#343): the release tag, the GitHub Deployment in the environment `production`, its status, its image digests, and the rollback.

    python conf/deploy/promote.py promote --tag grid-0.6.1 --sha <40-char commit>   # check, cut the annotated tag, record the deployment (in_progress) with its digests
    python conf/deploy/promote.py rollback                                          # record a redeploy of the previous successful digests, read from the records
    python conf/deploy/promote.py rollback --by-tag                                 # the same for a target recorded before digests (grid-0.6.0): by its tag
    python conf/deploy/promote.py finish --deployment-id <id> --outcome success     # record how the deploy step ended (success is probed first)
    python conf/deploy/promote.py status                                            # the recorded production deployments, newest first (read-only)

Run by .github/workflows/promote.yml with the job's token (GITHUB_TOKEN, GITHUB_REPOSITORY). It talks to the GitHub REST API, and it reads one host folder: the image
records of decision 0051, slice 2 (`conf/deploy/image_digests.py`, the folder PGDT_IMAGE_RECORDS names). It reads no checkout.

What it records and what it does not do. The members' site (8443) is the stack `pgdt_gateway_lan` on this host, started from a checkout of the release tag by
`conf/gateway/release_up.sh lan up` (compose.lan.yaml and env/lan.env; decision 0051, slice 1) with the operator's secrets file, which pins pgdt-api and pgdt-web by
digest. A GitHub job holds no secrets file, and the deploy is the Lead's step until the gated job of slice 4 (SO-10 B), so this script never changes the site: it
records the promotion, prints the exact host steps for the deploy (data-platform: promote.yml's deploy-svc, decision 0073), and records the result when `finish` is run. A recorded grid success needs the members' site to
answer the RUNBOOK's availability probe; any other finish says "not probed" in its status.

Re-running a failed deploy job is the retry (GitHub Actions' re-run of failed jobs). A deployment that has ended takes a new status only from a later attempt
(GITHUB_RUN_ATTEMPT) of the run (GITHUB_RUN_ID) that ended it: the status is appended, never rewritten, names its attempt, and links that attempt's log; the newest
terminal status is the outcome. A different run never writes over an ended deployment.

The digests (decision 0051, slice 5). A grid production record carries the pgdt-api and pgdt-web digests it deployed, in its payload (`images`). `promote` reads them
from the image record of the tag's commit, which the build workflow wrote when that commit merged; a commit with no record is refused, and so is a grid promotion
where PGDT_IMAGE_RECORDS is unset. `rollback` copies the digests of its target record, never builds and never asks for a value: it refuses a target that carries
none, and, when PGDT_IMAGE_RECORDS is set, a target whose digests are not the ones the image record of its commit names. A data-platform record carries no digests:
pgdt-svc's clone is moved to its tag (decision 0073), not served from these images.

The fallback for records made before digests. grid-0.6.0 was promoted on 2026-11-24 from a bundle built by hand, before the records carried digests, and its commit
has no image record. A rollback to such a record is refused unless it is asked for by tag (`--by-tag`, the workflow input `by_tag`): then it records `by_tag: true`
and prints the bundle steps (`sh load.sh` of $PGDT_RELEASE_DIR/<tag>, PGDT_IMAGE_TAG=<tag>, the pins emptied). Because such a tag predates compose.lan.yaml, the stack
is started from a clean checkout of the tag rolled back from. `--by-tag` is refused for a target that carries digests and for a product other than grid.

The checks before a tag is cut (decision 0026 point 2; the operator's charter, section 2):
  * the tag is `grid-X.Y.Z` or `data-platform-X.Y.Z` (the products the members' site and the data console serve; `estimate-X.Y.Z` is released by decision 0037,
    not promoted here), SemVer without a leading zero, and the next version (X.Y.Z+1, X.Y+1.0 or X+1.0.0) of that product's newest release: the highest of its
    tags and of the entries `## [<product>-X.Y.Z]` of its changelog as the oldest commit of the history that touches it holds it. In a repository made afresh
    that commit is the root, which holds no tag but carries the changelog of every release before it: the changelog is the floor, so no number is cut twice
    (an entry merged before the cut-over and never promoted is below the floor too: it gets the next version). A product with neither a tag nor such an entry
    may start at any version. Every list is read 100 a page to its end; a list that could not be read to its end is a refusal;
  * a tag is never moved: an existing tag on another commit is refused, and an existing tag that already has a recorded deployment is refused (a new build is the
    next version; `rollback` redeploys a recorded one). An existing tag on the same commit with no deployment is picked up again (a run that cut the tag and failed
    before the record);
  * the commit is on main, the product's changelog at that commit has the entry `## [<tag>]`, and staging served that commit: a staging deployment record (environment
    `staging`, task `deploy:images`, written by conf/deploy/staging_deploy.py after its probe; decision 0051, slice 3) of the commit ends in success (the build walked on 18443).

The rollback target is read from the records, never typed: the newest recorded deployment is the current one; the target is the newest earlier deployment of the
same product that succeeded, whose tag differs from the current one's and was never rolled back from. A second rollback therefore goes one release further back.
Slice 4's gated job calls record_rollback and starts the stack with release_env and release_checkout of its plan; until then the Lead runs the printed steps.
"""
import argparse
import base64
import importlib.util
import ipaddress
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ENVIRONMENT = "production"
STAGING_ENVIRONMENT, STAGING_TASK = "staging", "deploy:images"      # the staging deployment record (conf/deploy/staging_deploy.py)
TASKS = ("promote", "rollback")
TERMINAL = ("success", "failure", "error")
TAG = re.compile(r"^(grid|data-platform)-(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
ANY_PRODUCT_TAG = re.compile(r"^(grid|data-platform|estimate)-([0-9]+)\.([0-9]+)\.([0-9]+)$")
SHA = re.compile(r"^[0-9a-f]{40}$")
RUN_LOG = re.compile(r"/actions/runs/([0-9]+)(?:/attempts/([0-9]+))?/?$")     # a status's log_url: the run, and the attempt, that wrote it
# The members' site's availability probe, as RUNBOOK.md "Service levels" gives it (read-only). API_PROBE_PATH is the API's unauthenticated path; the
# five-minute probe (orchestration/availability_ping.py, check members-api) asks it too, and staging_deploy.py asks PROBE_PATHS on staging. The site's
# address is a fact of the host, never written in the repository: the host setting MEMBERS_SITE_SETTING gives it (conf/deploy/host.env.template, read by
# dt/paths.py). Unset, there is no probe, so no grid finish is recorded as a success.
MEMBERS_SITE_SETTING, MEMBERS_PORT = "PGDT_MEMBERS_SITE_ADDRESS", 8443
API_PROBE_PATH = "/api/v1/copy"
PROBE_PATHS = (API_PROBE_PATH, "/auth/realms/pgdt/protocol/openid-connect/auth?client_id=pgdt-web")
PROBE_TIMEOUT, PROBE_AGENT = 15, "pgdt-promote"
API = "https://api.github.com"
PER_PAGE = 100
MAX_PAGES = 20
HERE = pathlib.Path(__file__).resolve().parent
PROBES = HERE.parents[1] / "orchestration" / "availability_ping.py"
HOST_PATHS = HERE.parents[1] / "dt" / "paths.py"
# What the members' stack runs (compose.lan.yaml: the API, and the proxy with the web build); pgdt-pubdb is not part of it. Only grid deploys these images.
IMAGES = ("pgdt-api", "pgdt-web")
PIN_VARS = {"pgdt-api": "PGDT_API_IMAGE", "pgdt-web": "PGDT_WEB_IMAGE"}
DIGEST_PRODUCTS = ("grid",)
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
RECORDS_ENV = "PGDT_IMAGE_RECORDS"
RELEASE_UP = "PGDT_ENV_DIR=<folder of secrets files> ./conf/gateway/release_up.sh lan up"


class Refused(Exception):
    """A check said no. Nothing has been written when this is raised."""


def read_pages(fetch, max_pages=MAX_PAGES, per_page=PER_PAGE):
    """Concatenate fetch(1), fetch(2), ... until a page is shorter than per_page. If the last page allowed is still full, the list may go on: Refused."""
    out = []
    for page in range(1, max_pages + 1):
        batch = fetch(page)
        out += batch
        if len(batch) < per_page:
            return out
    raise Refused(f"page {max_pages} of a list was full and page {max_pages + 1} was not read: the list may be incomplete, so nothing is decided from it")


# ---- the rules (pure; the tests call these) ----

def parse_tag(tag):
    """(product, (x, y, z)) of a release tag this workflow may cut, or Refused."""
    m = TAG.fullmatch(tag or "")
    if not m:
        raise Refused(f"{tag!r} is not a release tag of the form grid-X.Y.Z or data-platform-X.Y.Z (SemVer, no leading zero; decision 0026)")
    return m.group(1), (int(m.group(2)), int(m.group(3)), int(m.group(4)))


def product_of(tag):
    m = ANY_PRODUCT_TAG.fullmatch(tag or "")
    return m.group(1) if m else None


def check_sha(sha):
    if not SHA.fullmatch(sha or ""):
        raise Refused(f"{sha!r} is not a full 40-character lower-case commit sha")


def changelog_releases(text):
    """The release names of a changelog's entries, `## [<product>-X.Y.Z]` (not `## [Unreleased]`), in the file's order."""
    return re.findall(r"^## \[([a-z-]+-[0-9]+\.[0-9]+\.[0-9]+)\]", text or "", re.M)


def check_version_is_next(tag, existing_tags, first_changelog=None):
    """The new tag must be the next SemVer of its product's newest release: X.Y.(Z+1), X.(Y+1).0 or (X+1).0.0. The newest release is the highest of the product's
    other tags and of the entries of its changelog as the repository's history first holds it (first_changelog; GitHub.first_file), the floor where the tags are
    missing. That changelog's entries were released before the history began, the tag's own included if it is there. With neither, any version."""
    product, version = parse_tag(tag)
    older = []
    for names, source in (([n for n in existing_tags if n != tag], "a tag"),
                          (changelog_releases(first_changelog), f"an entry of docs/changelog/{product}.md as the repository's history first holds it")):
        for name in names:
            m = ANY_PRODUCT_TAG.fullmatch(name)
            if m and m.group(1) == product:
                older.append(((int(m.group(2)), int(m.group(3)), int(m.group(4))), name, source))
    if older:
        (x, y, z), top, source = max(older)
        allowed = [(x, y, z + 1), (x, y + 1, 0), (x + 1, 0, 0)]
        names = ", ".join(f"{product}-{a}.{b}.{c}" for a, b, c in allowed)
        if version <= (x, y, z):
            raise Refused(f"{tag} is at or below {top}, the newest {product} release ({source}): a number is never cut twice or below the newest "
                          f"(decision 0026); the next version is one of {names}")
        if version not in allowed:
            raise Refused(f"{tag} is not the next version after {top}, the newest {product} release ({source}): it is one of {names}")


def changelog_has_entry(text, tag):
    return re.search(r"^## \[" + re.escape(tag) + r"\]", text or "", re.M) is not None


def images_of_record(rec):
    """{pgdt-api: digest, pgdt-web: digest} of an image record (conf/deploy/image_digests.py), which was checked when it was read."""
    return {n: rec["images"][n]["digest"] for n in IMAGES}


def images_of(deployment):
    """The digests a production record carries, or None when it carries none (a record made before slice 5, or a data-platform one). A payload that names them in
    any other form is Refused: a record that cannot be read is never taken as one with no digests."""
    images = (deployment.get("payload") or {}).get("images")
    if images is None:
        return None
    if not isinstance(images, dict) or set(images) != set(IMAGES) or not all(DIGEST.fullmatch(str(images[n])) for n in IMAGES):
        raise Refused(f"deployment {deployment.get('id')} ({deployment.get('ref')}) names its images as {images!r}, not as pgdt-api and pgdt-web sha256 digests")
    return dict(images)


def pins(images):
    """The env-file lines that pin the members' stack to these digests, in the form image_digests.py prints."""
    return {PIN_VARS[n]: f"{n}@{images[n]}" for n in IMAGES}


def plan_promote(tag, sha, *, existing_tags, on_main, changelog_text, staging_ok, deployments, image_record=None, first_changelog=None):
    """What `promote` will do, or Refused. existing_tags maps each tag name to the commit it points to (None when not read). image_record is the image record of
    the sha (as image_digests.read returns it), or None when there is none; a grid promotion needs one. first_changelog is the product's changelog as the
    history first holds it (GitHub.first_file), the floor of check_version_is_next."""
    product, _ = parse_tag(tag)
    check_sha(sha)
    create_tag = True
    if tag in existing_tags:
        at = existing_tags[tag]
        if at != sha:
            raise Refused(f"{tag} already exists on {str(at)[:10]}, not {sha[:10]}: tags are immutable (decision 0026); cut the next version")
        if any(d["ref"] == tag for d in recorded(deployments)):
            raise Refused(f"{tag} already has a recorded production deployment: a new build is the next version, and `rollback` redeploys a recorded tag")
        create_tag = False
    else:
        check_version_is_next(tag, existing_tags, first_changelog)
    if not on_main:
        raise Refused(f"{sha[:10]} is not on main: a release tag goes only on a main commit (decision 0026 point 2)")
    if not changelog_has_entry(changelog_text, tag):
        raise Refused(f"docs/changelog/{product}.md at {sha[:10]} has no entry `## [{tag}]`: the entry comes first (decision 0026 point 5)")
    if not staging_ok:
        raise Refused(f"staging has no successful deployment record of {sha[:10]}: promote only a build that was served and walked on 18443 "
                      "(the deploy job of build_images.yml records it)")
    plan ={"action": "promote", "tag": tag, "sha": sha, "product": product, "create_tag": create_tag}
    if product in DIGEST_PRODUCTS:
        if image_record is None:
            raise Refused(f"{sha[:10]} has no image record: the build workflow (build_images.yml) never built that commit, so there is no digest to promote "
                          "(decision 0051, slices 2 and 5). Promote a main commit whose build ran")
        if image_record.get("commit") != sha:
            raise Refused(f"the image record read for {sha[:10]} is the record of {str(image_record.get('commit'))[:10]}")
        plan["images"] = images_of_record(image_record)
    return plan


def ended_by(deployment):
    """The newest terminal status of a deployment, or None while it is pending; `inactive` and `in_progress` are not terminal."""
    terminal = [s for s in deployment.get("statuses") or [] if s.get("state") in TERMINAL]
    return max(terminal, key=lambda s: (s.get("created_at") or "", s.get("id") or 0)) if terminal else None


def outcome(deployment):
    """success, failure or pending: the newest terminal status wins (a later attempt's status follows an earlier one's); `inactive` is ignored."""
    newest = ended_by(deployment)
    if newest is None:
        return "pending"
    return "success" if newest["state"] == "success" else "failure"


def run_of(status):
    """(run id, attempt) of the workflow run that wrote a status, read from its log_url (`.../actions/runs/<id>/attempts/<n>`). A status written before the
    attempt was recorded names the run alone: attempt 1. None when the log_url names no run."""
    m = RUN_LOG.search(status.get("log_url") or "")
    return (int(m.group(1)), int(m.group(2) or 1)) if m else None


def current_run(environ=None):
    """(GITHUB_RUN_ID, GITHUB_RUN_ATTEMPT) of the job running this script, or None outside Actions."""
    env = os.environ if environ is None else environ
    try:
        return int(env["GITHUB_RUN_ID"]), int(env.get("GITHUB_RUN_ATTEMPT") or 1)
    except (KeyError, ValueError):
        return None


def attempt_url(run_url, run):
    """The log URL of this attempt of the run: GitHub's page of that attempt, which run_of reads back."""
    return f"{run_url.rstrip('/')}/attempts/{run[1]}" if run_url and run else run_url


def staging_served(deployments, sha):
    """Whether a staging deployment record of this commit ended in success (its newest terminal status). Actions' own deployments (task `deploy`) do not count."""
    return any(d.get("environment") == STAGING_ENVIRONMENT and d.get("task") == STAGING_TASK and d.get("sha") == sha and outcome(d) == "success" for d in deployments)


def recorded(deployments):
    """This workflow's own records (task promote or rollback in `production`), newest first. Actions' own deployment of the job's environment is not one."""
    mine = [d for d in deployments if d.get("task") in TASKS and d.get("environment") == ENVIRONMENT]
    return sorted(mine, key=lambda d: (d.get("created_at") or "", d.get("id") or 0), reverse=True)


def plan_rollback(deployments, read_record=None, by_tag=False):
    """The rollback target and what to redeploy, or Refused. The target is the previous successful record (the module's text); a grid target's digests are copied
    from its record. read_record(sha) gives the image record of a commit (None when it has none); read_record is None when PGDT_IMAGE_RECORDS is unset, and then
    the digests are not compared with the image records. by_tag is the fallback for a target recorded before digests (grid-0.6.0)."""
    recs = recorded(deployments)
    if not recs:
        raise Refused("there is no recorded production deployment to roll back")
    current = recs[0]
    product = product_of(current["ref"])
    rolled_back_from = {(d.get("payload") or {}).get("rolled_back_from_tag") for d in recs if d.get("task") == "rollback"}
    rolled_back_from.add(current["ref"])
    target = next((d for d in recs[1:] if product_of(d["ref"]) == product and d["ref"] not in rolled_back_from and outcome(d) == "success"), None)
    if target is None:
        raise Refused(f"no earlier successful {product} deployment to roll back to from {current['ref']}")
    plan = {"action": "rollback", "tag": target["ref"], "sha": target["sha"], "product": product,
            "rolled_back_from": current["id"], "rolled_back_from_tag": current["ref"], "target_deployment": target["id"]}
    if product not in DIGEST_PRODUCTS:
        if by_tag:
            raise Refused(f"by_tag is the fallback for grid records made before digests; a {product} record carries no digests and is rolled back without it")
        return plan
    images = images_of(target)
    if images is None:
        if not by_tag:
            raise Refused(f"{target['ref']} (deployment {target['id']}) carries no image digests: it was recorded before production records carried them "
                          "(decision 0051, slice 5). Roll back to it by its tag, from its release bundle, with the explicit fallback: rollback with by_tag")
        plan["by_tag"] = True
        return plan
    if by_tag:
        raise Refused(f"{target['ref']} (deployment {target['id']}) carries its digests, so it is redeployed by digest: run rollback without by_tag")
    if read_record is not None:
        rec = read_record(target["sha"])
        if rec is None:
            raise Refused(f"the digests of {target['ref']} (deployment {target['id']}) are not in the image records: {RECORDS_ENV} holds no record of "
                          f"{target['sha'][:10]}")
        named = images_of_record(rec)
        for n in IMAGES:
            if named[n] != images[n]:
                raise Refused(f"{n} {images[n]} of deployment {target['id']} is not in the image records: the record of {target['sha'][:10]} names {named[n]}")
    plan["images"] = images
    return plan


def plan_finish(deployments, deployment_id, result, probe=None, run=None):
    """The status `finish` records. A success is recorded only when the probe answered (grid: the members' site); otherwise Refused.

    run is (run id, attempt) of the job finishing (current_run). A pending deployment is finished by any run (grid's finish is its own dispatch). An ended one
    takes a new status only from a later attempt of the run that ended it: re-running a failed deploy job is the retry, and its status is appended after the
    earlier attempt's, never in its place. Any other run, the same attempt again, or a caller outside Actions is Refused."""
    if result not in ("success", "failure"):
        raise Refused(f"outcome must be success or failure, not {result!r}")
    d = next((d for d in recorded(deployments) if d["id"] == deployment_id), None)
    if d is None:
        raise Refused(f"deployment {deployment_id} is not a recorded production promotion or rollback")
    ended = ended_by(d)
    if ended is not None:
        by = run_of(ended)
        if run is None or by is None or by[0] != run[0] or by[1] >= run[1]:
            who = f"run {by[0]} attempt {by[1]}" if by else "a status that names no run"
            raise Refused(f"deployment {deployment_id} ({d['ref']}) already ended as {outcome(d)} ({who}): only a later attempt of that run (re-run its failed "
                          "jobs) records its result again; otherwise promote again or roll back")
    note = "; not probed"
    if result == "success" and product_of(d["ref"]) == "grid":
        ok, detail = probe() if probe else (False, "no probe was run")
        if not ok:
            raise Refused(f"the members' site did not answer the availability probe ({detail}): nothing recorded. Look at the site, then run finish with outcome failure if it is down")
        note = f"; probe {detail}"
    if run:
        note += f"; attempt {run[1]}"
    return {"action": "finish", "deployment_id": deployment_id, "tag": d["ref"], "state": result, "follows": ended and ended["state"],
            "description": f"{d['task']} of {d['ref']}: {result}{note}"[:140]}


def release_env(plan):
    """What the lan secrets file holds for this deploy, in order: the tag, and the pins by digest, or the pins emptied for a deploy by tag (a pin wins over the
    tag). Slice 4's job sets the same values."""
    env = {"PGDT_IMAGE_TAG": plan["tag"]}
    env.update(pins(plan["images"]) if plan.get("images") else {PIN_VARS[n]: "" for n in IMAGES})
    return env


def release_checkout(plan):
    """The tag whose clean checkout starts the stack: the deployed tag, except for a rollback by tag, whose tag predates compose.lan.yaml and env/lan.env."""
    return plan["rolled_back_from_tag"] if plan.get("by_tag") else plan["tag"]


def deploy_steps(plan, deployment_id):
    """The host steps for the deploy, which this job does not run (the Lead's step until slice 4, SO-10 B)."""
    tag, sha = plan["tag"], plan["sha"]
    finish = f"Actions > promote > Run workflow: action finish, deployment_id {deployment_id}, outcome success or failure"
    if plan["product"] == "grid":
        values = "; ".join(f"`{k}={v}`" for k, v in release_env(plan).items())
        start = f"From a clean checkout of {release_checkout(plan)} (not the main checkout, not a copy of conf/gateway): `{RELEASE_UP}`."
        if plan.get("by_tag"):
            steps = [f"{tag} was recorded before production records carried digests: it is redeployed by its tag, from its release bundle (the fallback; RUNBOOK).",
                     f"On the host: `cd \"$PGDT_RELEASE_DIR/{tag}\" && sh load.sh` (PGDT_RELEASE_DIR is the release folder of the host env file, "
                     f"conf/deploy/host.env.template; checks MANIFEST.sha256, loads the images tagged {tag}).",
                     f"In the lan secrets file ($PGDT_ENV_DIR/lan.secrets.env), replacing any earlier values: {values}.",
                     start + f" {tag} carries no compose.lan.yaml, so the stack definition is the one of {release_checkout(plan)} and only the images are {tag}'s."]
        else:
            steps = [f"Nothing is built: the images were built once when {sha[:10]} merged and are in this host's image store "
                     f"(`python conf/deploy/image_digests.py show --sha {sha}`).",
                     f"In the lan secrets file ($PGDT_ENV_DIR/lan.secrets.env), replacing any earlier values: {values}.",
                     start]
        return steps + ["Probe it (RUNBOOK.md, Service levels): both availability URLs answer 200.",
                        finish + " (success is recorded only when the probe answers)."]
    return [
        f"pgdt-svc's deploy job (promote.yml deploy-svc, decision 0073; the Lead's companion pull request adds it) puts its clone at {tag} and records the outcome.",
        "If that job fails, re-run its failed jobs: the later attempt records its result after the failure.",
        f"Only when that job recorded none (RUNBOOK, \"Deploying to an ESI account\"): {finish}.",
    ]


def deployment_body(plan, run_url):
    """The production record as GitHub stores it. The payload carries the digests (grid), or by_tag for the fallback, so a later rollback reads them back."""
    payload = {k: plan[k] for k in ("tag", "sha", "product", "images", "by_tag", "rolled_back_from", "rolled_back_from_tag", "target_deployment") if k in plan}
    payload["run_url"] = run_url
    how = " by digest" if plan.get("images") else (" by tag" if plan.get("by_tag") else "")
    return {"ref": plan["tag"], "task": plan["action"], "environment": ENVIRONMENT, "production_environment": True,
            "transient_environment": False, "auto_merge": False, "required_contexts": [], "payload": payload,
            "description": f"{plan['action']} {plan['tag']} ({plan['sha'][:10]}){how}"}


# ---- GitHub (the job's token) ----

class GitHub:
    def __init__(self, repo, token, opener=None):
        self.repo, self.token = repo, token
        self.opener = opener or urllib.request.urlopen

    def call(self, method, path, body=None, ok_missing=False):
        url = path if path.startswith("http") else f"{API}/repos/{self.repo}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "pgdt-promote"})
        try:
            with self.opener(req) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if ok_missing and e.code == 404:
                return None
            raise RuntimeError(f"{method} {path}: HTTP {e.code} {e.read()[:300]!r}") from e

    def paged(self, path, max_pages=MAX_PAGES):
        """Every item of a list endpoint, 100 a page. A full last page that could not be followed is a refusal, never a short list."""
        return read_pages(lambda page: self.call("GET", f"{path}{'&' if '?' in path else '?'}per_page={PER_PAGE}&page={page}") or [], max_pages)

    def tags(self):
        """Every tag name, mapped to None (the commit is read only for the tag in question)."""
        return {r["ref"][len("refs/tags/"):]: None for r in self.paged("/git/matching-refs/tags/")}

    def tag_commit(self, tag):
        ref = self.call("GET", f"/git/ref/tags/{urllib.parse.quote(tag)}", ok_missing=True)
        if ref is None:
            return None
        obj = ref["object"]
        while obj["type"] == "tag":
            obj = self.call("GET", f"/git/tags/{obj['sha']}")["object"]
        return obj["sha"]

    def on_main(self, sha):
        cmp = self.call("GET", f"/compare/main...{sha}", ok_missing=True)
        return bool(cmp) and cmp.get("status") in ("behind", "identical")

    def file_at(self, path, sha):
        f = self.call("GET", f"/contents/{path}?ref={sha}", ok_missing=True)
        return base64.b64decode(f["content"]).decode("utf-8") if f and f.get("content") else None

    def first_file(self, path, sha):
        """The file as the oldest commit of sha's history that touches it holds it (in a repository made afresh, the root), or None when none does."""
        commits = self.paged(f"/commits?sha={sha}&path={urllib.parse.quote(path)}")
        return self.file_at(path, commits[-1]["sha"]) if commits else None

    def staging_ok(self, sha):
        deps = self.paged(f"/deployments?environment={STAGING_ENVIRONMENT}&task={urllib.parse.quote(STAGING_TASK)}&sha={sha}")
        for d in deps:
            d["statuses"] = self.paged(f"/deployments/{d['id']}/statuses")
        return staging_served(deps, sha)

    def deployments(self):
        out = [d for d in self.paged(f"/deployments?environment={ENVIRONMENT}") if d.get("task") in TASKS]
        for d in out:
            d["statuses"] = self.paged(f"/deployments/{d['id']}/statuses")
        return out

    def create_tag(self, tag, sha, message):
        obj = self.call("POST", "/git/tags", {"tag": tag, "message": message, "object": sha, "type": "commit"})
        self.call("POST", "/git/refs", {"ref": f"refs/tags/{tag}", "sha": obj["sha"]})

    def create_deployment(self, plan, run_url):
        d = self.call("POST", "/deployments", deployment_body(plan, run_url))
        if "id" not in d:
            raise RuntimeError(f"the deployment was not created: {d}")
        return d["id"]

    def set_status(self, deployment_id, state, description, run_url):
        self.call("POST", f"/deployments/{deployment_id}/statuses",
                  {"state": state, "description": description[:140], "log_url": run_url, "environment": ENVIRONMENT})


def load_probes():
    """orchestration/availability_ping.py, the one probe module (the concern service_probes). Loading it sends nothing."""
    spec = importlib.util.spec_from_file_location("availability_ping", PROBES)
    if spec is None or spec.loader is None:
        raise Refused("orchestration/availability_ping.py cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def members_probe(environ=None):
    """The probe's URLs on the members' site, https://<address>:MEMBERS_PORT<path>, the address from the host setting MEMBERS_SITE_SETTING (dt/paths.py,
    loaded by its file: the environment, then the host env file). Refused when it is unset or not one IPv4 address: there is no default."""
    spec = importlib.util.spec_from_file_location("pgdt_host_paths", HOST_PATHS)
    if spec is None or spec.loader is None:
        raise Refused("dt/paths.py cannot be loaded")
    paths = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(paths)
    address = paths.setting(MEMBERS_SITE_SETTING, required=False, environ=environ)
    if not address:
        raise Refused(f"the host setting {MEMBERS_SITE_SETTING} (the members' site's address; conf/deploy/host.env.template) is not set for this runner's "
                      "account, so the members' site cannot be probed")
    try:
        ok = str(ipaddress.IPv4Address(address)) == address
    except ValueError:
        ok = False
    if not ok:
        raise Refused(f"the host setting {MEMBERS_SITE_SETTING} is not one IPv4 address, so the members' site cannot be probed")
    return tuple(f"https://{address}:{MEMBERS_PORT}{p}" for p in PROBE_PATHS)


def probe_members(urls=None, opener=None):
    """RUNBOOK's availability probe: every URL answers 200 within PROBE_TIMEOUT s, through the probe module's probe_urls; the URLs are members_probe()'s
    unless a test gives its own. The site's certificate is the LAN one, so it is not verified (curl -k in the RUNBOOK). opener(request) opens a request
    when a test gives its own. An unset address is (False, why): the probe did not answer, so nothing is recorded as a success."""
    if urls is None:
        try:
            urls = members_probe()
        except Refused as e:
            return False, str(e)
    fetch = None if opener is None else (lambda req, timeout: opener(req))
    return load_probes().probe_urls(urls, PROBE_TIMEOUT, PROBE_AGENT, fetch=fetch)


def as_app_tag_command(tag, sha, message):
    """What the operator runs from the main checkout when the job's token may not create the tag (decision 0026: the operator tags; GitHub writes go through
    as_app.py, with PGDT_APP_KEY set as for every as_app call). The tag is made locally first; only the push writes to GitHub."""
    return (f'git fetch origin main && git tag -a {tag} {sha} -m "{message}"\n'
            f"python -I governance/as_app.py -- git push origin refs/tags/{tag}")


# ---- the image records of this host (decision 0051, slice 2) ----

def load_image_digests():
    spec = importlib.util.spec_from_file_location("image_digests", HERE / "image_digests.py")
    if spec is None or spec.loader is None:
        raise Refused("conf/deploy/image_digests.py cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def host_record_reader(environ=None, mod=None):
    """read(sha) over the folder PGDT_IMAGE_RECORDS names: the image record of a commit, or None when it has none. None instead of a reader when the variable
    is unset. A folder or a record that does not hold is Refused, never taken as no record."""
    env = os.environ if environ is None else environ
    if not env.get(RECORDS_ENV):
        return None
    mod = mod or load_image_digests()
    try:
        folder = mod.records_dir(env)
    except mod.RecordError as e:
        raise Refused(str(e)) from None

    def read(sha):
        try:
            return mod.read(folder, sha)
        except mod.RecordError as e:
            raise Refused(f"the image record of {sha[:10]} does not hold: {e}") from None
    return read


# ---- the commands ----

def summary(lines):
    text = "\n".join(lines) + "\n"
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def record(gh, plan, run_url):
    deployment_id = gh.create_deployment(plan, run_url)
    if os.environ.get("GITHUB_OUTPUT"):                   # the step's outputs, which promote.yml's deploy-svc reads (decision 0073)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"deployment_id={deployment_id}\nproduct={plan['product']}\ntag={plan['tag']}\n")
    gh.set_status(deployment_id, "in_progress", f"{plan['action']} of {plan['tag']} recorded; deploy step on the host", run_url)
    lines = [f"## {plan['action']} {plan['tag']} ({plan['sha']})", "", f"Recorded deployment {deployment_id} in `{ENVIRONMENT}`, status in_progress.", ""]
    if plan["action"] == "rollback":
        lines += [f"Rolls back {plan['rolled_back_from_tag']} (deployment {plan['rolled_back_from']}) to {plan['tag']} (deployment {plan['target_deployment']}).", ""]
    if plan["product"] in DIGEST_PRODUCTS:
        what = "The digests this record carries" if plan.get("images") else "By tag, the fallback: this record carries no digests"
        lines += [f"{what}. The lan secrets file holds:", "", "```"] + [f"{k}={v}" for k, v in release_env(plan).items()] + ["```", "",
                  f"Then, from a clean checkout of {release_checkout(plan)}:", "", "```", RELEASE_UP, "```", ""]
    lines +=["The deploy step, which this job does not run:", ""] + [f"{i}. {s}" for i, s in enumerate(deploy_steps(plan, deployment_id), 1)]
    summary(lines)
    return deployment_id


def cmd_promote(gh, tag, sha, run_url, read_record=None):
    product, _ = parse_tag(tag)
    check_sha(sha)
    image_record = None
    if product in DIGEST_PRODUCTS:
        if read_record is None:
            raise Refused(f"{RECORDS_ENV} is not set on this runner: a grid promotion records the digests of its commit's image record, so it runs where the "
                          "records are (the runner that builds them)")
        image_record = read_record(sha)
    tags = gh.tags()
    if tag in tags:
        tags[tag] = gh.tag_commit(tag)
    changelog = f"docs/changelog/{product}.md"
    plan = plan_promote(tag, sha, existing_tags=tags, on_main=gh.on_main(sha), changelog_text=gh.file_at(changelog, sha),
                        staging_ok=gh.staging_ok(sha), deployments=gh.deployments(), image_record=image_record,
                        first_changelog=None if tag in tags else gh.first_file(changelog, sha))
    if plan["create_tag"]:
        message = f"{tag}: promoted to production from {sha[:10]} (#1772)"
        try:
            gh.create_tag(tag, sha, message)
        except RuntimeError as e:
            summary([f"The job's token could not create {tag} ({e}).", "", "Run from the main checkout, then dispatch this workflow again with the same inputs:", "",
                     "```", as_app_tag_command(tag, sha, message), "```"])
            return 3
    return 0 if record(gh, plan, run_url) else 1


def record_rollback(gh, run_url, read_record=None, by_tag=False):
    """Resolve the rollback from the records and record it: (plan, deployment id). The plan names what to redeploy (release_env, release_checkout); slice 4's
    gated job calls this, then starts the stack with those values."""
    plan = plan_rollback(gh.deployments(), read_record=read_record, by_tag=by_tag)
    return plan, record(gh, plan, run_url)


def cmd_rollback(gh, run_url, read_record=None, by_tag=False):
    record_rollback(gh, run_url, read_record, by_tag)
    return 0


def cmd_finish(gh, deployment_id, result, run_url, run=None):
    plan = plan_finish(gh.deployments(), deployment_id, result, probe=probe_members, run=run)
    gh.set_status(deployment_id, plan["state"], plan["description"], attempt_url(run_url, run))
    after = f" (after the earlier attempt's {plan['follows']})" if plan["follows"] else ""
    summary([f"Deployment {deployment_id} ({plan['tag']}): {plan['description']}{after}"])
    return 0


def cmd_status(gh):
    rows = [{"id": d["id"], "task": d["task"], "tag": d["ref"], "sha": d["sha"], "created_at": d["created_at"], "outcome": outcome(d),
             "images": (d.get("payload") or {}).get("images"), "by_tag": bool((d.get("payload") or {}).get("by_tag"))} for d in recorded(gh.deployments())]
    print(json.dumps(rows, indent=1))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("promote")
    p.add_argument("--tag", required=True)
    p.add_argument("--sha", required=True)
    r = sub.add_parser("rollback")
    r.add_argument("--by-tag", action="store_true", help="only for a grid target recorded before digests (grid-0.6.0): redeploy it by its tag")
    f = sub.add_parser("finish")
    f.add_argument("--deployment-id", type=int, required=True)
    f.add_argument("--outcome", required=True, choices=("success", "failure"))
    sub.add_parser("status")
    args = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        sys.exit("[promote] GITHUB_REPOSITORY and GITHUB_TOKEN must be set (the workflow sets both)")
    gh = GitHub(repo, token)
    run_url = os.environ.get("RUN_URL", "")
    try:
        if args.cmd == "promote":
            return cmd_promote(gh, args.tag.strip(), args.sha.strip().lower(), run_url, read_record=host_record_reader())
        if args.cmd == "rollback":
            return cmd_rollback(gh, run_url, read_record=host_record_reader(), by_tag=args.by_tag)
        if args.cmd == "finish":
            return cmd_finish(gh, args.deployment_id, args.outcome, run_url, run=current_run())
        return cmd_status(gh)
    except Refused as e:
        summary([f"REFUSED: {e}"])
        return 2


if __name__ == "__main__":
    sys.exit(main())
