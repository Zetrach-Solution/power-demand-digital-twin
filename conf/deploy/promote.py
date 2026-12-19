#!/usr/bin/env python3
"""Production promotion as a record (#343): the release tag, the GitHub Deployment in the environment `production`, its status, its image digests, and the rollback.

    python conf/deploy/promote.py promote --tag grid-0.6.1 --sha <40-char commit>   # check, cut the annotated tag, record the deployment (in_progress) with its digests
    python conf/deploy/promote.py rollback                                          # record a redeploy of the previous successful digests, read from the records
    python conf/deploy/promote.py rollback --by-tag                                 # the same for a target recorded before digests (grid-0.6.0): by its tag
    python conf/deploy/promote.py finish --deployment-id <id> --outcome success     # record how the deploy step ended (success is probed first)
    python conf/deploy/promote.py status                                            # the recorded production deployments, newest first (read-only)
    python conf/deploy/promote.py promote|rollback|finish ... --check               # the same checks, and the step outputs product and tag; writes nothing

Run by .github/workflows/promote.yml with the job's token (GITHUB_TOKEN, GITHUB_REPOSITORY). It talks to the GitHub REST API only: it reads no host folder and no
checkout. The workflow's plan job runs a command with `--check` before the approval: the checks, and nothing written. The deploy job, the one job in the
environment `production`, runs it again after the approval and writes. A re-run of that job (a new approval) finds the record its earlier attempt wrote
(recorded_by_run: the payload's run_url names the run) and takes it over, writing nothing again.

What it records and what it does not do. The members' site (8443) is the stack `pgdt_gateway_lan` on this host, started from a checkout of the release tag by
`conf/gateway/release_up.sh lan up` (compose.lan.yaml and env/lan.env; decision 0051, slice 1) with the operator's secrets file, which pins pgdt-api and pgdt-web by
digest. A GitHub job holds no secrets file, and the deploy is the Lead's step until the gated job of slice 4 (SO-10 B), so this script never changes the site: it
records the promotion, prints the exact host steps for the deploy (data-platform: promote.yml's deploy job runs them next, decision 0073), and records the result when `finish` is run. A recorded grid success needs the members' site to
answer the RUNBOOK's availability probe; any other finish says "not probed" in its status.

A deployment that has ended takes a new status only from a later attempt of the run that ended it (Actions' re-run of failed jobs, the retry): appended, never
rewritten, naming its attempt; the newest terminal status is the outcome, and a different run never writes over an ended deployment.

The digests (decision 0051, slice 5). A grid production record carries the pgdt-api and pgdt-web digests it deployed, in its payload (`images`). `promote` copies
them from the staging deployment record of the tag's commit (environment `staging`, task `deploy:images`, its payload's `images`; the newest of that commit that
ended in success): production gets the digests staging served and the Lead walked, read from GitHub's records, never typed and never read from a host folder. A
grid commit whose served staging record carries none is refused. `rollback` copies the digests of its target record, never builds and never asks for a value: it
refuses a target that carries none, and a target whose digests are not the ones the served staging record of its commit names. A data-platform record carries no
digests: pgdt-svc's clone is moved to its tag (decision 0073), not served from these images.

The fallback for records made before digests (grid-0.6.0, promoted on 2026-11-24 from a bundle built by hand): a rollback to such a record is asked for by tag
(`--by-tag`, the workflow input `by_tag`) and redeployed from its bundle (plan_rollback; RUNBOOK, "Promoting to the members' site").

The checks before a tag is cut (decision 0026 point 2; the operator's charter, section 2) are plan_promote's, the version check_version_is_next's: a served
product's tag, the next SemVer of its newest release (its tags, and its changelog as the history first holds it), never moved, on a main commit whose changelog
has its entry and that staging served (decision 0051, slice 3). Every list is read 100 a page to its end; a list that could not be read to its end is a refusal.

The rollback target is read from the records, never typed: the newest earlier successful deployment of the current one's product, whose tag differs and was never
rolled back from, so a second rollback goes one release further back. Slice 4's gated job calls record_rollback; until then the Lead runs the printed steps.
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
# The members' site's availability probe, as RUNBOOK.md "Service levels" gives it (read-only); staging_deploy.py asks PROBE_PATHS on staging. The site's
# address is the host setting MEMBERS_SITE_SETTING (conf/deploy/host.env.template, read by dt/paths.py). Unset, there is no probe, so no grid success.
MEMBERS_SITE_SETTING, MEMBERS_PORT = "PGDT_MEMBERS_SITE_ADDRESS", 8443
API_PROBE_PATH = "/api/v1/copy"
PROBE_PATHS = (API_PROBE_PATH, "/auth/realms/pgdt/protocol/openid-connect/auth?client_id=pgdt-web")
PROBE_TIMEOUT, PROBE_AGENT = 15, "pgdt-promote"
API = "https://api.github.com"
PER_PAGE = 100
MAX_PAGES = 20
HERE = pathlib.Path(__file__).resolve().parent
PROBES = HERE.parents[1] / "orchestration" / "http_probe.py"      # the deploy-time HTTP probe module
HOST_PATHS = HERE.parents[1] / "dt" / "paths.py"
# What the members' stack runs (compose.lan.yaml: the API, and the proxy with the web build); pgdt-pubdb is not part of it. Only grid deploys these images.
IMAGES = ("pgdt-api", "pgdt-web")
PIN_VARS = {"pgdt-api": "PGDT_API_IMAGE", "pgdt-web": "PGDT_WEB_IMAGE"}
DIGEST_PRODUCTS = ("grid",)
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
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


def images_of(deployment):
    """The digests a production or staging record carries, or None when it carries none (a production record made before slice 5, or a data-platform one). A
    payload that names them in any other form is Refused: a record that cannot be read is never taken as one with no digests."""
    images = (deployment.get("payload") or {}).get("images")
    if images is None:
        return None
    if not isinstance(images, dict) or set(images) != set(IMAGES) or not all(DIGEST.fullmatch(str(images[n])) for n in IMAGES):
        raise Refused(f"deployment {deployment.get('id')} ({deployment.get('ref')}) names its images as {images!r}, not as pgdt-api and pgdt-web sha256 digests")
    return dict(images)


def pins(images):
    """The env-file lines that pin the members' stack to these digests, in the form image_digests.py prints."""
    return {PIN_VARS[n]: f"{n}@{images[n]}" for n in IMAGES}


def served_images(staging, sha):
    """The digests of the served staging record of sha (staging_served), or Refused: a grid promotion and a grid rollback take only what staging served."""
    if staging is None:
        raise Refused(f"staging has no successful deployment record of {sha[:10]} (environment `{STAGING_ENVIRONMENT}`, task `{STAGING_TASK}`)")
    images = images_of(staging)
    if images is None:
        raise Refused(f"the staging deployment record {staging.get('id')} of {sha[:10]} carries no image digests, so there is none to promote (decision 0051, slices 3 and 5)")
    return images


def plan_promote(tag, sha, *, existing_tags, on_main, changelog_text, staging, deployments, first_changelog=None):
    """What `promote` will do, or Refused. existing_tags maps each tag name to the commit it points to (None when not read). staging is the served staging record
    of the sha (staging_served), or None when staging never served it; a grid promotion takes its digests. first_changelog is the product's changelog as the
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
    if staging is None:
        raise Refused(f"staging has no successful deployment record of {sha[:10]}: promote only a build that was served and walked on 18443 "
                      "(the deploy job of build_images.yml records it)")
    plan ={"action": "promote", "tag": tag, "sha": sha, "product": product, "create_tag": create_tag}
    if product in DIGEST_PRODUCTS:
        plan["images"] = served_images(staging, sha)
    return plan


def ended_by(deployment):
    """The newest terminal status of a deployment, or None while it is pending (`inactive` and `in_progress` are not terminal)."""
    terminal = [s for s in deployment.get("statuses") or [] if s.get("state") in TERMINAL]
    return max(terminal, key=lambda s: (s.get("created_at") or "", s.get("id") or 0)) if terminal else None


def outcome(deployment):
    """success, failure or pending: the newest terminal status wins, so a later attempt's status follows an earlier one's."""
    newest = ended_by(deployment)
    return "pending" if newest is None else ("success" if newest["state"] == "success" else "failure")


def run_of(log_url):
    """(run id, attempt) a log URL names, `.../actions/runs/<id>[/attempts/<n>]` (no attempt: written before it was recorded, so 1), or None."""
    m = RUN_LOG.search(log_url or "")
    return (int(m.group(1)), int(m.group(2) or 1)) if m else None


def attempt_url(run_url, environ=None):
    """This job's log URL: RUN_URL's page of the attempt GITHUB_RUN_ATTEMPT names, which run_of reads back; RUN_URL itself outside Actions."""
    attempt = (os.environ if environ is None else environ).get("GITHUB_RUN_ATTEMPT")
    return f"{run_url.rstrip('/')}/attempts/{attempt}" if run_url and attempt else run_url


def staging_served(deployments, sha):
    """The newest staging deployment record of this commit that ended in success (its newest terminal status), or None. Actions' own deployments (task `deploy`)
    do not count. Its payload's `images` are the digests staging served (conf/deploy/staging_deploy.py deployment_body)."""
    served = [d for d in deployments
              if d.get("environment") == STAGING_ENVIRONMENT and d.get("task") == STAGING_TASK and d.get("sha") == sha and outcome(d) == "success"]
    return max(served, key=lambda d: (d.get("created_at") or "", d.get("id") or 0)) if served else None


def recorded(deployments):
    """This workflow's own records (task promote or rollback in `production`), newest first. Actions' own deployment of the job's environment is not one."""
    mine = [d for d in deployments if d.get("task") in TASKS and d.get("environment") == ENVIRONMENT]
    return sorted(mine, key=lambda d: (d.get("created_at") or "", d.get("id") or 0), reverse=True)


def plan_rollback(deployments, served=None, by_tag=False):
    """The rollback target and what to redeploy, or Refused. The target is the previous successful record (the module's text); a grid target's digests are copied
    from its record and compared with what staging served of its commit: served(sha) gives that staging record (GitHub.staging_served), and only a test passes
    none. by_tag is the fallback for a target recorded before digests (grid-0.6.0)."""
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
    if served is not None:
        named = served_images(served(target["sha"]), target["sha"])
        for n in IMAGES:
            if named[n] != images[n]:
                raise Refused(f"{n} {images[n]} of deployment {target['id']} is not what staging served: the staging record of {target['sha'][:10]} names {named[n]}")
    plan["images"] = images
    return plan


def plan_finish(deployments, deployment_id, result, probe=None, run=None):
    """The status `finish` records. A success is recorded only when the probe answered (grid: the members' site); otherwise Refused. run is run_of the job's
    log URL: any run finishes a pending deployment, and an ended one takes a status only from a later attempt of the run that ended it (the re-run retry)."""
    if result not in ("success", "failure"):
        raise Refused(f"outcome must be success or failure, not {result!r}")
    d = next((d for d in recorded(deployments) if d["id"] == deployment_id), None)
    if d is None:
        raise Refused(f"deployment {deployment_id} is not a recorded production promotion or rollback")
    ended = ended_by(d)
    by = ended and run_of(ended.get("log_url"))
    if ended and not (run and by and by[0] == run[0] and by[1] < run[1]):
        who = f"run {by[0]} attempt {by[1]}" if by else "a status that names no run"
        raise Refused(f"deployment {deployment_id} ({d['ref']}) already ended as {outcome(d)} ({who}): only a later attempt of that run (re-run its failed "
                      "jobs) records its result again; otherwise promote again or roll back")
    note = "; not probed"
    if result == "success" and product_of(d["ref"]) == "grid":
        ok, detail = probe() if probe else (False, "no probe was run")
        if not ok:
            raise Refused(f"the members' site did not answer the availability probe ({detail}): nothing recorded. Look at the site, then run finish with outcome failure if it is down")
        note = f"; probe {detail}"
    note += f"; attempt {run[1]}" if run else ""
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
        f"This job, promote.yml's deploy on pgdt-svc (decision 0073), puts the account's clone at {tag} next and records the outcome; if it fails, re-run "
        "its failed jobs, which asks for the approval again.",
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

    def with_statuses(self, deps):
        return [{**d, "statuses": self.paged(f"/deployments/{d['id']}/statuses")} for d in deps]

    def staging_served(self, sha):
        return staging_served(self.with_statuses(self.paged(f"/deployments?environment={STAGING_ENVIRONMENT}&task={urllib.parse.quote(STAGING_TASK)}&sha={sha}")), sha)

    def deployments(self):
        return self.with_statuses(d for d in self.paged(f"/deployments?environment={ENVIRONMENT}") if d.get("task") in TASKS)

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


def load(path):
    """A module of the repository loaded by its file (this script imports no package of it), or Refused. Loading it sends nothing."""
    spec = importlib.util.spec_from_file_location(f"pgdt_promote_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise Refused(f"{path.relative_to(HERE.parents[1]).as_posix()} cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def members_probe(environ=None):
    """The probe's URLs on the members' site, https://<address>:MEMBERS_PORT<path>, the address from the host setting MEMBERS_SITE_SETTING (dt/paths.py,
    loaded by its file: the environment, then the host env file). Refused when it is unset or not one IPv4 address: there is no default."""
    address = load(HOST_PATHS).setting(MEMBERS_SITE_SETTING, required=False, environ=environ)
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
    return load(PROBES).probe_urls(urls, PROBE_TIMEOUT, PROBE_AGENT, fetch=fetch)


def as_app_tag_command(tag, sha, message):
    """What the operator runs from the main checkout when the job's token may not create the tag (decision 0026: the operator tags; GitHub writes go through
    as_app.py, with PGDT_APP_KEY set as for every as_app call). The tag is made locally first; only the push writes to GitHub."""
    return (f'git fetch origin main && git tag -a {tag} {sha} -m "{message}"\n'
            f"python -I governance/as_app.py -- git push origin refs/tags/{tag}")


# ---- the commands ----

def summary(lines):
    text = "\n".join(lines) + "\n"
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def outputs(**values):
    """The step's outputs (GITHUB_OUTPUT): the plan job's product and tag, which choose the deploy job's runner, and the record the deploy job's later steps
    deploy and finish (decision 0073)."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(f"{k}={v}\n" for k, v in values.items()))


def checked(plan):
    """--check: the outputs and a summary line; nothing is written to GitHub."""
    outputs(product=plan["product"], tag=plan["tag"])
    summary([f"Checked: {plan['action']} of {plan['tag']}. Nothing is written before the approval; the deploy job checks again, then writes."])
    return 0


def recorded_by_run(deployments, run_url):
    """The record an earlier attempt of this run wrote, or None: its payload's run_url is RUN_URL, which names the run and not the attempt."""
    if not run_url:
        return None
    return next((d for d in recorded(deployments) if (d.get("payload") or {}).get("run_url") == run_url), None)


def resume(d, action, tag=None, sha=None):
    """A later attempt of the run takes over the record its earlier attempt wrote: the step outputs, and nothing written again. Refused when that record is
    not the one this dispatch asks for."""
    if d["task"] != action or (tag is not None and (d["ref"], d["sha"]) != (tag, sha)):
        raise Refused(f"this run already recorded deployment {d['id']} ({d['task']} of {d['ref']}), which is not this {action}: dispatch a new run")
    outputs(deployment_id=d["id"], product=product_of(d["ref"]), tag=d["ref"])
    summary([f"Deployment {d['id']} ({d['task']} of {d['ref']}, {d['sha']}) was recorded by an earlier attempt of this run: nothing is written again, "
             "and this attempt takes it over."])
    return 0


def record(gh, plan, run_url):
    deployment_id = gh.create_deployment(plan, run_url)
    outputs(deployment_id=deployment_id, product=plan["product"], tag=plan["tag"])
    gh.set_status(deployment_id, "in_progress", f"{plan['action']} of {plan['tag']} recorded; deploy step on the host", run_url)
    lines = [f"## {plan['action']} {plan['tag']} ({plan['sha']})", "", f"Recorded deployment {deployment_id} in `{ENVIRONMENT}`, status in_progress.", ""]
    if plan["action"] == "rollback":
        lines += [f"Rolls back {plan['rolled_back_from_tag']} (deployment {plan['rolled_back_from']}) to {plan['tag']} (deployment {plan['target_deployment']}).", ""]
    if plan["product"] in DIGEST_PRODUCTS:
        what = "The digests this record carries" if plan.get("images") else "By tag, the fallback: this record carries no digests"
        lines += [f"{what}. The lan secrets file holds:", "", "```"] + [f"{k}={v}" for k, v in release_env(plan).items()] + ["```", "",
                  f"Then, from a clean checkout of {release_checkout(plan)}:", "", "```", RELEASE_UP, "```", ""]
    lines += ["The deploy step, which this job does not run:" if plan["product"] in DIGEST_PRODUCTS else "The deploy, which this job runs next:", ""] + [f"{i}. {s}" for i, s in enumerate(deploy_steps(plan, deployment_id), 1)]
    summary(lines)
    return deployment_id


def cmd_promote(gh, tag, sha, run_url, check=False):
    product, _ = parse_tag(tag)
    check_sha(sha)
    deployments = gh.deployments()
    earlier = recorded_by_run(deployments, run_url)
    if earlier:
        return resume(earlier, "promote", tag, sha)
    tags = gh.tags()
    if tag in tags:
        tags[tag] = gh.tag_commit(tag)
    changelog = f"docs/changelog/{product}.md"
    plan = plan_promote(tag, sha, existing_tags=tags, on_main=gh.on_main(sha), changelog_text=gh.file_at(changelog, sha),
                        staging=gh.staging_served(sha), deployments=deployments,
                        first_changelog=None if tag in tags else gh.first_file(changelog, sha))
    if check:
        return checked(plan)
    if plan["create_tag"]:
        message = f"{tag}: promoted to production from {sha[:10]} (#1772)"
        try:
            gh.create_tag(tag, sha, message)
        except RuntimeError as e:
            summary([f"The job's token could not create {tag} ({e}).", "", "Run from the main checkout, then dispatch this workflow again with the same inputs:", "",
                     "```", as_app_tag_command(tag, sha, message), "```"])
            return 3
    return 0 if record(gh, plan, run_url) else 1


def record_rollback(gh, run_url, by_tag=False):
    """Resolve the rollback from the records and record it: (plan, deployment id). The plan names what to redeploy (release_env, release_checkout); slice 4's
    gated job calls this, then starts the stack with those values."""
    plan = plan_rollback(gh.deployments(), served=gh.staging_served, by_tag=by_tag)
    return plan, record(gh, plan, run_url)


def cmd_rollback(gh, run_url, by_tag=False, check=False):
    deployments = gh.deployments()
    earlier = recorded_by_run(deployments, run_url)
    if earlier:
        return resume(earlier, "rollback")
    if check:
        return checked(plan_rollback(deployments, served=gh.staging_served, by_tag=by_tag))
    record_rollback(gh, run_url, by_tag)
    return 0


def cmd_finish(gh, deployment_id, result, run_url, check=False):
    log_url = attempt_url(run_url)
    if check:                                     # the probe is the deploy job's, on the members' site's host, after the approval
        p = plan_finish(gh.deployments(), deployment_id, result, probe=lambda: (True, "not run by the check"), run=run_of(log_url))
        return checked({"action": "finish", "tag": p["tag"], "product": product_of(p["tag"])})
    plan = plan_finish(gh.deployments(), deployment_id, result, probe=probe_members, run=run_of(log_url))
    gh.set_status(deployment_id, plan["state"], plan["description"], log_url)
    summary([f"Deployment {deployment_id} ({plan['tag']}): {plan['description']}" + (f" (after the earlier attempt's {plan['follows']})" if plan["follows"] else "")])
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
    for w in (p, r, f):
        w.add_argument("--check", action="store_true", help="the checks and the step outputs product and tag only; nothing is written (the plan job)")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        sys.exit("[promote] GITHUB_REPOSITORY and GITHUB_TOKEN must be set (the workflow sets both)")
    gh = GitHub(repo, token)
    run_url = os.environ.get("RUN_URL", "")
    try:
        if args.cmd == "promote":
            return cmd_promote(gh, args.tag.strip(), args.sha.strip().lower(), run_url, check=args.check)
        if args.cmd == "rollback":
            return cmd_rollback(gh, run_url, by_tag=args.by_tag, check=args.check)
        if args.cmd == "finish":
            return cmd_finish(gh, args.deployment_id, args.outcome, run_url, check=args.check)
        return cmd_status(gh)
    except Refused as e:
        summary([f"REFUSED: {e}"])
        return 2


if __name__ == "__main__":
    sys.exit(main())
