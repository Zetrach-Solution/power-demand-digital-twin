"""The concern registry's rules (`concerns` in docs/architecture/model.yaml; #876, candidate 1: they replaced contract C44 and its checker).

Each concern with `check: auto` and no `checked_by` names in `enforced_by` the rules that hold it: hooks of .pre-commit-config.yaml named
`concern-<id>` (pygrep for a program or a text, `fail` for a file name) and ruff banned imports (`TID251:<module>`, pyproject.toml). A
second mechanism planted in a temporary repository must fail its hook, run by pre-commit itself; a file of the canonical mechanism or of
the allow-list must pass. Each hook's `exclude` list is a fixed part and then the concern's canonical and allow entries, so the registry
and the hooks cannot drift apart. The tracked tree passes every concern hook. The ratchet C44 held stays here: against each concern's
first committed version (read with git), a new canonical or allow entry names a decision record in docs/decisions/ or the entry it
`extends`, a new `second` entry fails, a registered concern stays, and an allow entry that no longer carries the signature fails. No
database.
"""
import os
import pathlib
import re
import subprocess
import sys
import tomllib
import warnings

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
    alts = _alternatives(h["exclude"]) if "exclude" in h else []    # no exclude: the hook reads every file it matches
    for alt in alts:
        if alt in FIXED or any(re.fullmatch(alt, p) for p in entries):
            continue
        # A committed entry of this concern that left the registry with its file: the line is stale. It warns, as a stale line does in
        # test_precommit_hooks (#962), because agents cannot edit .pre-commit-config.yaml and the Lead prunes it. Any other alternative fails,
        # a new one and the line of a file still in the tree included.
        gone = [p for _, reg in history(ROOT) for p in _entries((reg or {}).get(cid) or {})
                if re.fullmatch(alt, p) and not (ROOT / p).exists()]
        assert gone, f"{hid}: exclude {alt} is no canonical or allow entry of {cid}"
        warnings.warn(f"{hid}: exclude {alt} names {gone[0]}, a former entry of {cid} that is gone: the Lead prunes the line", stacklevel=1)
    for p in entries:
        probe = p + "probe.py" if p.endswith("/") else p
        if re.search(h["files"], probe):
            assert "exclude" in h and re.search(h["exclude"], probe), f"{hid}: {p} is an entry of {cid} and the hook reads it"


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
        ("dt/publish/archive/old_page.html", "<script>new maplibregl.Map({});</script>\n", False),
    ],
    "concern-map-front-end-files": [
        ("tools/vendor/maplibre-gl.css", "x\n", True),
        ("tools/leaflet.min.js", "x\n", True),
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


# ---------------------------------------------------------------- the ratchet: the registry only grows by a record
# What C44's checker held and the hooks cannot: each concern is judged against its first committed version (the oldest commit of
# model.yaml that holds it, read with git). An entry of `canonical` or `allow` that version did not hold names the decision record that
# admits it (`decision: "NNNN"`, a file in docs/decisions/) or the entry of that version it is part of (`extends`); a new entry with
# `second` fails, and so does a known second mechanism listed without `second` and with no decision. One `second` entry is not new: a file
# that version named under `elsewhere` (outside the tree) that has since come in. A registered concern is never removed. Every
# `decision` names a record, and an allow entry of an auto concern still carries its signature (the list only shrinks).
MODEL_REL = "docs/architecture/model.yaml"
DECISIONS = {p.name[:4] for p in (ROOT / "docs" / "decisions").glob("[0-9][0-9][0-9][0-9]-*.md")}


def _section(model_text):
    """The `concerns` mapping of a model.yaml text, or None. Only that section is parsed, so an old version's other sections never matter."""
    m = re.search(r"^concerns:[ \t]*$", model_text, re.M)
    if not m:
        return None
    rest = model_text[m.start():].split("\n")
    end = next((i for i, ln in enumerate(rest[1:], 1) if ln and not ln[0].isspace() and not ln.startswith("#")), len(rest))
    got = yaml.safe_load("\n".join(rest[:end]))
    return (got or {}).get("concerns") if isinstance(got, dict) else None


def _git(root, *args, stdin=None):
    got = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True, env=_env(pathlib.Path(root)), timeout=120)
    assert got.returncode == 0, f"git {args[0]} failed, and a ratchet that cannot read its first version must not pass: {got.stderr[:300]!r}"
    return got.stdout


def history(root):
    """[(commit, concerns)], oldest first: the registry as each commit that changed model.yaml left it."""
    shas = _git(root, "log", "--reverse", "--format=%H", "--", MODEL_REL).decode().split()
    if not shas:
        return []
    out, i, past = _git(root, "cat-file", "--batch", stdin="".join(f"{s}:{MODEL_REL}\n" for s in shas).encode()), 0, []
    for sha in shas:
        nl = out.index(b"\n", i)
        head = out[i:nl].decode("utf-8", "replace").split()
        i = nl + 1
        if len(head) < 3:                                   # "<name> missing": a commit that deleted the file
            continue
        size = int(head[2])
        reg = _section(out[i:i + size].decode("utf-8", "replace"))
        i += size + 1
        if reg:
            past.append((sha, reg))
    return past


def _items(concern, field):
    return [{"path": e} if isinstance(e, str) else dict(e or {}) for e in (concern.get(field) or [])]


def _named(name, text):
    """True when `text` names the file `name` as a whole word (a longer name that ends in it does not count)."""
    return re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", text) is not None


def ratchet(registry, past, decisions):
    """[finding] for `registry` against the first committed version of each concern in `past`, and its decisions against `decisions`."""
    bad = []
    for cid, c in registry.items():
        for e in _items(c or {}, "canonical") + _items(c or {}, "allow"):
            if "decision" in e and str(e["decision"]) not in decisions:
                bad.append(f"{cid}: {e.get('path')}: decision {e['decision']} is not a record in docs/decisions/")
    first = {}
    for sha, reg in past:
        for cid, c in reg.items():
            first.setdefault(cid, (sha, c or {}))
    for cid in sorted(set(first) - set(registry)):
        bad.append(f"{cid}: registered in commit {first[cid][0][:12]} and removed since; a registered concern stays")
    for cid, c in registry.items():
        if cid not in first:
            continue
        sha, base = first[cid]
        base_entries = {e["path"]: e for e in _items(base, "canonical") + _items(base, "allow") if e.get("path")}
        base_elsewhere = " ".join(str(e.get("where") or "") for e in _items(base, "elsewhere"))
        for e in _items(c or {}, "canonical") + _items(c or {}, "allow"):
            p = e.get("path")
            if not p:
                continue
            old = base_entries.get(p)
            admitted = str(e.get("decision", "")) in decisions or (old is None and e.get("extends") in base_entries)
            if old is None and "second" in e and _named(pathlib.PurePosixPath(p).name, base_elsewhere):
                continue
            if old is None and "second" in e:
                bad.append(f"{cid}: {p} is a new second mechanism (not in the registry of {sha[:12]}); extend the canonical one instead")
            elif old is None and not admitted:
                bad.append(f"{cid}: {p} is new since the registry of {sha[:12]}: it names the decision record that admits it "
                           f"(decision: \"NNNN\") or the entry it is part of (extends)")
            elif old is not None and "second" in old and "second" not in e and not admitted:
                bad.append(f"{cid}: {p} was a known second mechanism in {sha[:12]} and is now listed as allowed with no decision record")
    return bad


def _carries(concern, path, text):
    """True when the file at `path` with `text` carries a signature of an auto concern: one of its hooks with the exclude list left out
    reads it and matches (pygrep line by line, as pre-commit does; `fail` by the path), or it imports a module the concern bans."""
    for r in concern.get("enforced_by") or []:
        if r.startswith("TID251:"):
            if re.search(rf"^\s*(?:import|from)\s+{re.escape(r.split(':', 1)[1])}\b", text, re.M):
                return True
            continue
        h = HOOKS[r]
        if not re.search(h["files"], path):
            continue
        if h["language"] == "fail" or any(re.search(h["entry"], ln) for ln in text.splitlines()):
            return True
    return False


def test_the_real_registry_holds_to_its_first_versions_and_its_decision_records():
    past = history(ROOT)
    assert past, f"git shows no committed version of {MODEL_REL}"
    assert ratchet(CONCERNS, past, DECISIONS) == []


@pytest.mark.parametrize("cid", sorted(SCANNED))
def test_each_allow_entry_still_carries_its_concerns_signature(cid):
    for e in _items(SCANNED[cid], "allow"):
        p = e["path"]
        if p.endswith("/"):
            continue
        text = (ROOT / p).read_text(encoding="utf-8", errors="replace")
        assert _carries(SCANNED[cid], p, text), f"{cid}: {p} is on the allow-list but no longer carries the signature: delete its entry"


# The ratchet's planted faults: (what, the registry now, its first version, the words a finding must hold, or None for no finding)
_BASE = {"backups": {"canonical": ["db/backup.py"], "allow": [{"path": "db/copy.sh", "why": "w"}]}}


def _grown(**extra):
    reg = yaml.safe_load(yaml.safe_dump(_BASE))
    reg["backups"]["allow"].append({"path": "ops/nightly.ps1", "why": "w", **extra})
    return reg


def _with(reg, **changes):
    reg = yaml.safe_load(yaml.safe_dump(reg))
    reg["backups"].update(changes)
    return reg


RATCHET = [
    ("the first version itself passes", _BASE, _BASE, None),
    ("a new second mechanism fails", _grown(second="untracked"), _BASE, "ops/nightly.ps1 is a new second mechanism"),
    ("a new entry with no record fails", _grown(), _BASE, "names the decision record that admits it"),
    ("a decision that is no record fails", _grown(decision="0999"), _BASE, "decision 0999 is not a record"),
    ("a new entry with a record passes", _grown(decision="0001"), _BASE, None),
    ("a split of an entry passes", _with(_BASE, canonical=["db/backup.py", {"path": "db/common.py", "extends": "db/backup.py"}]), _BASE, None),
    ("an extends of no entry fails", _with(_BASE, canonical=["db/backup.py", {"path": "db/common.py", "extends": "db/other.py"}]), _BASE,
     "db/common.py is new"),
    ("a file named elsewhere may come in as second", _grown(second="untracked"),
     _with(_BASE, elsewhere=[{"where": "the host's wrapper guard/nightly.ps1", "why": "w", "second": "untracked"}]), None),
    ("a longer name elsewhere does not count", _grown(second="untracked"),
     _with(_BASE, elsewhere=[{"where": "the host's wrapper my_nightly.ps1", "why": "w", "second": "untracked"}]), "new second mechanism"),
    ("a known second mechanism relabelled as allowed fails", _BASE,
     _with(_BASE, allow=[{"path": "db/copy.sh", "why": "w", "second": "untracked"}]), "was a known second mechanism"),
    ("a removed concern fails", {"other": {"canonical": ["x.py"]}}, _BASE, "backups: registered in commit"),
]


@pytest.mark.parametrize("now, first, want", [c[1:] for c in RATCHET], ids=[c[0] for c in RATCHET])
def test_the_ratchet_catches_each_planted_fault(now, first, want):
    got = ratchet(now, [("a" * 40, first)], {"0001"})
    assert (got == []) if want is None else any(want in g for g in got), got


def test_the_ratchet_reads_the_first_committed_version_with_git(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs" / "architecture").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(repo))
    model = repo / MODEL_REL
    model.write_text("views: {}\n" + yaml.safe_dump({"concerns": _BASE}), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "the registry")
    model.write_text(yaml.safe_dump({"concerns": _grown(second="untracked")}) + "views: {}\n", encoding="utf-8")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-am", "a later change")
    past = history(repo)
    assert len(past) == 2 and past[0][1] == _BASE
    assert any("is a new second mechanism" in g for g in ratchet(_section(model.read_text(encoding="utf-8")), past, set()))


@pytest.mark.parametrize("path, text, carries", [
    ("db/copy.sh", "docker exec x pg_dump -d y > z\n", True),
    ("db/copy.sh", "echo retired\n", False),
    ("ops/mail.py", "import smtplib\n", True),
])
def test_an_allow_entry_is_judged_by_its_concerns_rules(path, text, carries):
    concern = SCANNED["alerting"] if path.endswith(".py") else SCANNED["backups"]
    assert _carries(concern, path, text) is carries
