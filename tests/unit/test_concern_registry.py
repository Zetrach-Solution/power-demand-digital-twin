"""Contract C44, the concern registry's fitness function (governance/concern_registry.py; the registry is `concerns` in docs/architecture/model.yaml).

A planted second mechanism must fail, in a scratch repository with history and in the real one's rules; the real repository must be clean.
Each kind of signature is proved on what it must find and on what it must leave alone (a docstring, a comment, a message, a test).
No database; git only in a temporary repository and for the real repository's own history.
"""
import pathlib
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import concern_registry as cr  # noqa: E402
import contract_scope as cs  # noqa: E402

SIG = cr.SIGNATURES


# ---------------------------------------------------------------- the real repository
def test_the_real_repository_is_clean_and_every_kind_of_check_is_in_use():
    bad, summary = cr.scan(REPO)
    assert bad == [], bad
    assert summary["concerns"] >= 14 and summary["scanned"] >= 6 and summary["delegated"] >= 1 and summary["manual"] >= 5, summary
    assert summary["second_in_tree"] >= 1 and summary["files"] > 500, summary


def test_every_signature_belongs_to_a_scanned_concern_and_every_delegated_concern_names_a_contract():
    reg = cr.load(REPO)
    contracts = cr.runner_contracts(REPO)
    for cid in SIG:
        assert reg[cid]["check"] == "auto" and "checked_by" not in reg[cid], cid
    for cid, c in reg.items():
        if c.get("checked_by"):
            assert c["checked_by"] in contracts and cid not in SIG, cid
        if c["check"] == "manual":
            assert cid not in SIG, cid
    assert {"C16b", "C43", "C44"} <= contracts


def test_the_telemetry_concerns_canonical_list_grew_by_its_decision_record():
    """E28 slice 1 (#482): conf/observability/ is a canonical entry of the concern telemetry, admitted by decision 0058, whose record exists."""
    entry = next(e for e in cr.load(REPO)["telemetry"]["canonical"] if isinstance(e, dict) and e["path"] == "conf/observability/")
    assert entry["decision"] == "0058" and (REPO / "conf" / "observability").is_dir()
    assert list((REPO / "docs" / "decisions").glob("0058-*.md"))


def test_the_runner_runs_it_as_c44_before_c27_and_it_reads_no_database():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    sec = src[src.index("# C44 "):src.index("# C27 ")]
    assert "import concern_registry as _crg" in sec and "_crg.scan(" in sec and "self_test(" not in sec
    assert src.index("# C43 ") < src.index("# C44 ") < src.index("# C27 ")
    assert "C44" in cs.no_db_ids(src) and "C44" not in cs.DB_CONTRACTS


# ---------------------------------------------------------------- the planted faults, in a scratch tree
# Each kind of signature is planted beside a clean tree and must be found; a clean tree must give nothing. A check that cannot see a
# planted mechanism would let every real one through.
_SIGS = {"backups": SIG["backups"], "alerting": SIG["alerting"], "stack_definitions": SIG["stack_definitions"]}
_REG = {"backups": {"description": "d", "owns": "o", "check": "auto", "canonical": ["db/backup.py"], "allow": []},
        "alerting": {"description": "d", "owns": "o", "check": "auto", "canonical": ["ops/ping.py"], "allow": []},
        "stack_definitions": {"description": "d", "owns": "o", "check": "auto", "canonical": ["docker-compose.yml"], "allow": []}}
_BASE = {"db/backup.py": '"""Takes the pg_' + 'dump."""\nARGV = ["pg_' + 'dump", "-Fc"]\n', "ops/ping.py": "import smtp" + "lib\n",
         "docker-compose.yml": "services: {}\n", "tools/clean.py": '"""Mentions pg_' + 'dump in a docstring only."""\n# pg_' + 'dump -Fc in a comment\n'}
_PLANTS = {
    "a program in a Python argv": ("tools/copy.py", 'import subprocess\nsubprocess.run(["docker", "exec", "db", "pg_' + 'dump", "-Fc"])\n'),
    "a program on a shell line": ("tools/copy.sh", "docker exec db pg_" + "restore -d x /tmp/a\n"),
    "a text signature in PowerShell": ("ops/notify.ps1", "Invoke-RestMethod -Uri $u  # to hooks.slack.com\n$u = 'https://hooks.sl" + "ack.com/x'\n"),
    "a module import": ("ops/mail.py", "import smtp" + "lib\n"),
    "a filename": ("infra/compose.extra.yaml", "services: {}\n"),
}


_GROWN = yaml.safe_load(yaml.safe_dump(_REG))
_GROWN["backups"]["allow"] = [{"path": "tools/copy.py", "why": "a second route for the sake of the planted fault", "second": "untracked"}]
_KNOWN = yaml.safe_load(yaml.safe_dump(_REG))
_KNOWN["backups"]["elsewhere"] = [{"where": "a dump script in another folder, my_copy.py", "why": "w", "second": "untracked"}]
# (id, the planted file or None, registry, past, the words a finding must hold, or None where the scan must find nothing)
PLANTED = ([("a clean tree gives nothing", None, _REG, [], None)]
           + [(f"{what} is found", (rel, body), _REG, [], rel) for what, (rel, body) in _PLANTS.items()]
           + [("a second mechanism added to the allow-list is found", _PLANTS["a program in a Python argv"], _GROWN, [("0" * 40, _REG)],
               "new second mechanism"),
              ("a file `elsewhere` does not name is still a new second mechanism", _PLANTS["a program in a Python argv"], _GROWN,
               [("0" * 40, _KNOWN)], "new second mechanism")])


@pytest.mark.parametrize("plant, reg, past, want", [c[1:] for c in PLANTED], ids=[c[0] for c in PLANTED])
def test_the_scan_catches_each_planted_fault(tmp_path, plant, reg, past, want):
    for rel, body in _BASE.items():
        _write(tmp_path, rel, body)
    files = list(_BASE)
    if plant:
        _write(tmp_path, *plant)
        files.append(plant[0])
    got, _ = cr.scan(tmp_path, files=files, registry=reg, past=past, signatures=_SIGS)
    assert (got == []) if want is None else any(want in g for g in got), got


# ---------------------------------------------------------------- what each signature finds, and what it leaves alone
PY_ARGV = 'import subprocess\nsubprocess.run(["docker", "exec", "db", "pg_dump", "-Fc"])\n'


@pytest.mark.parametrize("concern, path, source, found", [
    ("backups", "tools/a.py", PY_ARGV, True),
    ("backups", "tools/a.py", 'CMD = "pg_restore -d lab /tmp/x"\n', True),
    ("backups", "tools/a.py", 'BIN = "/usr/lib/postgresql/16/bin/pg_dumpall"\n', True),
    ("backups", "tools/a.py", '"""Runs pg_dump -Fc for the night."""\n# pg_dump -Fc in a comment\nX = 1\n', False),
    ("backups", "tools/a.py", 'raise SystemExit("pg_restore failed: " + err)\n', False),
    ("backups", "tools/a.sh", 'reh_from_live pg_dump -d lab_database -s | reh_psql x\n', True),
    ("backups", "tools/a.sh", '    pg_dump|pg_dumpall) ;;\n# pg_dump -Fc in a comment\n', False),
    ("backups", "tools/a.ps1", "$a = @('exec', 'db', 'pg_dump', '-U', 'postgres')\n", True),
    ("backups", "tools/a.yml", "      - run: pg_dump -Fc -d x > a.dump\n", True),
    ("scheduling", "ops/a.ps1", "Register-ScheduledTask -TaskName 'X' -Action $a -Trigger $t\n", True),
    ("scheduling", "ops/a.ps1", "# Register-ScheduledTask -TaskName 'X'\nGet-ScheduledTask -TaskName 'X'\n", False),
    ("scheduling", "ops/a.cmd", "schtasks /create /tn X /tr y /sc daily\n", True),
    ("scheduling", "ops/a.py", 'STEP = f"New-ScheduledTaskTrigger -Daily -At {at}"\n', True),
    ("scheduling", "ops/pgdt-nightly.timer", "[Timer]\n", True),
    ("alerting", "ops/a.py", 'URL = "https://hooks.slack.com/services/x"\n', True),
    ("alerting", "ops/a.py", 'p = state / "secrets" / f"healthchecks_{name}.url"\n', True),
    ("alerting", "ops/a.py", 'CHECKS_FILE = ROOT / "infra" / "terraform" / "healthchecks" / "main.tf"\n', False),
    ("alerting", "ops/a.py", "import smtplib\n", True),
    ("alerting", "ops/a.py", "from smtplib import SMTP\n", True),
    ("alerting", "conf/a.template", "DT_WATCHDOG_DIR=     # the folder of slack_webhook.url\n", False),
    ("alerting", "ops/a.ps1", "Send-MailMessage -To a -Subject b\n", True),
    ("stack_definitions", "infra/compose.yaml", "services: {}\n", True),
    ("stack_definitions", "infra/docker-compose.override.yml", "services: {}\n", True),
    ("stack_definitions", "docs/compose.md", "services\n", False),
    ("python_envs", "tools/requirements-dev.txt", "x==1\n", True),
    ("python_envs", "tools/uv.lock", "version = 1\n", True),
    ("python_envs", "web/package-lock.json", "{}\n", False),
    ("decision_records", "ops/adr/0001-use-x.md", "# x\n", True),
    ("decision_records", "docs/decisions/README.md", "# x\n", False),
    ("map_front_end", "tools/page.py", 'PAGE = "<script>const m = new maplibregl.Map({container: 1});</script>"\n', True),
    ("map_front_end", "tools/page.html", "<script>var m = L.map('map');</script>\n", True),
    ("map_front_end", "tools/page.py", 'PAGE = "<script>new deck.DeckGL({layers: []})</script>"\n', True),
    ("map_front_end", "tools/vendor/maplibre-gl.css", "x\n", True),
    ("map_front_end", "tools/page.py", '"""Draws its map with new maplibregl.Map(...)."""\nX = 1\n', False),
    ("map_front_end", "tools/pool.py", "out = pool.map(f, xs)\n", False),
    ("map_front_end", "docs/slides/deck.js", "x\n", False),
])
def test_each_signature_finds_what_it_must_and_leaves_the_rest(concern, path, source, found):
    assert cr.implements(path, source, SIG[concern]) is found


def test_a_python_file_that_does_not_parse_is_read_as_lines_not_skipped():
    assert cr.implements("tools/old.py", 'print "x"\nos.system("pg_dump -Fc db > a")\n', SIG["backups"])


@pytest.mark.parametrize("path", ["tests/unit/test_x.py", "dt/archive/old.py", "docs/changelog/2026.md", "docs/architecture/model.yaml",
                                  "governance/concern_registry.py"])
def test_tests_history_the_registry_and_the_checker_are_out_of_scope(path):
    assert cr.out_of_scope(path)


# ---------------------------------------------------------------- the judge, with no git
REG = {"backups": {"description": "d", "owns": "o", "check": "auto", "canonical": ["db/backup.py"],
                   "allow": [{"path": "db/copy.sh", "why": "a rehearsal copy into a throwaway, not a backup"}]}}
FILES = {"db/backup.py": PY_ARGV, "db/copy.sh": "docker exec x pg_dump -d y > z\n", "dt/clean.py": "X = 1\n"}


def _judge(reg, files=FILES, past=(), decisions=()):
    return cr.judge(reg, list(files), dict(files), list(past), {"backups": SIG["backups"]}, set(decisions), set())


def _copy(reg):
    return yaml.safe_load(yaml.safe_dump(reg))


def test_a_clean_tree_gives_nothing_and_a_planted_second_mechanism_fails():
    assert _judge(REG) == []
    bad = _judge(REG, {**FILES, "ops/nightly.ps1": "& docker exec db pg_dump -Fc -d lab > x.dump\n"})
    assert len(bad) == 1 and "ops/nightly.ps1 implements this concern outside its canonical mechanism (db/backup.py)" in bad[0]


def test_an_allow_entry_that_no_longer_implements_the_concern_fails():
    bad = _judge(REG, {**FILES, "db/copy.sh": "echo retired\n"})
    assert bad == ["backups: db/copy.sh is on the allow-list but no longer implements this concern: delete its entry (the list only shrinks)"]


def test_the_ratchet_refuses_growth_with_no_record_and_admits_a_decision_or_a_split():
    base = [("a" * 40, _copy(REG))]
    files = {**FILES, "ops/nightly.ps1": "& docker exec db pg_dump -Fc -d lab > x.dump\n"}
    grown = _copy(REG)
    grown["backups"]["allow"].append({"path": "ops/nightly.ps1", "why": "a second nightly dump for the sake of the test", "second": "untracked"})
    assert any("is a new second mechanism" in b for b in _judge(grown, files, base))
    grown["backups"]["allow"][-1] = {"path": "ops/nightly.ps1", "why": "a nightly dump the test admits without a record"}
    assert any("names the decision record that admits it" in b for b in _judge(grown, files, base))
    grown["backups"]["allow"][-1]["decision"] = "0099"
    assert any("0099 is not a record" in b for b in _judge(grown, files, base))
    assert _judge(grown, files, base, decisions={"0099"}) == []
    split = _copy(REG)
    split["backups"]["canonical"].append({"path": "db/backup_common.py", "extends": "db/backup.py"})
    assert _judge(split, {**FILES, "db/backup_common.py": PY_ARGV}, base) == []


def test_a_second_mechanism_the_first_version_named_elsewhere_may_come_into_the_tree_still_as_second():
    """The guardrails wrapper pw_seal_backups.ps1 was registered under `elsewhere` (outside the tree) before its copy came into the tree:
    it is a known second mechanism, listed with `second`, not a new one. A file `elsewhere` does not name, or names only as part of a
    longer name, is still new, and a known one listed without `second` still needs a record."""
    first = _copy(REG)
    first["backups"]["elsewhere"] = [{"where": "the host's wrapper guard/nightly.ps1, which dumps by itself", "why": "w", "second": "untracked"}]
    base = [("c" * 40, first)]
    files = {**FILES, "ops/nightly.ps1": "& docker exec db pg_dump -Fc -d lab > x.dump\n"}
    grown = _copy(REG)
    grown["backups"]["allow"].append({"path": "ops/nightly.ps1", "why": "the host's wrapper, kept as installed", "second": "untracked"})
    assert _judge(grown, files, base) == []
    grown["backups"]["allow"][-1].pop("second")
    assert any("names the decision record that admits it" in b for b in _judge(grown, files, base))
    for other in ("my_nightly.ps1", "nightly.ps1.bak"):
        renamed = _copy(first)
        renamed["backups"]["elsewhere"][0]["where"] = f"the host's wrapper {other}"
        grown["backups"]["allow"][-1]["second"] = "untracked"
        assert any("is a new second mechanism" in b for b in _judge(grown, files, [("c" * 40, renamed)])), other


def test_a_known_second_mechanism_cannot_be_relabelled_and_a_concern_cannot_be_removed():
    first = _copy(REG)
    first["backups"]["allow"][0]["second"] = "untracked"
    base = [("b" * 40, first)]
    assert _judge(_copy(first), past=base) == []
    assert any("was a known second mechanism" in b for b in _judge(REG, past=base))
    assert any("registered in commit bbbbbbbbbbbb and removed since" in b
               for b in cr.judge({"other": {"description": "d", "owns": "o", "check": "manual", "canonical": ["dt/clean.py"]}},
                                 list(FILES), dict(FILES), base, {}, set(), set()))


def test_the_fields_are_checked():
    reg = {"x": {"description": "d", "owns": "o", "check": "auto", "checked_by": "C99", "canonical": ["dt/gone.py"],
                 "allow": [{"path": "dt/clean.py", "why": "short", "second": "soon"}],
                 "elsewhere": [{"where": "another repository"}]}}
    bad = cr.judge(reg, list(FILES), dict(FILES), [], {}, set(), {"C20"})
    text = " | ".join(bad)
    for want in ("checked_by C99", "dt/gone.py is not tracked", "gives no reason", "not an issue (#NNNN) or untracked", "an elsewhere entry needs"):
        assert want in text, (want, bad)


# ---------------------------------------------------------------- a scratch repository with history
def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _write(repo, rel, text):
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


MODEL_HEAD = "# a model\nviews:\n  v: {version: \"1\"}\n\n"


def _model(reg):
    return MODEL_HEAD + yaml.safe_dump({"concerns": reg}, sort_keys=False)


def test_in_a_repository_with_history_a_planted_mechanism_and_a_grown_list_fail(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")
    _write(repo, "README.md", "a repository with history\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "start")
    _write(repo, "governance/check_contracts.py", "# C1 a contract\ncheck('C1 x', True)\n")
    _write(repo, "db/backup.py", PY_ARGV)
    _write(repo, "docs/decisions/0001-one-backup-route.md", "# 0001. One backup route\n")
    reg = {"backups": {"description": "d", "owns": "o", "check": "auto", "canonical": ["db/backup.py"], "allow": []}}
    _write(repo, cr.MODEL_REL, _model(reg))
    sigs = {"backups": SIG["backups"]}
    _git(repo, "add", ".")
    bad, summary = cr.scan(repo, signatures=sigs)
    assert bad == [] and summary["first"] is None                       # the registry is not committed yet: the working copy is the first version
    _git(repo, "commit", "-q", "-m", "the registry")
    bad, summary = cr.scan(repo, signatures=sigs)
    assert bad == [] and summary["first"] and len(cr.history(repo)) == 1
    _write(repo, "ops/nightly_dump.ps1", "& docker exec db pg_dump -Fc -d lab > x.dump\n")
    _git(repo, "add", ".")
    bad, _ = cr.scan(repo, signatures=sigs)
    assert len(bad) == 1 and "ops/nightly_dump.ps1 implements this concern outside its canonical mechanism" in bad[0]
    reg["backups"]["allow"] = [{"path": "ops/nightly_dump.ps1", "why": "listed after the first version, as a second", "second": "untracked"}]
    _write(repo, cr.MODEL_REL, _model(reg))
    _git(repo, "commit", "-q", "-am", "a later change lists a second mechanism")
    bad, _ = cr.scan(repo, signatures=sigs)
    assert any("ops/nightly_dump.ps1 is a new second mechanism" in b for b in bad), bad
    reg["backups"]["allow"] = [{"path": "ops/nightly_dump.ps1", "why": "a second route that a decision record admits", "decision": "0001"}]
    _write(repo, cr.MODEL_REL, _model(reg))
    assert cr.scan(repo, signatures=sigs)[0] == []
    _write(repo, cr.MODEL_REL, _model({"other": {"description": "d", "owns": "o", "check": "manual", "canonical": ["db/backup.py"]}}))
    bad, _ = cr.scan(repo, signatures={})
    assert any("backups: registered in commit" in b and "removed since" in b for b in bad), bad
