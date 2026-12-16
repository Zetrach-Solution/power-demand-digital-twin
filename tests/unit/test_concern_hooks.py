"""The concern registry's rules (`concerns` in docs/architecture/model.yaml; #876, candidate 1: they replaced contract C44 and its checker).

Each concern with `check: auto` and no `checked_by` names in `enforced_by` the rules that hold it: hooks of .pre-commit-config.yaml named
`concern-<id>` (pygrep for a program or a text, `fail` for a file name) and ruff banned imports (`TID251:<module>`, pyproject.toml). A
second mechanism planted in a temporary repository must fail its hook, run by pre-commit itself; a file of the canonical mechanism or of
the allow-list must pass. Each hook's `exclude` list is a fixed part and then the concern's canonical and allow entries, so the registry
and the hooks cannot drift apart. The tracked tree passes every concern hook. No database.
"""
import os
import pathlib
import re
import subprocess
import sys
import tomllib

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".pre-commit-config.yaml"
HOOKS = {h["id"]: h for r in yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["repos"] for h in r["hooks"]}
CONCERNS = yaml.safe_load((ROOT / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))["concerns"]
SCANNED = {cid: c for cid, c in CONCERNS.items() if c.get("check") == "auto" and not c.get("checked_by")}
LINT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
BANNED = LINT.get("flake8-tidy-imports", {}).get("banned-api", {})
# The fixed part of every concern hook's exclude list: tests plant mechanisms, archives and changelogs record them, and the configuration
# spells the patterns. Then history: a comment of an applied migration, whose checksum forbids rewording it.
FIXED = {"tests/", "(.*/)?archive/", "docs/changelog", r"\.pre-commit-config\.yaml$", r"db/migrate_022_drop_staging_leftovers\.sql$"}


def _hook_ids(concern):
    return [r for r in concern.get("enforced_by") or [] if not r.startswith("TID251:")]


def _entries(concern):
    return [e if isinstance(e, str) else e["path"] for field in ("canonical", "allow") for e in concern.get(field) or []]


def _alternatives(exclude):
    """The alternatives of an exclude list written as `(?x)^(` one per line `)`."""
    body = exclude.strip()
    assert body.startswith("(?x)^(") and body.endswith(")"), f"an exclude list is written one alternative per line: {exclude!r}"
    return [line.strip().rstrip("|") for line in body[len("(?x)^("):-1].splitlines() if line.strip()]


def _hook(hid):
    assert hid in HOOKS, f"{hid} is named by a concern's enforced_by and is not a hook of .pre-commit-config.yaml"
    return HOOKS[hid]


CONCERN_HOOKS = sorted(h for c in SCANNED.values() for h in _hook_ids(c))


# ---------------------------------------------------------------- the registry and the rules agree
def test_every_scanned_concern_names_its_rules_and_every_concern_hook_belongs_to_one():
    assert len(SCANNED) >= 7, sorted(SCANNED)
    for cid, c in CONCERNS.items():
        rules = c.get("enforced_by") or []
        assert bool(rules) == (cid in SCANNED), f"{cid}: enforced_by is for an auto concern with no checked_by, and such a concern needs it"
        for r in rules:
            if r.startswith("TID251:"):
                assert "TID251" in LINT["select"] and r.split(":", 1)[1] in BANNED, f"{cid}: {r} is not a banned import of pyproject.toml"
            else:
                assert r.startswith(f"concern-{cid.replace('_', '-')}"), f"{cid}: hook {r} is not named after the concern"
                _hook(r)
    assert sorted(h for h in HOOKS if h.startswith("concern-")) == CONCERN_HOOKS


@pytest.mark.parametrize("hid", CONCERN_HOOKS)
def test_each_concern_hook_runs_in_every_stage_and_excludes_exactly_its_concerns_entries(hid):
    """No `stages`: every stage, the gate's manual one included. After the fixed part, each alternative of `exclude` is an entry of the
    concern; and each entry the hook's `files` would read is excluded."""
    h = _hook(hid)
    assert h["language"] in ("pygrep", "fail") and "stages" not in h and "always_run" not in h and "pass_filenames" not in h, h
    cid = next(cid for cid, c in SCANNED.items() if hid in _hook_ids(c))
    entries = _entries(SCANNED[cid])
    alts = _alternatives(h["exclude"])
    for alt in alts:
        assert alt in FIXED or any(re.fullmatch(alt, p) for p in entries), f"{hid}: exclude {alt} is no canonical or allow entry of {cid}"
    for p in entries:
        probe = p + "probe.py" if p.endswith("/") else p
        if re.search(h["files"], probe):
            assert re.search(h["exclude"], probe), f"{hid}: {p} is an entry of {cid} and the hook reads it"


# ---------------------------------------------------------------- the planted faults, run by pre-commit
PY_ARGV = 'import subprocess\nsubprocess.run(["docker", "exec", "db", "pg_dump", "-Fc"])\n'
URL_FILE = 'p = state / "secrets" / f"healthchecks_{name}.url"\n'
# hook -> [(path, text, whether the hook fails on it)]
CASES = {
    "concern-backups": [
        ("tools/copy.py", PY_ARGV, True),
        ("tools/copy.sh", "docker exec db pg_restore -d x /tmp/a\n", True),
        ("ops/dump.ps1", "$a = @('exec', 'db', 'pg_dump', '-d', 'x')\n", True),
        ("ops/bin.py", 'BIN = "/usr/lib/postgresql/16/bin/pg_dumpall"\n', True),
        ("ci/step.yml", "      - run: pg_dump -Fc -d x > a.dump\n", True),
        ("tools/message.py", 'raise SystemExit("pg_restore failed: " + err)\n', False),
        ("tools/case.sh", "    pg_dump|pg_dumpall) ;;\n", False),
        ("db/archive_warehouse.py", PY_ARGV, False),
        ("db/dev_database_init/restore.sh", "pg_restore -d x /tmp/a\n", False),
        ("db/rehearsal/lib.sh", "docker exec x pg_dump -d y > z\n", False),
        ("tests/unit/test_plant.py", PY_ARGV, False),
        ("docs/backup.md", "Run pg_dump -Fc.\n", False),
    ],
    "concern-scheduling": [
        ("ops/task.ps1", "Register-ScheduledTask -TaskName 'X' -Action $a -Trigger $t\n", True),
        ("ops/task.cmd", "schtasks /create /tn X /tr y /sc daily\n", True),
        ("ops/trigger.py", 'STEP = f"New-ScheduledTaskTrigger -Daily -At {at}"\n', True),
        ("ops/unit.conf", "[Timer]\nOnCalendar=daily\n", True),
        ("ops/read.ps1", "Get-ScheduledTask -TaskName 'X'\n", False),
        ("governance/host_tasks.py", 'STEP = "Register-ScheduledTask -TaskName X"\n', False),
        ("conf/deploy/systemd/common/pgdt-x.conf", "OnCalendar=daily\n", False),
    ],
    "concern-scheduling-files": [
        ("ops/pgdt-nightly.timer", "[Timer]\n", True),
        ("conf/deploy/systemd/common/pgdt-nightly.timer", "[Timer]\n", False),
    ],
    "concern-alerting": [
        ("ops/slack.py", 'URL = "https://hooks.slack.com/services/x"\n', True),
        ("ops/url.py", URL_FILE, True),
        ("ops/mail.ps1", "Send-MailMessage -To a -Subject b\n", True),
        ("ops/teams.yml", "url: https://x.webhook.office.com/a\n", True),
        ("ops/tf.py", 'CHECKS_FILE = ROOT / "infra" / "terraform" / "healthchecks" / "main.tf"\n', False),
        ("orchestration/liveness_ping.py", URL_FILE, False),
    ],
    "concern-stack-definitions": [
        ("infra/compose.extra.yaml", "services: {}\n", True),
        ("infra/docker-compose.override.yml", "services: {}\n", True),
        ("docker-compose.yml", "services: {}\n", False),
        ("conf/lake/compose.yaml", "services: {}\n", False),
        ("docs/compose.md", "services\n", False),
    ],
    "concern-python-envs": [
        ("tools/requirements-dev.txt", "x==1\n", True),
        ("tools/uv.lock", "version = 1\n", True),
        ("tools/poetry.lock", "x\n", True),
        ("requirements_lock.txt", "x==1\n", False),
        ("dbt/uv.lock", "version = 1\n", False),
        ("web/package-lock.json", "{}\n", False),
    ],
    "concern-decision-records": [
        ("ops/adr/0001-use-x.md", "# x\n", True),
        ("docs/decisions/0999-a-record.md", "# x\n", False),
        ("docs/decisions/README.md", "# x\n", False),
    ],
    "concern-map-front-end": [
        ("tools/page.py", 'PAGE = "<script>const m = new maplibregl.Map({container: 1});</script>"\n', True),
        ("tools/page.html", "<script>var m = L.map('map');</script>\n", True),
        ("tools/deck.js", "const d = new deck.DeckGL({layers: []});\n", True),
        ("tools/pool.py", "out = pool.map(f, xs)\n", False),
        ("web/src/MapView.tsx", "const m = new maplibregl.Map({container: el});\n", False),
        ("dt/publish/grid_platform.template.html", "<script>new maplibregl.Map({});</script>\n", False),
    ],
    "concern-map-front-end-files": [
        ("tools/vendor/maplibre-gl.css", "x\n", True),
        ("tools/leaflet.min.js", "x\n", True),
        ("output/vendor/maplibre-gl.js", "x\n", False),
        ("docs/slides/deck.js", "x\n", False),
    ],
}


def _env(tmp):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PRE_COMMIT"))}
    return {**env, "PRE_COMMIT_HOME": str(tmp / "pre-commit-home")}


def _pre_commit(cwd, config, *args):
    return subprocess.run([sys.executable, "-m", "pre_commit", "run", "--config", str(config), *args], cwd=cwd, env=_env(config.parent),
                          capture_output=True, text=True, encoding="utf-8", timeout=300)


def _config(tmp, hids):
    path = tmp / "concern-hooks.yaml"
    path.write_text(yaml.safe_dump({"repos": [{"repo": "local", "hooks": [_hook(h) for h in hids]}]}, sort_keys=False), encoding="utf-8")
    return path


def test_every_concern_hook_has_planted_faults_that_fail_and_files_that_pass():
    assert sorted(CASES) == CONCERN_HOOKS
    for hid, cases in CASES.items():
        assert any(bad for *_, bad in cases) and any(not bad for *_, bad in cases), hid


@pytest.mark.parametrize("hid", sorted(CASES))
def test_the_hook_fails_each_planted_second_mechanism_and_passes_the_canonical_files(tmp_path, hid):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, env=_env(tmp_path))
    for rel, text, _ in CASES[hid]:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    got = _pre_commit(repo, _config(tmp_path, [hid]), hid, "--files", *(rel for rel, *_ in CASES[hid]))
    out = got.stdout + got.stderr
    assert got.returncode in (0, 1), out
    lines = out.splitlines()
    for rel, _, bad in CASES[hid]:
        flagged = any(ln.strip() == rel or ln.startswith(rel + ":") for ln in lines)
        assert flagged == bad, (hid, rel, "should fail" if bad else "should pass", out)
    assert (got.returncode == 1) == any(bad for *_, bad in CASES[hid]), out


@pytest.mark.parametrize("source, bad", [("import smtplib\n", True), ("from smtplib import SMTP\n", True), ("import json\n", False)])
def test_a_banned_import_of_a_concern_fails_ruff(tmp_path, source, bad):
    banned = sorted(r.split(":", 1)[1] for c in SCANNED.values() for r in c.get("enforced_by") or [] if r.startswith("TID251:"))
    assert banned == ["smtplib"], banned
    (tmp_path / "mail.py").write_text(source, encoding="utf-8")
    got = subprocess.run([sys.executable, "-m", "ruff", "check", "--no-cache", "--config", str(ROOT / "pyproject.toml"), "--select", "TID251",
                          str(tmp_path / "mail.py")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert (got.returncode, "smtplib" in got.stdout) == ((1, True) if bad else (0, False)), got.stdout + got.stderr


def test_the_tracked_tree_passes_every_concern_hook(tmp_path):
    got = _pre_commit(ROOT, _config(tmp_path, CONCERN_HOOKS), "--all-files")
    assert got.returncode == 0, got.stdout + got.stderr
