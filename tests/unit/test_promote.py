"""conf/deploy/promote.py and .github/workflows/promote.yml (#343): the checks before a release tag, the rollback target, the finish record. No network: GitHub and the probe are injected."""
import base64
import hashlib
import importlib.util
import io
import json
import pathlib
import re
import ssl
import sys
import urllib.error
import urllib.request

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import runner_labels as rl  # noqa: E402

SITE = "192.0.2.53"          # a documentation address (RFC 5737) standing in for the members' site, which is a host setting
_spec = importlib.util.spec_from_file_location("promote", ROOT / "conf" / "deploy" / "promote.py")
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)

A, B, C, D, E = ("a" * 40), ("b" * 40), ("c" * 40), ("d" * 40), ("e" * 40)
CHANGELOG = "# Changelog: grid\n\n## [Unreleased]\n\n## [grid-0.6.0] - 2026-11-24\n\nText.\n\n## [grid-0.5.1] - 2026-10-22\n"
DP_CHANGELOG = "# Changelog: data-platform\n\n## [data-platform-0.2.2] - 2026-11-25\n\nText.\n"
TAGS = {"grid-0.5.0": None, "grid-0.5.1": None, "data-platform-0.2.1": None, "estimate-0.6.5": None, "freeze-v65-paperA": None}


def digests(sha):
    """The pgdt-api and pgdt-web digests the build workflow recorded for a commit, one distinct pair per commit."""
    return {"pgdt-api": "sha256:" + sha[0] * 64, "pgdt-web": "sha256:" + sha[0] * 63 + "0"}


def dep(id_, ref, sha, created, states=(), task="promote", payload=None, environment="production"):
    """states: (state, created_at) or (state, created_at, log_url), oldest first."""
    return {"id": id_, "ref": ref, "sha": sha, "task": task, "environment": environment, "created_at": created, "payload": payload or {},
            "statuses": [{"id": id_ * 10 + i, "state": s[0], "created_at": s[1], **({"log_url": s[2]} if len(s) > 2 else {})} for i, s in enumerate(states)]}


def gdep(id_, ref, sha, created, states=(), task="promote", payload=None):
    """A grid record as promote.py writes it since slice 5: it carries the digests of its commit."""
    return dep(id_, ref, sha, created, states, task, payload={"images": digests(sha), **(payload or {})})


def sdep(sha, id_=70, payload=None):
    """The staging deployment record of a commit that served (conf/deploy/staging_deploy.py deployment_body): it carries the digests the build recorded."""
    return dep(id_, sha, sha, "2026-11-25T00:00:00Z", [("in_progress", "2026-11-25T00:00:00Z"), ("success", "2026-11-25T00:01:00Z")], task="deploy:images",
               environment="staging", payload={"images": digests(sha)} if payload is None else payload)


def served(*shas):
    """GitHub.staging_served over these commits' served staging records (None for any other commit)."""
    return lambda sha: sdep(sha) if sha in shas else None


@pytest.fixture
def published(tmp_path):
    """The publish run's image-digests.json of commit A, which every grid promotion requires (--published, #1414)."""
    idg = pr.load(pr.HERE / "image_digests.py")
    rec = idg.published_record(A, {n: "sha256:" + hashlib.sha256(n.encode()).hexdigest() for n in ("pgdt-api", "pgdt-web", "pgdt-substation-load")})
    (path := tmp_path / "image-digests.json").write_text(json.dumps(rec), encoding="utf-8")
    return str(path)


def plan(tag="grid-0.6.0", sha=A, **kw):
    args = {"existing_tags": dict(TAGS), "on_main": True, "changelog_text": CHANGELOG, "staging": sdep(sha), "deployments": []}
    args.update(kw)
    return pr.plan_promote(tag, sha, **args)


# ---- the tag ----

@pytest.mark.parametrize("tag,product", [("grid-0.6.0", "grid"), ("data-platform-0.3.0", "data-platform"), ("grid-1.10.0", "grid")])
def test_a_release_tag_of_a_served_product_parses(tag, product):
    assert pr.parse_tag(tag)[0] == product


@pytest.mark.parametrize("tag", ["estimate-0.7.0", "grid-0.6", "grid-01.0.0", "grid-0.06.0", "v0.6.0", "grid-0.6.0-rc1", "Grid-0.6.0", "grid_0.6.0",
                                 "grid-0.6.0 ", "", None, "freeze-v65-paperA"])
def test_anything_else_is_refused(tag):
    with pytest.raises(pr.Refused):
        pr.parse_tag(tag)


def test_the_version_must_be_the_next_of_its_products_newest_tag_only():
    pr.check_version_is_next("grid-0.5.2", TAGS)
    pr.check_version_is_next("grid-0.6.0", TAGS)
    pr.check_version_is_next("data-platform-0.2.2", TAGS)                  # the other product's tags do not count
    for low in ("grid-0.5.0", "grid-0.4.9", "data-platform-0.2.0", "data-platform-0.1.9"):
        with pytest.raises(pr.Refused, match="at or below"):
            pr.check_version_is_next(low, TAGS)
    pr.check_version_is_next("grid-0.10.0", {"grid-0.9.9": None})            # compared as numbers, not text


@pytest.mark.parametrize("tag", ["grid-0.6.1", "grid-0.7.0", "grid-1.0.0"])
def test_after_0_6_0_a_patch_minor_or_major_step_is_the_next_version(tag):
    pr.check_version_is_next(tag, {"grid-0.6.0": None, "grid-0.5.1": None})


@pytest.mark.parametrize("tag", ["grid-0.6.7", "grid-9.0.0", "grid-0.7.1", "grid-1.0.1", "grid-1.1.0"])
def test_after_0_6_0_a_skipped_version_is_refused(tag):
    with pytest.raises(pr.Refused, match="not the next version after grid-0.6.0"):
        pr.check_version_is_next(tag, {"grid-0.6.0": None, "grid-0.5.1": None})


def test_a_products_first_tag_may_be_any_version():
    pr.check_version_is_next("data-platform-3.4.5", {"grid-0.6.0": None, "estimate-0.6.5": None})


# A repository made afresh (the cut-over) holds no tag; its root carries the changelog of every release before it, and that changelog is the floor.
ROOT_LOG = "# Changelog: grid\n\n## [Unreleased]\n\n## [grid-0.7.0] - 2026-11-26\n\nText.\n\n## [grid-0.6.0] - 2026-11-24\n"
FLOOR = r"at or below grid-0\.7\.0, the newest grid release \(an entry of docs/changelog/grid\.md as the repository's history first holds it\)"


@pytest.mark.parametrize("tag", ["grid-0.7.0", "grid-0.6.0", "grid-0.6.1", "grid-0.1.0"])
def test_with_no_tags_a_version_at_or_below_the_first_changelogs_newest_entry_is_refused(tag):
    with pytest.raises(pr.Refused, match=FLOOR):
        pr.check_version_is_next(tag, {}, ROOT_LOG)


@pytest.mark.parametrize("tag", ["grid-0.7.1", "grid-0.8.0", "grid-1.0.0"])
def test_with_no_tags_the_next_version_after_the_first_changelogs_newest_entry_is_accepted(tag):
    pr.check_version_is_next(tag, {}, ROOT_LOG)


def test_with_no_tags_a_skipped_version_after_the_floor_is_refused():
    with pytest.raises(pr.Refused, match="not the next version after grid-0.7.0"):
        pr.check_version_is_next("grid-0.9.0", {}, ROOT_LOG)


def test_the_floor_is_the_highest_entry_of_the_products_own_releases_whatever_the_order():
    log = "## [grid-0.6.0]\n## [grid-0.7.0]\n## [data-platform-5.0.0]\n## [estimate-9.0.0]\n"
    pr.check_version_is_next("grid-0.7.1", {}, log)
    with pytest.raises(pr.Refused, match="at or below grid-0.7.0"):
        pr.check_version_is_next("grid-0.6.1", {}, log)
    pr.check_version_is_next("grid-0.10.0", {}, "## [grid-0.9.9]\n")            # compared as numbers, not text


def test_the_tags_and_the_floor_together_the_higher_wins():
    pr.check_version_is_next("grid-0.7.2", {"grid-0.7.1": None}, ROOT_LOG)      # after the first release of the new history, its tag leads
    with pytest.raises(pr.Refused, match="at or below grid-0.7.1"):
        pr.check_version_is_next("grid-0.7.0", {"grid-0.7.1": None}, ROOT_LOG)
    with pytest.raises(pr.Refused, match=FLOOR):
        pr.check_version_is_next("grid-0.6.1", {"grid-0.6.0": None}, ROOT_LOG)


@pytest.mark.parametrize("text", [None, "", "# Changelog: grid\n\n## [Unreleased]\n", "See [grid-0.7.0] later.\n### [grid-0.7.0]\n"])
def test_a_product_with_no_changelog_entry_behaves_as_before(text):
    pr.check_version_is_next("grid-0.3.0", {}, text)                                   # no tag and no entry: any first version
    pr.check_version_is_next("grid-0.6.1", {"grid-0.6.0": None}, text)                 # the tags alone decide
    with pytest.raises(pr.Refused, match="at or below grid-0.6.0"):
        pr.check_version_is_next("grid-0.5.2", {"grid-0.6.0": None}, text)


def test_plan_promote_takes_the_floor_from_the_first_changelog_not_the_commits():
    with pytest.raises(pr.Refused, match=FLOOR):
        plan(tag="grid-0.7.0", existing_tags={}, changelog_text=ROOT_LOG, first_changelog=ROOT_LOG)
    log = ROOT_LOG.replace("## [grid-0.7.0]", "## [grid-0.7.1] - 2026-12-05\n\n## [grid-0.7.0]")
    assert plan(tag="grid-0.7.1", existing_tags={}, changelog_text=log, first_changelog=ROOT_LOG)["create_tag"] is True


def test_every_list_is_read_100_a_page_and_a_full_last_page_is_a_refusal():
    full = [{"ref": f"refs/tags/grid-0.0.{i}"} for i in range(100)]
    asked = []

    def fetch(page):
        asked.append(page)
        return full if page < 3 else full[:22]
    assert len(pr.read_pages(fetch)) == 222 and asked == [1, 2, 3]
    with pytest.raises(pr.Refused, match="may be incomplete"):
        pr.read_pages(lambda page: full, max_pages=4)


def test_the_tag_list_asks_for_100_a_page():
    urls = []

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps([{"ref": "refs/tags/grid-0.5.1"}]).encode()

    def opener(req):
        urls.append(req.full_url)
        return R()
    assert pr.GitHub("o/r", "t", opener=opener).tags() == {"grid-0.5.1": None}
    assert urls == ["https://api.github.com/repos/o/r/git/matching-refs/tags/?per_page=100&page=1"]


def test_a_short_or_upper_case_sha_is_refused():
    for bad in (A[:10], A.upper(), A + "0", "g" * 40):
        with pytest.raises(pr.Refused, match="40-character"):
            plan(sha=bad)


# ---- plan_promote ----

def test_a_new_tag_on_a_walked_main_commit_with_its_changelog_entry_is_cut_with_the_digests_staging_served():
    assert plan() == {"action": "promote", "tag": "grid-0.6.0", "sha": A, "product": "grid", "create_tag": True, "images": digests(A)}


def test_a_grid_commit_whose_staging_record_carries_no_digests_or_bad_ones_is_refused():
    with pytest.raises(pr.Refused, match="staging deployment record 70 of aaaaaaaaaa carries no image digests"):
        plan(staging=sdep(A, payload={}))
    with pytest.raises(pr.Refused, match="names its images as"):
        plan(staging=sdep(A, payload={"images": {"pgdt-api": digests(A)["pgdt-api"]}}))


def test_a_data_platform_promotion_carries_no_digests_whatever_its_staging_record_carries():
    for staging in (sdep(A), sdep(A, payload={})):
        p = plan(tag="data-platform-0.2.2", changelog_text=DP_CHANGELOG, staging=staging)
        assert p["product"] == "data-platform" and "images" not in p


def test_a_data_platform_record_names_its_deploy_job_and_hands_it_the_records_id(tmp_path, monkeypatch):
    """Decision 0073: the record step's outputs tell promote.yml's deploy job which record it deploys and finishes; the steps name that job."""
    p = plan(tag="data-platform-0.2.2", changelog_text=DP_CHANGELOG)
    steps = " ".join(pr.deploy_steps(p, 9))
    assert "promote.yml's deploy on pgdt-svc" in steps and "Serve" not in steps and "deployment_id 9" in steps
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr.record(FakeGitHub(), p, "") == 42
    assert out.read_text(encoding="utf-8") == "deployment_id=42\nproduct=data-platform\ntag=data-platform-0.2.2\n"


def test_an_existing_tag_on_another_commit_is_never_moved():
    with pytest.raises(pr.Refused, match="immutable"):
        plan(existing_tags={**TAGS, "grid-0.6.0": B})


def test_an_existing_tag_that_was_already_promoted_is_refused():
    with pytest.raises(pr.Refused, match="already has a recorded production deployment"):
        plan(existing_tags={**TAGS, "grid-0.6.0": A}, deployments=[dep(1, "grid-0.6.0", A, "2026-11-24T00:00:00Z", [("failure", "2026-11-24T00:10:00Z")])])


def test_an_existing_tag_on_the_same_commit_with_no_record_is_picked_up_again():
    assert plan(existing_tags={**TAGS, "grid-0.6.0": A})["create_tag"] is False
    # Actions' own deployment of the job's environment is not a record
    assert plan(existing_tags={**TAGS, "grid-0.6.0": A}, deployments=[dep(9, "grid-0.6.0", A, "2026-11-24T00:00:00Z", task="deploy")])["create_tag"] is False


def test_a_commit_off_main_is_refused():
    with pytest.raises(pr.Refused, match="not on main"):
        plan(on_main=False)


def test_a_missing_changelog_entry_is_refused():
    with pytest.raises(pr.Refused, match="no entry"):
        plan(tag="grid-0.5.2")                                         # the next version, but no entry
    with pytest.raises(pr.Refused, match="no entry"):
        plan(changelog_text=None)
    with pytest.raises(pr.Refused, match="no entry"):                       # a mention is not an entry
        plan(changelog_text="See [grid-0.6.0] later.\n")


def test_a_build_staging_never_served_is_refused():
    with pytest.raises(pr.Refused, match="staging"):
        plan(staging=None)
    with pytest.raises(pr.Refused, match="staging"):
        plan(tag="data-platform-0.2.2", changelog_text=DP_CHANGELOG, staging=None)


def test_staging_served_a_commit_only_when_its_staging_deployment_record_ended_in_success():
    """Decision 0051, slice 3: the staging deploy records environment `staging`, task `deploy:images`; Actions' own deployment (task `deploy`) and other commits do not count."""
    ok = [("in_progress", "2026-11-25T00:00:00Z"), ("success", "2026-11-25T00:01:00Z")]
    assert pr.staging_served([dep(1, A, A, "t", ok, task="deploy:images", environment="staging")], A)
    assert not pr.staging_served([dep(1, A, A, "t", ok, task="deploy:images", environment="staging")], B)
    assert not pr.staging_served([dep(1, A, A, "t", ok, task="deploy", environment="staging")], A)
    assert not pr.staging_served([dep(1, A, A, "t", ok, task="deploy:images", environment="production")], A)
    assert not pr.staging_served([dep(1, A, A, "t", [("in_progress", "2026-11-25T00:00:00Z")], task="deploy:images", environment="staging")], A)
    assert not pr.staging_served([dep(1, A, A, "t", ok + [("failure", "2026-11-25T00:02:00Z")], task="deploy:images", environment="staging")], A)
    assert pr.staging_served([dep(1, A, A, "t", [("failure", "2026-11-25T00:00:00Z")], task="deploy:images", environment="staging"),
                              dep(2, A, A, "t", ok, task="deploy:images", environment="staging")], A)["id"] == 2  # a later deploy of the same commit that served


def test_of_two_served_staging_records_of_a_commit_the_newest_is_the_one_promoted():
    ds = [sdep(A, id_=1), sdep(A, id_=2), dep(3, A, A, "2026-11-26T00:00:00Z", [("failure", "2026-11-26T00:01:00Z")], task="deploy:images", environment="staging")]
    ds[0]["created_at"] = "2026-11-24T00:00:00Z"
    assert pr.staging_served(ds, A)["id"] == 2                       # the newest that served; a later failed deploy is not one


# ---- outcome and records ----

def test_the_newest_terminal_status_is_the_outcome_and_inactive_is_ignored():
    assert pr.outcome(dep(1, "grid-0.6.0", A, "t", [])) == "pending"
    assert pr.outcome(dep(1, "grid-0.6.0", A, "t", [("in_progress", "2026-11-01T00:00:00Z")])) == "pending"
    assert pr.outcome(dep(1, "grid-0.6.0", A, "t", [("in_progress", "2026-11-01T00:00:00Z"), ("success", "2026-11-01T01:00:00Z"),
                                                     ("inactive", "2026-11-02T00:00:00Z")])) == "success"
    assert pr.outcome(dep(1, "grid-0.6.0", A, "t", [("success", "2026-11-01T01:00:00Z"), ("failure", "2026-11-01T02:00:00Z")])) == "failure"
    assert pr.outcome(dep(1, "grid-0.6.0", A, "t", [("error", "2026-11-01T01:00:00Z")])) == "failure"


def test_only_this_workflows_production_records_count():
    ds = [dep(1, "grid-0.6.0", A, "2026-11-01T00:00:00Z"), dep(2, "main", B, "2026-11-02T00:00:00Z", task="deploy"),
          dep(3, "grid-0.6.1", C, "2026-11-03T00:00:00Z", environment="staging"), dep(4, "grid-0.5.1", D, "2026-10-01T00:00:00Z", task="rollback")]
    assert [d["id"] for d in pr.recorded(ds)] == [1, 4]


# ---- rollback ----

def history():
    return [gdep(1, "grid-0.5.1", A, "2026-11-01T00:00:00Z", [("success", "2026-11-01T01:00:00Z"), ("inactive", "2026-11-02T01:00:00Z")]),
            dep(2, "data-platform-0.3.0", B, "2026-11-01T12:00:00Z", [("success", "2026-11-01T13:00:00Z")]),
            gdep(3, "grid-0.6.0", C, "2026-11-02T00:00:00Z", [("success", "2026-11-02T01:00:00Z")]),
            gdep(4, "grid-0.6.1", D, "2026-11-03T00:00:00Z", [("failure", "2026-11-03T01:00:00Z")]),
            gdep(5, "grid-0.6.2", E, "2026-11-04T00:00:00Z", [("success", "2026-11-04T01:00:00Z")])]


def test_rollback_picks_the_previous_success_of_the_same_product_from_the_records():
    p = pr.plan_rollback(history())
    assert (p["tag"], p["sha"], p["target_deployment"], p["rolled_back_from"], p["rolled_back_from_tag"]) == ("grid-0.6.0", C, 3, 5, "grid-0.6.2")
    assert p["product"] == "grid" and p["action"] == "rollback"


def test_a_second_rollback_goes_one_release_further_back():
    ds = history() + [gdep(6, "grid-0.6.0", C, "2026-11-05T00:00:00Z", [("success", "2026-11-05T00:05:00Z")], task="rollback",
                           payload={"rolled_back_from_tag": "grid-0.6.2"})]
    p = pr.plan_rollback(ds)
    assert (p["tag"], p["target_deployment"], p["rolled_back_from_tag"]) == ("grid-0.5.1", 1, "grid-0.6.0")
    assert p["images"] == digests(A)


# ---- rollback by digest (decision 0051, slice 5) ----

def test_rollback_redeploys_the_digests_of_the_previous_successful_record_and_builds_nothing():
    p = pr.plan_rollback(history())
    assert p["images"] == digests(C) and "by_tag" not in p
    assert pr.release_env(p) == {"PGDT_IMAGE_TAG": "grid-0.6.0", "PGDT_API_IMAGE": "pgdt-api@" + digests(C)["pgdt-api"],
                                 "PGDT_WEB_IMAGE": "pgdt-web@" + digests(C)["pgdt-web"]}
    assert pr.release_checkout(p) == "grid-0.6.0"
    steps = " ".join(pr.deploy_steps(p, 42))
    assert "Nothing is built" in steps and "build_bundle.py" not in steps and "load.sh" not in steps
    assert "checkout of grid-0.6.0" in steps and "release_up.sh lan up" in steps and "deployment_id 42" in steps


def test_the_digests_are_checked_against_what_staging_served_of_the_targets_commit():
    assert pr.plan_rollback(history(), served=served(C))["images"] == digests(C)
    with pytest.raises(pr.Refused, match="staging has no successful deployment record of cccccccccc"):
        pr.plan_rollback(history(), served=served(A))
    other = sdep(C, payload={"images": {**digests(C), "pgdt-web": "sha256:" + "f" * 64}})
    with pytest.raises(pr.Refused, match="pgdt-web sha256:c+0 of deployment 3 is not what staging served"):
        pr.plan_rollback(history(), served=lambda sha: other)


def test_a_target_recorded_without_digests_is_refused_unless_asked_by_tag():
    ds = [dep(1, "grid-0.6.0", A, "2026-11-24T14:42:16Z", [("success", "2026-11-24T15:00:00Z")]),      # as grid-0.6.0 was recorded
          gdep(2, "grid-0.6.1", B, "2026-11-26T00:00:00Z", [("success", "2026-11-26T01:00:00Z")])]
    with pytest.raises(pr.Refused, match="carries no image digests.*by_tag"):
        pr.plan_rollback(ds, served=served(B))
    p = pr.plan_rollback(ds, served=served(B), by_tag=True)
    assert (p["tag"], p["by_tag"], "images" in p) == ("grid-0.6.0", True, False)
    assert pr.release_env(p) == {"PGDT_IMAGE_TAG": "grid-0.6.0", "PGDT_API_IMAGE": "", "PGDT_WEB_IMAGE": ""}
    assert pr.release_checkout(p) == "grid-0.6.1"                    # grid-0.6.0 carries no compose.lan.yaml
    steps = " ".join(pr.deploy_steps(p, 7))
    assert 'cd "$PGDT_RELEASE_DIR/grid-0.6.0" && sh load.sh' in steps and "checkout of grid-0.6.1" in steps and "release_up.sh lan up" in steps
    body = pr.deployment_body(p, "")
    assert body["payload"]["by_tag"] is True and "images" not in body["payload"] and body["description"].endswith("by tag")


def test_by_tag_is_refused_for_a_target_with_digests_and_for_data_platform():
    with pytest.raises(pr.Refused, match="without by_tag"):
        pr.plan_rollback(history(), by_tag=True)
    ds = history() + [dep(7, "data-platform-0.3.1", "f" * 40, "2026-11-06T00:00:00Z", [("success", "2026-11-06T00:01:00Z")])]
    with pytest.raises(pr.Refused, match="grid records made before digests"):
        pr.plan_rollback(ds, by_tag=True)
    assert "images" not in pr.plan_rollback(ds)                      # a data-platform rollback carries no digests


def test_a_record_whose_images_are_not_two_digests_is_refused_never_taken_as_none():
    for bad in ({"pgdt-api": digests(C)["pgdt-api"]}, {"pgdt-api": "sha256:abc", "pgdt-web": digests(C)["pgdt-web"]}, "sha256:" + "c" * 64,
                {**digests(C), "pgdt-pubdb": "sha256:" + "9" * 64}):
        ds = history()
        ds[2]["payload"]["images"] = bad
        with pytest.raises(pr.Refused, match="names its images as"):
            pr.plan_rollback(ds)


def test_what_promote_records_is_what_rollback_reads_back():
    p = plan(tag="grid-0.6.0", sha=C)
    body = pr.deployment_body(p, "https://run")
    assert body["payload"]["images"] == digests(C) and body["description"] == f"promote grid-0.6.0 ({C[:10]}) by digest"
    ds = [dep(3, body["ref"], C, "2026-11-02T00:00:00Z", [("success", "2026-11-02T01:00:00Z")], payload=body["payload"]),
          gdep(5, "grid-0.6.1", E, "2026-11-04T00:00:00Z", [("success", "2026-11-04T01:00:00Z")])]
    r = pr.plan_rollback(ds, served=served(C, E))
    assert r["images"] == digests(C)
    back = pr.deployment_body(r, "")["payload"]
    assert back["images"] == digests(C) and back["rolled_back_from_tag"] == "grid-0.6.1" and back["target_deployment"] == 3


def test_rollback_of_the_other_product_reads_its_own_records():
    ds = history() + [dep(7, "data-platform-0.3.1", "f" * 40, "2026-11-06T00:00:00Z", [("in_progress", "2026-11-06T00:01:00Z")])]
    assert pr.plan_rollback(ds)["tag"] == "data-platform-0.3.0"


def test_rollback_with_nothing_to_go_back_to_is_refused():
    with pytest.raises(pr.Refused, match="no recorded"):
        pr.plan_rollback([dep(9, "main", A, "2026-11-01T00:00:00Z", task="deploy")])
    with pytest.raises(pr.Refused, match="no earlier successful grid"):
        pr.plan_rollback([dep(1, "grid-0.5.1", A, "2026-11-01T00:00:00Z", [("failure", "2026-11-01T01:00:00Z")]),
                          dep(2, "grid-0.6.0", B, "2026-11-02T00:00:00Z", [("success", "2026-11-02T01:00:00Z")])])


# ---- finish ----

def pending():
    return [dep(1, "grid-0.6.0", A, "2026-11-24T00:00:00Z", [("in_progress", "2026-11-24T00:00:01Z")]),
            dep(2, "data-platform-0.3.0", B, "2026-11-24T00:00:00Z", [("in_progress", "2026-11-24T00:00:01Z")]),
            dep(3, "grid-0.5.1", C, "2026-11-23T00:00:00Z", [("success", "2026-11-23T00:10:00Z")])]


def test_a_grid_success_is_recorded_only_when_the_members_site_answers():
    p = pr.plan_finish(pending(), 1, "success", probe=lambda: (True, "answered 200 200"))
    assert p["state"] == "success" and "probe answered 200 200" in p["description"] and len(p["description"]) <= 140
    with pytest.raises(pr.Refused, match="did not answer"):
        pr.plan_finish(pending(), 1, "success", probe=lambda: (False, "answered 502 200"))
    with pytest.raises(pr.Refused, match="did not answer"):
        pr.plan_finish(pending(), 1, "success")


def test_a_failure_and_a_data_platform_success_need_no_probe():
    def boom():
        raise AssertionError("probed")
    p = pr.plan_finish(pending(), 1, "failure", probe=boom)
    assert p["state"] == "failure" and p["description"].endswith("not probed")
    p = pr.plan_finish(pending(), 2, "success", probe=boom)
    assert p["state"] == "success" and p["description"] == "promote of data-platform-0.3.0: success; not probed"


def test_finish_refuses_an_unknown_or_ended_deployment_and_an_unknown_outcome():
    with pytest.raises(pr.Refused, match="not a recorded"):
        pr.plan_finish(pending(), 99, "failure")
    with pytest.raises(pr.Refused, match="already ended as success"):
        pr.plan_finish(pending(), 3, "failure")
    with pytest.raises(pr.Refused, match="success or failure"):
        pr.plan_finish(pending(), 1, "inactive")


# The incident of 2026-12-14: run 48907372706's deploy job failed at attempt 1 and recorded failure on 8487134893; attempt 2 (re-run of failed jobs) deployed,
# and its finish was refused because the deployment had ended.
RUN, RUN_URL = 48907372706, "https://github.com/o/r/actions/runs/48907372706"


def failed_at_attempt_1(log_url=RUN_URL):
    return [dep(8487134893, "data-platform-0.6.10", A, "2026-12-12T00:00:00Z",
                [("in_progress", "2026-12-12T00:00:01Z", RUN_URL), ("failure", "2026-12-12T00:30:00Z", log_url)])]


@pytest.mark.parametrize("log_url", [RUN_URL, RUN_URL + "/attempts/1"])         # written before the attempt was recorded, and since
def test_a_later_attempt_of_the_run_that_ended_a_deployment_appends_its_result(log_url):
    p = pr.plan_finish(failed_at_attempt_1(log_url), 8487134893, "success", probe=None, run=(RUN, 2))
    assert p["state"] == "success" and p["follows"] == "failure"
    assert p["description"] == "promote of data-platform-0.6.10: success; not probed; attempt 2"


def test_a_pending_deployment_is_finished_by_any_run_and_names_the_attempt():
    p = pr.plan_finish(pending(), 2, "failure", run=(7, 1))                     # grid's finish is its own dispatch: another run than the record's
    assert p["follows"] is None and p["description"].endswith("not probed; attempt 1")


@pytest.mark.parametrize("run", [(RUN + 1, 1), (RUN + 1, 3), (RUN, 1), None])
def test_an_ended_deployment_refuses_another_run_the_same_attempt_and_a_caller_outside_actions(run):
    with pytest.raises(pr.Refused, match=f"already ended as failure \\(run {RUN} attempt 1\\)"):
        pr.plan_finish(failed_at_attempt_1(), 8487134893, "success", run=run)


def test_a_status_that_names_no_run_is_never_followed():
    with pytest.raises(pr.Refused, match="already ended as failure \\(a status that names no run\\)"):
        pr.plan_finish(failed_at_attempt_1(log_url=""), 8487134893, "success", run=(RUN, 2))


def test_the_appended_status_wins_and_only_a_still_later_attempt_follows_it():
    ds = failed_at_attempt_1()
    ds[0]["statuses"].append({"id": 99, "state": "success", "created_at": "2026-12-14T03:00:00Z", "log_url": pr.attempt_url(RUN_URL, {"GITHUB_RUN_ATTEMPT": "2"})})
    assert pr.outcome(ds[0]) == "success" and [s["state"] for s in ds[0]["statuses"]] == ["in_progress", "failure", "success"]
    with pytest.raises(pr.Refused, match=f"already ended as success \\(run {RUN} attempt 2\\)"):
        pr.plan_finish(ds, 8487134893, "failure", run=(RUN, 2))
    assert pr.plan_finish(ds, 8487134893, "failure", run=(RUN, 3))["follows"] == "success"


def test_the_run_and_its_attempt_come_from_the_run_url_and_the_actions_environment():
    assert pr.attempt_url(RUN_URL, {"GITHUB_RUN_ATTEMPT": "2"}) == RUN_URL + "/attempts/2" and pr.run_of(RUN_URL + "/attempts/2") == (RUN, 2)
    assert pr.attempt_url(RUN_URL, {}) == RUN_URL and pr.run_of(RUN_URL) == (RUN, 1)                 # outside Actions, or a status written before
    assert pr.attempt_url("", {"GITHUB_RUN_ATTEMPT": "2"}) == "" and pr.run_of("") is None and pr.run_of(None) is None
    assert pr.run_of("https://run") is None and pr.run_of(pr.attempt_url(RUN_URL, {"GITHUB_RUN_ATTEMPT": "x"})) is None


def test_the_members_probe_needs_every_url_to_answer_200(monkeypatch):
    monkeypatch.setenv(pr.MEMBERS_SITE_SETTING, SITE)
    class R:
        def __init__(self, status):
            self.status = status

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener_of(codes):
        it = iter(codes)

        def opener(req):
            c = next(it)
            if c >= 400:
                raise urllib.error.HTTPError(req.full_url, c, "x", {}, io.BytesIO(b""))
            return R(c)
        return opener
    assert pr.probe_members(opener=opener_of([200, 200])) == (True, "answered 200 200")
    assert pr.probe_members(opener=opener_of([200, 502]))[0] is False

    def down(req):
        raise ConnectionRefusedError("refused")
    ok, detail = pr.probe_members(opener=down)
    assert not ok and "ConnectionRefusedError" in detail


def test_the_members_probe_is_the_probe_modules_with_15_s_and_its_own_user_agent(monkeypatch):
    seen = []

    class R:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, context=None, timeout=None):
        seen.append((req.full_url, req.get_method(), req.get_header("User-agent"), context.verify_mode, context.check_hostname, timeout))
        return R()
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv(pr.MEMBERS_SITE_SETTING, SITE)
    assert pr.PROBES == ROOT / "orchestration" / "http_probe.py" and hasattr(pr.load(pr.PROBES), "probe_urls")
    assert pr.probe_members() == (True, "answered 200 200")
    assert seen == [(u, "GET", "pgdt-promote", ssl.CERT_NONE, False, 15) for u in pr.members_probe()]


def test_the_members_probe_takes_the_site_from_the_host_setting_and_fails_closed_without_it(monkeypatch, tmp_path):
    """The address is a host setting, never a literal (conf/deploy/host.env.template): unset or not one address, nothing is probed and a grid success
    is not recorded."""
    def never(req):
        raise AssertionError("probed")
    assert pr.probe_members(opener=never)[0] is False                                 # unset: conftest points PGDT_HOST_ENV at no file
    with pytest.raises(pr.Refused, match=pr.MEMBERS_SITE_SETTING):
        pr.members_probe()
    with pytest.raises(pr.Refused, match="cannot be probed"):
        pr.plan_finish(pending(), 1, "success", probe=pr.probe_members)
    for bad in ("members.example", "192.0.2.0/24", "192.0.2.53:8443", "0192.0.2.53"):
        monkeypatch.setenv(pr.MEMBERS_SITE_SETTING, bad)
        with pytest.raises(pr.Refused, match="not one IPv4 address"):
            pr.members_probe()
    monkeypatch.delenv(pr.MEMBERS_SITE_SETTING)
    host_env = tmp_path / "host.env"
    host_env.write_text(f"{pr.MEMBERS_SITE_SETTING}={SITE}   # the site\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))                                  # the host env file answers when the environment does not
    assert pr.members_probe() == tuple(f"https://{SITE}:8443{p}" for p in pr.PROBE_PATHS)
    assert pr.HOST_PATHS == ROOT / "dt" / "paths.py"


# ---- the commands against a fake GitHub ----

class FakeGitHub:
    def __init__(self, tags=None, deployments=None, tag_error=None, first=None, staging=None):
        self._tags = dict(TAGS if tags is None else tags)
        self._deployments = deployments or []
        self._staging = staging or {}                    # sha -> its served staging record (None: never served); any other sha served as sdep(sha)
        self.tag_error = tag_error
        self.first = first or {}
        self.calls = []

    def tags(self):
        return {k: None for k in self._tags}

    def tag_commit(self, tag):
        return self._tags.get(tag)

    def on_main(self, sha):
        return True

    def file_at(self, path, sha):
        return {"docs/changelog/grid.md": CHANGELOG, "docs/changelog/data-platform.md": DP_CHANGELOG}[path]

    def first_file(self, path, sha):
        return self.first.get(path)

    def staging_served(self, sha):
        return self._staging[sha] if sha in self._staging else sdep(sha)

    def deployments(self):
        return self._deployments

    def create_tag(self, tag, sha, message):
        self.calls.append(("tag", tag, sha))
        if self.tag_error:
            raise RuntimeError(self.tag_error)

    def create_deployment(self, plan, run_url):
        self.calls.append(("deployment", plan["action"], plan["tag"], plan["sha"]))
        self.bodies = getattr(self, "bodies", []) + [pr.deployment_body(plan, run_url)]
        return 42

    def set_status(self, deployment_id, state, description, run_url):
        self.calls.append(("status", deployment_id, state))
        self.statuses = getattr(self, "statuses", []) + [(description, run_url)]


def test_a_rerun_of_the_failed_deploy_job_finishes_the_deployment_its_first_attempt_failed(monkeypatch, capsys):
    gh = FakeGitHub(deployments=failed_at_attempt_1())
    monkeypatch.setattr(pr, "GitHub", lambda repo, token: gh)
    for k, v in {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "RUN_URL": RUN_URL, "GITHUB_RUN_ATTEMPT": "2"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr.main(["finish", "--deployment-id", "8487134893", "--outcome", "success"]) == 0
    assert gh.calls == [("status", 8487134893, "success")]
    assert gh.statuses == [("promote of data-platform-0.6.10: success; not probed; attempt 2", RUN_URL + "/attempts/2")]
    assert "after the earlier attempt's failure" in capsys.readouterr().out
    monkeypatch.setenv("RUN_URL", f"https://github.com/o/r/actions/runs/{RUN + 1}")      # a finish dispatched as another run writes nothing
    gh.calls.clear()
    assert pr.main(["finish", "--deployment-id", "8487134893", "--outcome", "success"]) == 2
    assert gh.calls == [] and "already ended as failure" in capsys.readouterr().out


def test_promote_cuts_the_tag_then_records_the_deployment_in_progress_and_prints_the_host_steps(capsys, monkeypatch, tmp_path, published):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    gh = FakeGitHub()
    assert pr.cmd_promote(gh, "grid-0.6.0", A, "https://run", published=published) == 0
    assert gh.calls == [("tag", "grid-0.6.0", A), ("deployment", "promote", "grid-0.6.0", A), ("status", 42, "in_progress")]
    assert gh.bodies[0]["payload"]["images"] == digests(A)
    text = summary.read_text(encoding="utf-8")
    assert "release_up.sh lan up" in text and "lan.secrets.env" in text and "checkout of grid-0.6.0" in text
    assert "PGDT_IMAGE_TAG=grid-0.6.0" in text and "deployment_id 42" in text
    assert f"PGDT_API_IMAGE=pgdt-api@{digests(A)['pgdt-api']}" in text and f"PGDT_WEB_IMAGE=pgdt-web@{digests(A)['pgdt-web']}" in text
    assert "build_bundle.py" not in text                # the merge built the images once; nothing is built for prod
    assert "release_up.sh members" not in text          # members is not the stack that serves 8443 (decision 0051, slice 1)


def test_a_grid_promotion_of_a_commit_staging_never_served_by_digest_writes_nothing():
    for staging, refusal in ((None, "staging has no successful deployment record"), (sdep(A, payload={}), "carries no image digests")):
        gh = FakeGitHub(staging={A: staging})
        with pytest.raises(pr.Refused, match=refusal):
            pr.cmd_promote(gh, "grid-0.6.0", A, "")
        assert gh.calls == []


def test_a_promotion_reads_no_host_folder(monkeypatch, published):
    monkeypatch.delenv("PGDT_IMAGE_RECORDS", raising=False)                # the build runner's record folder (image_digests.py) is not read
    gh = FakeGitHub()
    assert pr.cmd_promote(gh, "grid-0.6.0", A, "", published=published) == 0 and gh.bodies[0]["payload"]["images"] == digests(A)
    assert "PGDT_IMAGE_RECORDS" not in (ROOT / "conf" / "deploy" / "promote.py").read_text(encoding="utf-8")


def test_a_data_platform_promotion_carries_no_digests():
    gh = FakeGitHub()
    assert pr.cmd_promote(gh, "data-platform-0.2.2", A, "") == 0
    assert "images" not in gh.bodies[0]["payload"] and [c[0] for c in gh.calls] == ["tag", "deployment", "status"]


def test_when_the_token_may_not_tag_nothing_is_recorded_and_the_as_app_command_is_printed(capsys, published):
    gh = FakeGitHub(tag_error="POST /git/tags: HTTP 403")
    assert pr.cmd_promote(gh, "grid-0.6.0", A, "", published=published) == 3
    assert gh.calls == [("tag", "grid-0.6.0", A)]
    out = capsys.readouterr().out
    assert f"git tag -a grid-0.6.0 {A}" in out and "python -I governance/as_app.py -- git push origin refs/tags/grid-0.6.0" in out


def test_in_a_repository_with_no_tags_an_old_number_is_refused_and_nothing_is_written():
    gh = FakeGitHub(tags={}, first={"docs/changelog/grid.md": CHANGELOG})                # the root's changelog: grid-0.6.0 is the newest release
    with pytest.raises(pr.Refused, match="at or below grid-0.6.0"):
        pr.cmd_promote(gh, "grid-0.6.0", A, "")
    assert gh.calls == []


def test_the_first_changelog_is_read_at_the_oldest_commit_that_touches_it():
    urls = []

    class R:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.body).encode()

    def opener(req):
        urls.append(req.full_url)
        if "/commits?" in req.full_url:
            return R([{"sha": C}, {"sha": B}])                                          # newest first: B is the oldest
        return R({"content": base64.b64encode(CHANGELOG.encode()).decode()})
    assert pr.GitHub("o/r", "t", opener=opener).first_file("docs/changelog/grid.md", A) == CHANGELOG
    assert urls == [f"https://api.github.com/repos/o/r/commits?sha={A}&path=docs/changelog/grid.md&per_page=100&page=1",
                    f"https://api.github.com/repos/o/r/contents/docs/changelog/grid.md?ref={B}"]
    assert pr.GitHub("o/r", "t", opener=lambda req: R([])).first_file("docs/changelog/grid.md", A) is None


def test_a_resumed_promotion_does_not_tag_again(published):
    gh = FakeGitHub(tags={**TAGS, "grid-0.6.0": A})
    assert pr.cmd_promote(gh, "grid-0.6.0", A, "", published=published) == 0
    assert [c[0] for c in gh.calls] == ["deployment", "status"]


def test_a_refusal_writes_nothing_and_exits_2(monkeypatch, capsys):
    gh = FakeGitHub(tags={**TAGS, "grid-0.6.0": B})                  # staging served A: the refusal is the moved tag's
    monkeypatch.setattr(pr, "GitHub", lambda repo, token: gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr.main(["promote", "--tag", "grid-0.6.0", "--sha", A]) == 2
    out = capsys.readouterr().out
    assert gh.calls == [] and "REFUSED" in out and "immutable" in out


def test_main_passes_by_tag_to_the_rollback(monkeypatch, capsys):
    ds = [dep(1, "grid-0.6.0", A, "2026-11-24T14:42:16Z", [("success", "2026-11-24T15:00:00Z")]),
          gdep(2, "grid-0.6.1", B, "2026-11-26T00:00:00Z", [("success", "2026-11-26T01:00:00Z")])]
    gh = FakeGitHub(deployments=ds)
    monkeypatch.setattr(pr, "GitHub", lambda repo, token: gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr.main(["rollback"]) == 2 and gh.calls == []
    assert pr.main(["rollback", "--by-tag"]) == 0
    assert gh.calls == [("deployment", "rollback", "grid-0.6.0", A), ("status", 42, "in_progress")]
    assert "PGDT_API_IMAGE=\n" in capsys.readouterr().out


def test_rollback_records_a_redeploy_of_the_targets_digests_and_prints_the_pins(capsys):
    gh = FakeGitHub(deployments=history())
    assert pr.cmd_rollback(gh, "") == 0
    assert gh.calls == [("deployment", "rollback", "grid-0.6.0", C), ("status", 42, "in_progress")]
    payload = gh.bodies[0]["payload"]
    assert payload["images"] == digests(C) and payload["rolled_back_from_tag"] == "grid-0.6.2" and payload["target_deployment"] == 3
    out = capsys.readouterr().out
    assert f"PGDT_API_IMAGE=pgdt-api@{digests(C)['pgdt-api']}\nPGDT_WEB_IMAGE=pgdt-web@{digests(C)['pgdt-web']}" in out
    assert "./conf/gateway/release_up.sh lan up" in out and "clean checkout of grid-0.6.0" in out


GHCR = {"api": "ghcr.io/zetrach-solution/pgdt-api@sha256:" + "1" * 64, "web": "ghcr.io/zetrach-solution/pgdt-web@sha256:" + "2" * 64,
        "engine": "ghcr.io/zetrach-solution/pgdt-substation-load@sha256:" + "3" * 64}


def test_a_rollback_copies_its_targets_ghcr_references_and_names_the_release_command(capsys):
    ds = history()
    ds[2]["payload"]["ghcr"] = dict(GHCR)                                                   # grid-0.6.0, the target, went through the release gate
    gh = FakeGitHub(deployments=ds)
    assert pr.cmd_rollback(gh, "") == 0
    assert gh.bodies[0]["payload"]["ghcr"] == GHCR
    assert "staging_deploy.py images --environment production --release grid-0.6.0" in capsys.readouterr().out
    assert "ghcr" not in pr.deployment_body(pr.plan_rollback(history()), "")["payload"]      # a target recorded before the gate carries none, and gets none


@pytest.mark.parametrize("ghcr", [{"api": GHCR["api"]}, {**GHCR, "web": "ghcr.io/zetrach-solution/pgdt-web:latest"},
                                  {**GHCR, "api": "docker.io/x/pgdt-api@sha256:" + "1" * 64}, [GHCR["api"], GHCR["web"]], "x"])
def test_ghcr_of_refuses_a_record_whose_references_are_not_ghcr_digests(ghcr):
    assert pr.ghcr_of(dep(1, "grid-0.6.0", A, "t", payload={"ghcr": GHCR})) == GHCR
    assert pr.ghcr_of(dep(1, "grid-0.6.0", A, "t")) is None
    with pytest.raises(pr.Refused, match="names its GHCR references as"):
        pr.ghcr_of(dep(1, "grid-0.6.0", A, "t", payload={"ghcr": ghcr}))


def test_github_without_a_token_sends_no_authorization_header():
    seen = []

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"[]"

    def opener(req):
        seen.append(dict(req.header_items()))
        return R()
    pr.GitHub("o/r", opener=opener).deployments()
    pr.GitHub("o/r", "t", opener=opener).deployments()
    assert "Authorization" not in seen[0] and seen[1]["Authorization"] == "Bearer t"


def test_a_refused_rollback_records_nothing():
    gh = FakeGitHub(deployments=history(), staging={C: None})          # the target's commit has no served staging record
    with pytest.raises(pr.Refused, match="staging has no successful deployment record of cccccccccc"):
        pr.cmd_rollback(gh, "")
    assert gh.calls == []


def test_status_shows_the_digests_of_each_record(capsys):
    assert pr.cmd_status(FakeGitHub(deployments=history())) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["images"] == digests(E) and rows[0]["by_tag"] is False
    assert next(r for r in rows if r["tag"] == "data-platform-0.3.0")["images"] is None


def test_an_annotated_tag_is_read_through_to_its_commit():
    answers = {"/git/ref/tags/grid-0.6.0": {"object": {"type": "tag", "sha": "t1"}}, "/git/tags/t1": {"object": {"type": "commit", "sha": A}}}

    class R:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.body).encode()

    def opener(req):
        path = req.full_url.split("/repos/o/r", 1)[1]
        if path not in answers:
            raise urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(b""))
        return R(answers[path])
    gh = pr.GitHub("o/r", "t", opener=opener)
    assert gh.tag_commit("grid-0.6.0") == A
    assert gh.tag_commit("grid-9.9.9") is None


def test_staging_served_reads_the_staging_deployment_records_of_the_commit_and_their_statuses():
    urls = []
    answers = {f"/deployments?environment=staging&task=deploy%3Aimages&sha={A}&per_page=100&page=1":
               [{"id": 7, "sha": A, "ref": A, "task": "deploy:images", "environment": "staging", "created_at": "t"}],
               "/deployments/7/statuses?per_page=100&page=1": [{"id": 1, "state": "success", "created_at": "2026-11-25T00:00:00Z"}]}

    class R:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.body).encode()

    def opener(req):
        path = req.full_url.split("/repos/o/r", 1)[1]
        urls.append(path)
        return R(answers.get(path, []))
    assert pr.GitHub("o/r", "t", opener=opener).staging_served(A)["id"] == 7
    assert pr.GitHub("o/r", "t", opener=opener).staging_served(B) is None
    assert not any("actions/workflows" in u for u in urls)


# ---- the plan job's check, and a re-run of the record job (#981) ----

def test_check_runs_the_checks_writes_nothing_and_hands_the_plan_its_product(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    gh = FakeGitHub(deployments=history())
    assert pr.cmd_promote(gh, "data-platform-0.2.2", A, RUN_URL, check=True) == 0
    assert pr.cmd_rollback(gh, RUN_URL, check=True) == 0
    assert pr.cmd_finish(FakeGitHub(deployments=pending()), 1, "success", RUN_URL, check=True) == 0      # a grid success: the probe is the gate's
    assert gh.calls == []
    assert out.read_text(encoding="utf-8") == ("product=data-platform\ntag=data-platform-0.2.2\n" "product=grid\ntag=grid-0.6.0\n"
                                               "product=grid\ntag=grid-0.6.0\n")


def test_a_grid_check_hands_the_plan_the_ghcr_references_of_the_published_record_and_refuses_without_one(tmp_path, monkeypatch, published):
    out, summ, record = tmp_path / "out", tmp_path / "summary.md", pathlib.Path(published)
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summ))
    names = ("pgdt-api", "pgdt-web", "pgdt-substation-load")
    rec = json.loads(record.read_text(encoding="utf-8"))
    for check in (True, False):                                                                              # the plan job and the record job alike
        with pytest.raises(pr.Refused, match="no published GHCR record.*--published was not given"):
            pr.cmd_promote(FakeGitHub(), "grid-0.6.0", A, RUN_URL, check=check)
    assert not out.exists()
    gh = FakeGitHub()
    assert pr.cmd_promote(gh, "grid-0.6.0", A, RUN_URL, check=True, published=str(record)) == 0 and gh.calls == []
    refs = {flag: rec["images"][n]["ref"] for n, flag in zip(names, ("api", "web", "engine"), strict=True)}
    assert out.read_text(encoding="utf-8") == f"product=grid\ntag=grid-0.6.0\napi_ref={refs['api']}\nweb_ref={refs['web']}\nengine_ref={refs['engine']}\n"
    line = "staging_deploy.py images --environment production --release grid-0.6.0"
    assert "staging_deploy.py images" not in summ.read_text(encoding="utf-8")                             # the check records nothing, so it names no command
    with pytest.raises(pr.Refused, match="no published GHCR record.*cannot be read"):
        pr.cmd_promote(FakeGitHub(), "grid-0.6.0", A, RUN_URL, check=True, published=str(tmp_path / "absent.json"))   # no publish run: no promotion
    with pytest.raises(pr.Refused, match="no published GHCR record.*not bbbbbbbbbb"):
        pr.ghcr_refs(record, B)                                                                                  # never another commit's images
    assert pr.cmd_promote(gh, "grid-0.6.0", A, "https://run", published=str(record)) == 0                   # the record job prints the --release line
    assert line in summ.read_text(encoding="utf-8").rsplit("deployment_id 42", 1)[0].rsplit("Recorded deployment", 1)[1]
    assert "--api" not in summ.read_text(encoding="utf-8") and "release_up.sh lan up" in summ.read_text(encoding="utf-8")
    assert gh.bodies[0]["payload"]["ghcr"] == refs and pr.ghcr_of(gh.bodies[0]) == refs                    # the record carries what the gate passed


def test_a_refused_check_writes_nothing_and_exits_2(monkeypatch, capsys):
    gh = FakeGitHub(tags={**TAGS, "grid-0.6.0": B})
    monkeypatch.setattr(pr, "GitHub", lambda repo, token: gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr.main(["promote", "--tag", "grid-0.6.0", "--sha", A, "--check"]) == 2
    assert gh.calls == [] and "immutable" in capsys.readouterr().out
    monkeypatch.setattr(pr, "GitHub", lambda repo, token: FakeGitHub())
    assert pr.main(["promote", "--tag", "grid-0.6.0", "--sha", A, "--check"]) == 2                   # a grid promotion names its published record
    assert "--published was not given" in capsys.readouterr().out


def test_a_rerun_of_the_record_job_takes_over_the_record_its_earlier_attempt_wrote(tmp_path, monkeypatch):
    """A re-run of the record job (Re-run failed jobs) runs promote.py again: it finds the record of its run's earlier attempt (the payload's run_url)
    and hands it on, tagging and recording nothing twice; the deploy job's finish then appends the later attempt's status."""
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    earlier = dep(42, "data-platform-0.2.2", A, "2026-12-18T00:00:00Z", [("in_progress", "2026-12-18T00:00:01Z", RUN_URL),
                                                                        ("failure", "2026-12-18T00:30:00Z", RUN_URL + "/attempts/1")],
                  payload={"product": "data-platform", "run_url": RUN_URL})
    gh = FakeGitHub(tags={**TAGS, "data-platform-0.2.2": A}, deployments=[earlier])
    assert pr.cmd_promote(gh, "data-platform-0.2.2", A, RUN_URL) == 0
    assert pr.cmd_promote(gh, "data-platform-0.2.2", A, RUN_URL, check=True) == 0             # the plan job of a re-run of all jobs
    assert gh.calls == []
    assert out.read_text(encoding="utf-8") == "deployment_id=42\nproduct=data-platform\ntag=data-platform-0.2.2\n" * 2
    with pytest.raises(pr.Refused, match="already has a recorded production deployment"):    # another run: refused, as before
        pr.cmd_promote(gh, "data-platform-0.2.2", A, f"https://github.com/o/r/actions/runs/{RUN + 1}")
    assert pr.plan_finish([earlier], 42, "success", run=(RUN, 2))["follows"] == "failure"
    back = dep(43, "data-platform-0.2.1", B, "2026-12-18T01:00:00Z", [("in_progress", "2026-12-18T01:00:01Z", RUN_URL)], task="rollback",
               payload={"run_url": RUN_URL, "rolled_back_from_tag": "data-platform-0.2.2"})
    gh = FakeGitHub(deployments=[back])
    assert pr.cmd_rollback(gh, RUN_URL) == 0 and gh.calls == []                                # the same target, never one release further back
    assert out.read_text(encoding="utf-8").endswith("deployment_id=43\nproduct=data-platform\ntag=data-platform-0.2.1\n")


# ---- the workflow ----

def workflow():
    return yaml.safe_load((ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8"))


def test_the_workflow_runs_only_by_hand_one_at_a_time_and_never_cancels():
    wf = workflow()
    on = wf.get("on") or wf.get(True)
    assert set(on) == {"workflow_dispatch"}
    assert set(on["workflow_dispatch"]["inputs"]["action"]["options"]) == {"promote", "rollback", "finish", "status"}
    assert "concurrency" not in wf                                         # per job: a read never queues behind a record
    for name in ("gate", "record"):                                        # the approval and the record: two promotions never pass the same check
        assert wf["jobs"][name]["concurrency"] == {"group": "production-promotion", "cancel-in-progress": False}, name
    assert wf["jobs"]["deploy"]["concurrency"] == {"group": "deploy-pgdt-svc", "cancel-in-progress": False}
    assert wf["jobs"]["status"]["concurrency"] == {"group": "production-promotion-status-${{ github.run_id }}", "cancel-in-progress": False}
    assert "concurrency" not in wf["jobs"]["plan"]                         # a check writes nothing, so it waits behind nothing
    assert wf["permissions"] == {"contents": "read"}


def test_a_dispatch_from_any_branch_but_main_runs_no_job():
    jobs = workflow()["jobs"]
    assert set(jobs) == {"status", "plan", "gate", "record", "deploy"}
    for name, job in jobs.items():
        cond = job["if"].replace("${{", "").replace("}}", "").strip()
        assert cond.lstrip("(").startswith("github.ref == 'refs/heads/main' && "), name


# A write, as far as a workflow's text shows one: a tag or a push by git, a ref or a tag object or a release through the API.
WRITES = re.compile(r"\bgit\s+(push|tag)\b|/git/(refs|tags)\b|\bgh\s+(release|api)\b|/releases\b")


def _needed_by(jobs, name):
    """Every job that `name` needs, directly or through another."""
    needs = jobs[name].get("needs") or []
    needs = [needs] if isinstance(needs, str) else list(needs)
    return set(needs).union(*(_needed_by(jobs, n) for n in needs))


def test_one_job_references_the_production_environment_and_no_job_before_it_writes():
    """#981, GitHub's pattern: one protected environment, referenced by one job, the gate. GitHub asks for one approval per job that references a protected
    environment, and again on a re-run of that job. The jobs before it only check: read scopes, promote.py with --check, no tag. Every job that writes needs
    the gate, so it runs only after the approved job succeeded, and asks for no second approval."""
    jobs = workflow()["jobs"]
    text = (ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8")
    assert {n: j["environment"] for n, j in jobs.items() if "environment" in j} == {"gate": "production"}
    assert len(re.findall(r"^\s+environment:", text, re.M)) == 1 and "production-deploy" not in text
    before = _needed_by(jobs, "gate")
    assert before == {"plan"}
    for name in before | {"status"}:
        assert set(jobs[name]["permissions"].values()) == {"read"}, name
        for step in jobs[name]["steps"]:
            run = step.get("run", "")
            assert not WRITES.search(run), (name, step.get("name"))
            for call in re.findall(r"conf/deploy/promote\.py[^\n]*", run):
                assert call.rstrip().endswith("--check") or call.rstrip().endswith("promote.py status"), (name, call)
    assert jobs["plan"]["runs-on"] == "ubuntu-latest" and jobs["status"]["runs-on"] == "ubuntu-latest"     # they read GitHub's records only
    # Every write comes after the approval: the gate's finish, the record job's tag and record, the deploy job's outcome (promote.py without --check).
    writers = {n for n, j in jobs.items() if any("write" in v for v in j["permissions"].values())}
    assert writers == {"gate", "record", "deploy"}
    assert all("gate" in _needed_by(jobs, n) for n in writers - {"gate"})
    assert jobs["record"]["needs"] == "gate" and jobs["deploy"]["needs"] == "record"
    for name in writers:
        calls = [c for s in jobs[name]["steps"] for c in re.findall(r"conf/deploy/promote\.py[^\n]*", s.get("run", ""))]
        assert calls and not any("--check" in c for c in calls), name


def test_least_privilege_the_self_hosted_jobs_never_write_contents_and_the_tag_is_cut_on_a_github_hosted_runner():
    """The reviewer's finding on #981: a self-hosted runner runs the account's own code (pgdt-svc's clone: install_user_env.sh, host_tasks.py, the Airflow
    restart) for up to 7 hours, so its token is what the deploy needs and no more, as deploy-svc's was: contents read, deployments write. The one scope that
    writes contents, for the annotated release tag, is the record job's alone, on a GitHub-hosted runner and in no environment."""
    jobs = workflow()["jobs"]
    deploy_svc = {"contents": "read", "deployments": "write"}                     # deploy-svc's token before #981
    assert jobs["gate"]["permissions"] == deploy_svc and jobs["deploy"]["permissions"] == deploy_svc
    assert jobs["deploy"]["runs-on"] == ["self-hosted", "linux", "pgdt-svc"]
    record = jobs["record"]
    assert record["permissions"] == {"contents": "write", "deployments": "write", "actions": "read"}           # actions: the published record (#1414)
    assert record["runs-on"] == "ubuntu-latest" and "environment" not in record
    assert {n for n, j in jobs.items() if j["permissions"].get("contents") == "write"} == {"record"}


def test_no_job_on_a_self_hosted_runner_holds_contents_write_in_any_workflow():
    """A job is GitHub-hosted only when its runs-on is a literal ubuntu-* label; any other (a list with self-hosted, or an expression such as promote.yml's
    gate) counts as self-hosted. A job that calls a reusable workflow has no runner of its own: the called workflow's jobs are checked in their own file."""
    bad = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for name, job in (wf.get("jobs") or {}).items():
            runs_on = job.get("runs-on")
            if runs_on is None or (isinstance(runs_on, str) and runs_on.startswith("ubuntu-")):
                continue
            perms = job.get("permissions", wf.get("permissions"))
            if perms in ("write-all", None) or (isinstance(perms, dict) and perms.get("contents") == "write"):
                bad.append(f"{path.name}:{name}")
    assert not bad, bad


def test_the_plan_sends_a_data_platform_gate_to_pgdt_svc_and_everything_else_to_the_members_sites_host():
    """The gate runs where production changes: pgdt-svc for a data-platform promotion or rollback (decision 0073), the members' site's host for a grid
    promotion or rollback and every finish (its probe reaches the site's LAN address). Both label sets are declared runners; governance/runner_labels.py cannot
    resolve an expression, so this test holds them."""
    jobs = workflow()["jobs"]
    gate = jobs["gate"]
    assert gate["needs"] == "plan" and gate["runs-on"] == "${{ fromJSON(needs.plan.outputs.runner) }}"
    m = re.fullmatch(r"\$\{\{ \((.+)\) && '(\[.+?\])' \|\| '(\[.+?\])' \}\}", jobs["plan"]["outputs"]["runner"])
    assert m and m.group(1) == "steps.check.outputs.product == 'data-platform' && inputs.action != 'finish'"
    svc, host = json.loads(m.group(2)), json.loads(m.group(3))
    assert svc == ["self-hosted", "linux", "pgdt-svc"] and host == ["self-hosted", "deploy-staging"]
    runners = rl.load_runners(ROOT / ".github" / "runners.yaml")
    for labels in (svc, host):
        assert any(rl.custom(frozenset(labels)) <= held for held in runners.values()), labels
    for name in ("gate", "deploy"):
        assert rl.SAME_REPOSITORY["pull_request"] in rl.condition(jobs[name]), name     # never a fork's event (#1809)
    # After the checkout, the gate runs only finish, on the members' site's host, in Windows PowerShell; a promotion or rollback holds the approval only.
    steps = gate["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert [s.get("uses", s.get("id")) for s in steps[1:]] == ["./.github/actions/setup-pgdt", "finish"]
    assert all(s["if"] == "${{ inputs.action == 'finish' }}" for s in steps[1:])
    assert steps[2]["shell"].startswith("powershell") and steps[2]["timeout-minutes"] == 15
    assert "promote.py finish" in steps[2]["run"]


def test_the_deploy_steps_on_pgdt_svc_take_their_target_from_the_record_job():
    jobs = workflow()["jobs"]
    record = {s.get("id") or s.get("name") or s["uses"]: s for s in jobs["record"]["steps"]}["record"]
    assert ".venv/bin/python conf/deploy/promote.py" in record["run"]
    assert jobs["record"]["outputs"] == {k: f"${{{{ steps.record.outputs.{k} }}}}" for k in ("deployment_id", "product", "tag")}
    deploy = jobs["deploy"]
    assert deploy["env"]["TAG"] == "${{ needs.record.outputs.tag }}"
    assert "needs.record.outputs.product == 'data-platform'" in deploy["if"]
    assert deploy["defaults"]["run"] == {"shell": "bash", "working-directory": "/home/pgdt-svc/pgdt/repo"}
    steps = {s.get("id") or s.get("name") or s["uses"]: s for s in deploy["steps"]}
    assert not any(str(s.get("uses", "")).startswith("actions/checkout") for s in deploy["steps"])     # the account's clone is the code that deploys
    assert '--to "$TAG"' in steps["move the clone to the tag, with its environments and the private data root"]["run"]
    finish = steps["finish"]
    assert finish["env"]["DEPLOYMENT_ID"] == "${{ needs.record.outputs.deployment_id }}" and finish["if"] == "${{ !cancelled() }}"
    assert all("shell" not in s and ".venv/Scripts" not in s["run"] and "$env:" not in s["run"] for s in deploy["steps"])


def test_the_deploy_job_puts_the_accounts_tools_first_on_path():
    # 2026-12-12: the runner kept the PATH it was registered with, without ~/.local/bin, so no uv was found and the move failed.
    assert workflow()["jobs"]["deploy"]["steps"][0]["run"] == 'echo "$HOME/.local/bin" >> "$GITHUB_PATH"'


def test_the_inputs_reach_the_script_through_the_environment_only():
    text = (ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8")
    for job in workflow()["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step.get("name")
    assert "secrets." not in text and "release_up.sh" not in " ".join(s.get("run", "") for j in workflow()["jobs"].values() for s in j["steps"])


def test_by_tag_reaches_the_check_and_the_record_through_the_environment():
    wf = workflow()
    by_tag = (wf.get("on") or wf.get(True))["workflow_dispatch"]["inputs"]["by_tag"]
    assert by_tag["type"] == "boolean" and by_tag["default"] is False
    steps = [s for s in wf["jobs"]["plan"]["steps"] + wf["jobs"]["record"]["steps"] if s.get("id") in ("check", "record")]
    assert [s["id"] for s in steps] == ["check", "record"]
    for step in steps:
        assert step["env"]["PROMOTE_BY_TAG"] == "${{ inputs.by_tag }}" and "--by-tag" in step["run"], step["id"]


# ---- the release gate of a grid promotion (#1414, part B) ----

GRID = "${{ inputs.action == 'promote' && startsWith(inputs.tag, 'grid-') }}"
PUBLISHED_ARG = '--published "$RUNNER_TEMP/published/image-digests.json"'


def _download(steps):
    return next(s for s in steps if "gh run download" in s.get("run", ""))


def test_the_plan_and_the_record_job_both_download_the_commits_published_record_and_pass_it_for_a_grid_promotion():
    """promote.py refuses a grid promotion without --published, in the plan (--check) and in the record job alike: each downloads the record of the push run
    of build_images.yml that built the commit, with its own read-only actions scope."""
    jobs = workflow()["jobs"]
    for name, sid in (("plan", "check"), ("record", "record")):
        steps = jobs[name]["steps"]
        dl, call = _download(steps), next(s for s in steps if s.get("id") == sid)
        assert dl["if"] == GRID and steps.index(dl) < steps.index(call), name
        assert dl["env"]["PROMOTE_SHA"] == "${{ inputs.sha }}" and dl["env"]["GH_TOKEN"] == "${{ github.token }}", name
        assert '--workflow build_images.yml --commit "$PROMOTE_SHA" --branch main --event push' in dl["run"], name
        assert 'gh run download "$run_id" -n image-digests -D "$RUNNER_TEMP/published"' in dl["run"], name
        assert PUBLISHED_ARG in call["run"] and "grid-*" in call["run"], name
        assert jobs[name]["permissions"]["actions"] == "read", name
    assert "promote:grid-*" in next(s for s in jobs["record"]["steps"] if s.get("id") == "record")["run"]     # a promotion's, never a rollback's


def test_the_plan_verifies_then_scans_each_grid_digest_before_the_approval():
    """The release gate: build provenance verified as staging_deploy.py verifies it, before grype pulls anything; a critical finding with a fix fails the plan,
    so no approval is asked for; the count per image is printed and kept."""
    sd_spec = importlib.util.spec_from_file_location("staging_deploy", ROOT / "conf" / "deploy" / "staging_deploy.py")
    sd = importlib.util.module_from_spec(sd_spec)
    sd_spec.loader.exec_module(sd)
    plan = workflow()["jobs"]["plan"]
    assert plan["permissions"] == {"contents": "read", "deployments": "read", "actions": "read", "attestations": "read"}
    steps = plan["steps"]
    check = next(s for s in steps if s.get("id") == "check")
    config = next(s for s in steps if "image_digests.py grype-config" in s.get("run", ""))
    verify = next(s for s in steps if s.get("id") == "verify")
    scans = [s for s in steps if s.get("uses", "").startswith("anchore/scan-action@")]
    count = next(s for s in steps if s.get("name") == "the count of critical findings with a fix, per image")
    keep = next(s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert config["if"] == verify["if"] == GRID
    assert steps.index(check) < steps.index(config) < steps.index(verify) < min(map(steps.index, scans))
    assert max(map(steps.index, scans)) < steps.index(count) < steps.index(keep)
    assert verify["env"] == {"GH_TOKEN": "${{ github.token }}", "API_REF": "${{ steps.check.outputs.api_ref }}", "WEB_REF": "${{ steps.check.outputs.web_ref }}"}
    one = " ".join(verify["run"].replace("\\\n", " ").replace('"', "").split())
    assert " ".join(sd.verify_command("$ref")) in one and 'for ref in "$API_REF" "$WEB_REF"' in verify["run"]
    assert [s["with"]["image"] for s in scans] == ["${{ steps.check.outputs.api_ref }}", "${{ steps.check.outputs.web_ref }}"]
    for s in scans:
        assert s["if"] == "${{ !cancelled() && steps.verify.outcome == 'success' }}"                           # never an unverified digest
        assert s["with"]["config"] == "${{ runner.temp }}/grype.yaml" and '--out "$RUNNER_TEMP/grype.yaml"' in config["run"]
        assert s["with"]["only-fixed"] is True and s["with"]["severity-cutoff"] == "critical" and s["with"]["fail-build"] is True
        assert "continue-on-error" not in s and s["with"]["output-format"] == "json"
    files = [s["with"]["output-file"].replace("${{ runner.temp }}", "$RUNNER_TEMP") for s in scans]
    assert files == [f"$RUNNER_TEMP/grype-{i}.json" for i in count["env"]["IMAGES"].split()] and '"$RUNNER_TEMP/grype-$image.json"' in count["run"]
    assert 'tee -a "$GITHUB_STEP_SUMMARY"' in count["run"]                                                     # printed and in the summary; jq, no homegrown code
    assert count["if"] == keep["if"] == "${{ !cancelled() && steps.verify.outcome == 'success' }}"
    assert keep["with"]["name"] == "promotion-findings" and keep["with"]["path"] == "${{ runner.temp }}/grype-pgdt-*.json"


def test_every_action_of_promote_yml_is_pinned_by_a_full_commit_sha():
    for job in workflow()["jobs"].values():
        for s in job["steps"]:
            if "uses" in s:
                assert s["uses"].startswith("./") or re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", s["uses"]), s["uses"]
