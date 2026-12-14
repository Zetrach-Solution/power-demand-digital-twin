"""The Docker hygiene of a user-space host account (RUNBOOK.md, "Runner pool on ESI", "A user-space host (no sudo)"): orchestration/docker_hygiene/prune.py,
run daily by the user unit pgdt-docker-hygiene.service of conf/deploy/host_tasks.yaml. No docker: the CLI is a stand-in that answers from a table of images
and containers and records every call. The keep list's sources are held equal to the modules that own them."""
import ast
import calendar
import importlib.util
import json
import pathlib
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("pgdt_docker_hygiene", ROOT / "orchestration" / "docker_hygiene" / "prune.py")
dh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dh)

NOW = 1_800_000_000
SHA = "a" * 40
KEYCLOAK = "sha256:0aae0de7fca85525f727d3354df17896092de8bb26ae4c12d89c77e5df8cbce4"   # conf/gateway/compose.yaml pins it


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".123456789Z"


def digest(c):
    return "sha256:" + c * 64


def image(c, tags=(), names=(), age_h=72, size=2_000_000_000, tagged_h=None):
    meta = {"LastTagTime": stamp(NOW - tagged_h * 3600) if tagged_h is not None else "0001-01-01T00:00:00Z"}
    return {"Id": digest(c), "RepoTags": list(tags), "RepoDigests": list(names), "Created": stamp(NOW - age_h * 3600), "Size": size, "Metadata": meta}


class FakeDocker:
    """subprocess.run's signature for the docker CLI: `image ls`, `image inspect`, `ps --all`, `container inspect` answer from the tables;
    `image prune`, `image rm` and the buildx calls are recorded and answered."""

    def __init__(self, images, containers=None, fail_rm=(), volumes=()):
        self.images = {i["Id"]: i for i in images}
        self.containers = dict(containers or {})          # container id: image id
        self.volumes = {v["Name"]: v for v in volumes}    # every volume; `InUse` marks one a container is on
        self.fail_rm, self.calls = set(fail_rm), []

    def __call__(self, argv, capture_output=True, text=True, env=None, timeout=None):
        args = list(argv[1:])
        self.calls.append(args)
        out, code = "", 0
        if args[:2] == ["image", "ls"]:
            out = "".join(f"{i}\n" for i in self.images)
        elif args[:2] == ["image", "inspect"]:
            out = json.dumps([self.images[i] for i in args[2:]])
        elif args[0] == "ps":
            out = "".join(f"{c}\n" for c in self.containers)
        elif args[:2] == ["container", "inspect"]:
            out = "".join(f"{self.containers[c]}\n" for c in args[4:])
        elif args[:2] == ["image", "prune"]:
            out = "Deleted Images:\ndeleted: sha256:...\n\nTotal reclaimed space: 1.2GB\n"
        elif args[:2] == ["image", "rm"]:
            code = 1 if set(args[2:]) & self.fail_rm else 0
            out = "".join(f"Untagged: {n}\n" for n in args[2:])
        elif args[:2] == ["buildx", "du"]:
            out = "ID\tRECLAIMABLE\tSIZE\tLAST ACCESSED\nabc\ttrue\t1GB\t3 days ago\nShared:\t\t19.6GB\nPrivate:\t14.9GB\nReclaimable:\t14.9GB\nTotal:\t\t34.5GB\n"
        elif args[:2] == ["buildx", "prune"]:
            out = "ID\tRECLAIMABLE\tSIZE\nTotal:\t14.5GB\n"
        elif args[:2] == ["volume", "ls"]:
            dangling = "dangling=true" in args
            out = "".join(f"{n}\n" for n, v in self.volumes.items() if not (dangling and v.get("InUse")))
        elif args[:2] == ["volume", "inspect"]:
            out = json.dumps([{k: x for k, x in self.volumes[v].items() if k != "InUse"} for v in args[2:]])
        else:
            raise AssertionError(f"unexpected docker call {args}")
        return subprocess.CompletedProcess(argv, code, out, "error" if code else "")

    def verb(self, *verb):
        return [a for a in self.calls if a[:len(verb)] == list(verb)]


def records(folder, api_digest):
    """One image record of conf/deploy/image_digests.py's form, naming `api_digest` for pgdt-api."""
    folder.mkdir()
    imgs = {n: {"digest": digest(c), "built_by": SHA, "tag": f"{n}:{SHA}"} for n, c in (("pgdt-api", "0"), ("pgdt-web", "1"), ("pgdt-pubdb", "2"))}
    imgs["pgdt-api"]["digest"] = api_digest
    imgs["pgdt-pubdb"]["dockerfile_blob"] = "b" * 40
    (folder / f"{SHA}.json").write_text(json.dumps({"schema": 1, "commit": SHA, "built_at": "2026-12-01T00:00:00Z", "images": imgs}), encoding="utf-8")
    return folder


def deploy_log(home, pins):
    path = home / "pgdt" / "staging" / "deploys.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"id": 1, "action": "deploy", "outcome": "served", "images": pins}) + "\n", encoding="utf-8")


def the_store():
    """Today's account, as `docker system df` and `docker images` showed it on 2026-12-04, with one image of each rule."""
    return [
        image("1", tags=["pgdt-runner:latest"], age_h=30),
        image("2", tags=["pgdt-runner:prev"], age_h=200),
        image("3", tags=["pgdt-postgis-h3:16-3.4-h3.4.2.2"], age_h=900),                 # the development database's, named by docker-compose.yml
        image("4", tags=["pgdt-agent:e2-test"], age_h=48),                              # a test image nothing uses: goes
        image("5", tags=["pgdt-agent:today"], age_h=2),                                 # inside the grace period: stays
        image("6", names=["ghcr.io/astral-sh/uv@" + digest("6")], age_h=2000),           # a base image no Dockerfile pins any more: goes
        image("7", names=["quay.io/keycloak/keycloak@" + KEYCLOAK], age_h=2000) | {"Id": KEYCLOAK},   # pinned by the compose files: stays
        image("8", tags=["pgdt-api:" + SHA], age_h=100),                                 # recorded: stays
        image("9", tags=["pgdt-web:" + "c" * 40], age_h=100),                            # deployed to staging: stays
        image("a", tags=["someone/else:1"], age_h=100),                                 # a stopped container's: stays
        image("b", age_h=100),                                                          # dangling: docker image prune takes it
        image("d", tags=["pulled/today:1"], age_h=5000, tagged_h=3),                     # created long ago, pulled and tagged today: stays
    ]


def run(tmp_path, store, dry_run=False, environ=None, containers=None, fail_rm=(), root=None, capsys=None):
    fake = FakeDocker(store, containers if containers is not None else {"c" * 64: digest("a")}, fail_rm)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock", **(environ or {})}
    rc = dh.run(dh.Docker("/home/u/bin/docker", run=fake, environ=env), env, home, NOW, dry_run, root or dh.ROOT)
    return rc, fake


@pytest.fixture()
def account(tmp_path):
    """The home with a staging deploy log that names pgdt-web's digest, and a records folder that names pgdt-api's."""
    home = tmp_path / "home"
    home.mkdir()
    deploy_log(home, {"pgdt-web": "pgdt-web@" + digest("9")})
    return {dh.RECORDS_ENV: str(records(tmp_path / "records", digest("8")))}


# ---- the run


def test_the_unkept_images_go_and_the_keep_list_the_in_use_and_the_young_stay(tmp_path, account, capsys):
    rc, fake = run(tmp_path, the_store(), environ=account)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert fake.verb("image", "rm") == [["image", "rm", "pgdt-agent:e2-test"], ["image", "rm", "ghcr.io/astral-sh/uv@" + digest("6")]]
    for kept, why in (("pgdt-runner:latest", "the configuration names pgdt-runner:latest"), ("pgdt-runner:prev", "the configuration names pgdt-runner:prev"),
                      ("pgdt-postgis-h3:16-3.4-h3.4.2.2", "the configuration names pgdt-postgis-h3"), ("pgdt-agent:today", "younger than 24 h"),
                      ("quay.io/keycloak/keycloak@" + KEYCLOAK, "its digest is recorded, deployed or pinned"), ("pgdt-api:" + SHA, "its digest is recorded"),
                      ("pgdt-web:" + "c" * 40, "its digest is recorded, deployed"), ("someone/else:1", "a container uses it"),
                      ("pulled/today:1", "younger than 24 h")):
        assert f"[docker-hygiene] keep {kept} 2.00 GB: {why}" in out, kept
    assert "[docker-hygiene] remove pgdt-agent:e2-test 2.00 GB: no container uses it, nothing keeps it, older than 24 h" in out
    assert f"[docker-hygiene] remove dangling {digest('b')[:19]} 2.00 GB" in out
    assert fake.verb("image", "prune") == [["image", "prune", "--force", "--filter", "until=24h"]]
    assert fake.verb("buildx", "prune") == [["buildx", "prune", "--force", "--max-used-space", "20gb"]]
    assert "build cache total 34.5GB, reclaimable 14.9GB: trimmed to 20gb" in out
    assert len([ln for ln in out.splitlines() if ln.startswith(("[docker-hygiene] keep ", "[docker-hygiene] remove ")) and "keep list" not in ln]) == len(the_store())


def test_the_keep_lists_sources_are_reported_in_one_line(tmp_path, account, capsys):
    run(tmp_path, the_store(), environ=account)
    line = next(ln for ln in capsys.readouterr().out.splitlines() if "keep list:" in ln)
    assert "3 recorded digests" in line and "1 deployed digests from ~/pgdt/staging/deploys.jsonl" in line


def test_a_dry_run_removes_nothing_and_says_what_it_would(tmp_path, account, capsys):
    rc, fake = run(tmp_path, the_store(), dry_run=True, environ=account)
    out = capsys.readouterr().out
    assert rc == 0
    assert not fake.verb("image", "rm") and not fake.verb("image", "prune") and not fake.verb("buildx", "prune")
    assert "would remove pgdt-agent:e2-test 2.00 GB" in out and f"would remove dangling {digest('b')[:19]}" in out
    assert "would trim it to 20gb" in out and "[docker-hygiene] keep pgdt-runner:prev" in out
    assert {tuple(a[:2]) for a in fake.calls} <= {("image", "ls"), ("image", "inspect"), ("ps", "--all"), ("container", "inspect"), ("buildx", "du"),
                                                  ("volume", "ls")}


def test_an_image_a_stopped_or_running_container_uses_stays_whatever_its_name_or_age(tmp_path, capsys):
    store = [image("4", tags=["pgdt-agent:e2-test"], age_h=500), image("b", age_h=500)]
    rc, fake = run(tmp_path, store, containers={"c" * 64: digest("4"), "e" * 64: digest("b")})
    out = capsys.readouterr().out
    assert rc == 0 and not fake.verb("image", "rm")
    assert "keep pgdt-agent:e2-test 2.00 GB: a container uses it" in out and f"keep {digest('b')[:19]} 2.00 GB: a container uses it" in out
    assert fake.verb("ps") == [["ps", "--all", "--quiet", "--no-trunc"]]                       # stopped containers count too


@pytest.mark.parametrize("age_h, tagged_h, goes", [(23, None, False), (25, None, True), (5000, 23, False), (5000, 25, True)])
def test_the_grace_period_runs_from_the_newer_of_creation_and_tagging(tmp_path, age_h, tagged_h, goes, capsys):
    rc, fake = run(tmp_path, [image("4", tags=["pgdt-agent:e2-test"], age_h=age_h, tagged_h=tagged_h)], containers={})
    assert rc == 0 and bool(fake.verb("image", "rm")) is goes


def test_a_time_docker_gives_that_cannot_be_read_counts_as_new():
    assert dh.seconds("0001-01-01T00:00:00Z") is None and dh.seconds("") is None and dh.seconds("yesterday") is None
    assert dh.seconds("2027-01-15T08:00:00+09:00") == dh.seconds("2027-01-14T23:00:00Z") == calendar.timegm((2027, 1, 14, 23, 0, 0))
    unknown = image("4", tags=["pgdt-agent:e2-test"]) | {"Created": "", "Metadata": {}}
    assert dh.decide([unknown], set(), set(), set(), NOW)[0][0] == "keep"


def test_volumes_containers_and_the_system_prune_are_never_named_but_by_the_reports_reads(tmp_path, account, capsys):
    _, fake = run(tmp_path, the_store(), environ=account)
    assert not {w for call in fake.calls for w in call} & {"volumes", "--volumes", "system"}
    assert not [c for c in fake.calls if c[0] in ("system", "container", "rm", "stop") and c[:2] != ["container", "inspect"]]
    assert [c for c in fake.calls if "volume" in c] == [["volume", "ls", "--quiet", "--filter", "dangling=true"]]
    assert not [c for c in fake.calls if c[:2] == ["image", "rm"] and ({"-f", "--force"} & set(c))]
    assert not [c for c in fake.calls if c[:2] == ["image", "prune"] and ({"-a", "--all"} & set(c))]
    assert "volume" in dh.NEVER
    for refused in (["volume", "prune", "--force"], ["system", "prune", "--volumes"], ["volume", "rm", VOL_A], ["volume", "rm", "--force", VOL_A],
                    ["volume", "rm", "pgdt_warehouse_data"], ["volume", "create", VOL_A], ["system", "df"], ["container", "prune", "volume"]):
        with pytest.raises(dh.HygieneError, match="names a volume"):
            dh.Docker("docker", run=fake)._run(refused)


# ---- the report of dangling anonymous volumes (report-only: a person deletes)

VOL_A, VOL_B, VOL_C, VOL_D = ("a" * 64, "b" * 64, "c" * 64, "d" * 64)


def volume(name, age_h=48, in_use=False, mountpoint=""):
    return {"Name": name, "CreatedAt": stamp(NOW - age_h * 3600).replace(".123456789", ""), "Labels": None, "Driver": "local",
            "Mountpoint": str(mountpoint), "InUse": in_use}


def the_volumes(tmp_path):
    """One volume of each rule. Two are listed: the anonymous, dangling ones older than 24 h a throwaway left behind."""
    data = tmp_path / "volumes" / VOL_A / "_data"
    (data / "base").mkdir(parents=True)
    (data / "base" / "1").write_bytes(b"x" * 1500)
    return [
        volume(VOL_A, age_h=48, mountpoint=data),                       # anonymous, dangling, two days old, its folder readable: listed with its size
        volume(VOL_B, age_h=30, mountpoint=tmp_path / "gone"),          # anonymous, dangling, 30 h old, its folder unreadable: listed, size unknown
        volume(VOL_C, age_h=3),                                         # inside the grace period: not listed
        volume(VOL_D, age_h=900, in_use=True),                          # a container is on it: not dangling, not listed
        volume("pgdt_warehouse_data", age_h=900),                        # a named volume no container is on now (between restores): never listed
        volume("e" * 63, age_h=900),                                    # not Docker's 64-hex name: not listed
    ]


def test_the_report_lists_only_dangling_64_hex_volumes_older_than_24_h_and_fails_the_unit(tmp_path, capsys):
    fake = FakeDocker([], {}, volumes=the_volumes(tmp_path))
    rc = dh.run(dh.Docker("docker", run=fake, environ={}), {}, tmp_path, NOW, False, dh.ROOT)
    out = capsys.readouterr().out
    listed = [ln for ln in out.splitlines() if ln.startswith("[docker-hygiene] stale volume ")]
    assert rc == 1, out
    assert [ln.split()[3] for ln in listed] == [VOL_A, VOL_B]
    assert listed[0].endswith(": 0.00 GB") and listed[1].endswith(": size unknown")
    assert "volumes: 2 dangling anonymous volumes older than 24 h, 0.00 GB (1 of unknown size); none removed" in out
    assert "pgdt_warehouse_data" not in out and VOL_C not in out and VOL_D not in out


def test_the_report_filter():
    vols = [volume(VOL_A, age_h=25), volume(VOL_B, age_h=23), volume("pgdt_warehouse_data", age_h=900), volume(VOL_C) | {"CreatedAt": ""},
            volume(VOL_D.upper(), age_h=900)]
    assert [v["Name"] for v in dh.stale_volumes(vols, NOW)] == [VOL_A]            # an unreadable time counts as new; a named volume never shows


def test_no_stale_volume_is_one_line_and_no_failure(tmp_path, capsys):
    fake = FakeDocker([], {}, volumes=[volume(VOL_C, age_h=3), volume("pgdt_warehouse_data", age_h=900)])
    assert dh.run(dh.Docker("docker", run=fake, environ={}), {}, tmp_path, NOW, False, dh.ROOT) == 0
    assert "volumes: no dangling anonymous volume older than 24 h" in capsys.readouterr().out


def test_a_volume_size_is_the_bytes_of_its_folder_or_unknown(tmp_path):
    (tmp_path / "d" / "e").mkdir(parents=True)
    (tmp_path / "d" / "f").write_bytes(b"x" * 10)
    (tmp_path / "d" / "e" / "g").write_bytes(b"x" * 5)
    assert dh.folder_bytes(tmp_path / "d") == 15
    assert dh.folder_bytes(tmp_path / "missing") is None and dh.folder_bytes("") is None


@pytest.mark.parametrize("dry_run", [False, True])
def test_no_run_removes_or_prunes_a_volume(tmp_path, dry_run, capsys):
    fake = FakeDocker([], {}, volumes=the_volumes(tmp_path))
    dh.run(dh.Docker("docker", run=fake, environ={}), {}, tmp_path, NOW, dry_run, dh.ROOT)
    assert [c[:2] for c in fake.calls if "volume" in c] == [["volume", "ls"], ["volume", "inspect"]]
    assert not [c for c in fake.calls if {"rm", "prune"} & set(c) and ("volume" in c or "system" in c)]


def test_the_module_has_no_volume_removal_in_its_code():
    """Read from the code: every literal argument list that begins `volume` is a read of VOLUME_READS, and no `prune` follows `volume` or `system`."""
    tree = ast.parse((ROOT / "orchestration" / "docker_hygiene" / "prune.py").read_text(encoding="utf-8"))
    seqs = [[e.value if isinstance(e, ast.Constant) else None for e in n.elts] for n in ast.walk(tree) if isinstance(n, (ast.List, ast.Tuple))]
    volume_calls = [s[:2] for s in seqs if s[:1] == ["volume"] and s != list(dh.NEVER)]
    assert volume_calls and all(tuple(c) in dh.VOLUME_READS for c in volume_calls), volume_calls
    assert not [s for s in seqs if s[:2] in (["volume", "rm"], ["volume", "prune"], ["system", "prune"])]
    assert "remove_volume" not in vars(dh.Docker) and not hasattr(dh, "decide_volumes")


# ---- failing closed


def test_records_that_cannot_be_read_keep_every_named_image_and_fail_the_unit(tmp_path, capsys):
    bad = tmp_path / "records"
    bad.mkdir()
    (bad / f"{SHA}.json").write_text("{not json", encoding="utf-8")
    rc, fake = run(tmp_path, the_store(), environ={dh.RECORDS_ENV: str(bad)})
    out = capsys.readouterr().out
    assert rc == 1 and not fake.verb("image", "rm")
    assert "the image records of PGDT_IMAGE_RECORDS cannot be read" in out and "no named image is removed this run" in out
    assert "keep pgdt-agent:e2-test 2.00 GB: the keep list is incomplete" in out
    assert fake.verb("image", "prune") and fake.verb("buildx", "prune")              # the dangling images and the build cache name no image anyone keeps


def test_a_configuration_file_that_is_gone_keeps_every_named_image(tmp_path, capsys):
    rc, fake = run(tmp_path, the_store(), root=tmp_path)
    out = capsys.readouterr().out
    assert rc == 1 and not fake.verb("image", "rm") and "docker-compose.yml cannot be read" in out


def test_without_a_records_folder_the_account_keeps_no_records_and_says_so(tmp_path, capsys):
    rc, fake = run(tmp_path, the_store())
    out = capsys.readouterr().out
    assert rc == 0 and "PGDT_IMAGE_RECORDS is unset: this account keeps no image records" in out
    assert ["image", "rm", "pgdt-api:" + SHA] in fake.verb("image", "rm")               # with no record and no deploy log, nothing keeps it


def test_a_removal_docker_refuses_is_logged_and_fails_the_unit_while_the_rest_runs(tmp_path, account, capsys):
    rc, fake = run(tmp_path, the_store(), environ=account, fail_rm={"pgdt-agent:e2-test"})
    out = capsys.readouterr().out
    assert rc == 1 and "error: docker image rm pgdt-agent:e2-test failed (exit 1)" in out
    assert len(fake.verb("image", "rm")) == 2 and fake.verb("buildx", "prune")


# ---- the keep list's sources, held equal to their owners


def test_the_configuration_keeps_the_runner_images_tags_the_development_databases_image_and_the_pinned_digests():
    refs, digests = dh.config_keep()
    sys.path.insert(0, str(ROOT / "db"))
    sys.path.insert(0, str(ROOT))
    import dev_database
    assert {f"{dh.scaler.IMAGE}:latest", f"{dh.scaler.IMAGE}:prev", dev_database.IMAGE} <= refs
    assert KEYCLOAK in digests
    devcontainer = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    assert {d for d in dh.DIGEST.findall(devcontainer)} <= digests                   # the runner image's base images
    assert not [r for r in refs if "$" in r or "@" in r]


def test_the_configuration_files_are_every_compose_file_and_dockerfile_git_tracks():
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    named = {p for p in tracked if "/archive/" not in p and not p.endswith((".dockerignore", ".md", ".py", ".sh"))
             and (pathlib.PurePosixPath(p).name.lower().startswith("dockerfile") or p.endswith("Dockerfile")
                  or ("compose" in pathlib.PurePosixPath(p).name and p.endswith((".yml", ".yaml"))))}
    assert named | {"conf/deploy/host_tasks.yaml", "db/base_images.json"} == set(dh.CONFIG_FILES)


def test_the_deploy_logs_are_staging_deploys_own():
    sd = importlib.util.spec_from_file_location("pgdt_staging_deploy", ROOT / "conf" / "deploy" / "staging_deploy.py")
    staging = importlib.util.module_from_spec(sd)
    sd.loader.exec_module(staging)
    owned = {tuple(pathlib.PurePosixPath(p.stage_dir.removeprefix("~/")).parts) + (staging.DEPLOY_LOG,) for p in staging.PROFILES.values()}
    assert owned == set(dh.DEPLOY_LOGS)


def test_the_records_setting_and_the_grace_filter_are_their_owners():
    sd = importlib.util.spec_from_file_location("pgdt_image_digests", ROOT / "conf" / "deploy" / "image_digests.py")
    digests_mod = importlib.util.module_from_spec(sd)
    sd.loader.exec_module(digests_mod)
    assert dh.RECORDS_ENV == digests_mod.ENV_NAME
    assert dh.GRACE_FILTER == f"until={dh.GRACE_S // 3600}h"


# ---- the module as the host runs it


@pytest.mark.parametrize("rel", ["orchestration/docker_hygiene/prune.py", "orchestration/docker_hygiene/__main__.py", "orchestration/docker_hygiene/__init__.py"])
def test_it_parses_as_the_hosts_python_3_10(rel):
    """No new entry point either: the no-new-entry-point hook of .pre-commit-config.yaml reads these files."""
    ast.parse((ROOT / rel).read_text(encoding="utf-8"), rel, feature_version=(3, 10))


def test_it_imports_only_the_standard_library():
    tree = ast.parse((ROOT / "orchestration" / "docker_hygiene" / "prune.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}, mods


def test_main_reads_the_flags_and_runs_one_pass(tmp_path, capsys):
    fake = FakeDocker([image("4", tags=["pgdt-agent:e2-test"])])
    rc = dh.main(["--docker", "/home/u/bin/docker", "--dry-run"], environ={}, run_fn=fake, clock=lambda: NOW, home=tmp_path)
    assert rc == 0 and not fake.verb("image", "rm") and "dry run: grace 24 h, build cache cap 20gb" in capsys.readouterr().out
