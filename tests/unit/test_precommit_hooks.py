"""The pattern hooks of .pre-commit-config.yaml: the database layer's (#869; they replaced contract C20 and governance/db_layer.py), the
language, naming and entry-point rules (#878; they replaced governance/lint_ratchet.py and its baseline), the host path rule (#880; it
replaced contract C16a and governance/host_paths.py), and the migration linters (#814; Squawk and a pygrep line replaced db/migration_txn.py and, #1709,
migration_engine_reads.refusals).

Each hook is judged the way pre-commit runs it: `files` and `exclude` searched in the repository-relative path, `types: [python]` as the .py
suffix, a `fail` hook failing every file its filters let through, and a pygrep entry compiled as bytes and searched in each line of the file's
bytes (in the whole file, with re.MULTILINE | re.DOTALL, under --multiline). Planted lines; the subprocesses are ruff, for S608, git,
for the base the lists may only shrink against, and squawk where it is on PATH.
"""
import fnmatch
import pathlib
import re
import shutil
import subprocess
import tomllib
import warnings

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOOKS = {h["id"]: h for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"] for h in r["hooks"]}
DOCKER, SUPERUSER = HOOKS["db-layer-docker"], HOOKS["no-superuser-literal"]


def pattern(hook, entry=None):
    flags = re.MULTILINE | re.DOTALL if "--multiline" in hook.get("args", []) else 0
    return re.compile((hook["entry"] if entry is None else entry).encode(), flags)


def reads(hook, path):
    if "python" in hook.get("types", []) and not path.endswith(".py"):
        return False
    return bool(re.search(hook.get("files", ""), path)) and not re.search(hook.get("exclude", "^$"), path)


def hits(hook, data, entry=None):
    rx = pattern(hook, entry)
    if "--multiline" in hook.get("args", []):
        return rx.search(data) is not None
    return any(rx.search(line) for line in data.splitlines(keepends=True))


def flags(hook, path, text, entry=None):
    return reads(hook, path) and hits(hook, text.encode(), entry)


def test_both_hooks_are_pygrep_on_files_in_every_stage():
    """No `stages`: every stage, the gate's manual one included. No always_run and no pass_filenames: on a pull request the gate's
    --from-ref/--to-ref hands them the changed files only (pre-commit's standard behaviour), and --all-files every file."""
    for h in (DOCKER, SUPERUSER):
        assert h["language"] == "pygrep" and "stages" not in h and "always_run" not in h and "pass_filenames" not in h, h["id"]


# ---- the docker rule: in dt/ and pipelines/, only dt/db builds a docker command line ------------------------------------------------

RAW = 'import subprocess\nsubprocess.run(["docker", "exec", "-i", "pgdt-db", "psql", "-c", "SELECT 1"])\n'
VIA_DT_DB = 'from dt import db as _db\n_db.psql(["-c", "SELECT 1"])\n'


@pytest.mark.parametrize("path", ["dt/ingest/x.py", "pipelines/new_job.py", "pipelines/db/y.py", "dt/validate/coverage_reconcile.py"])
def test_a_docker_command_line_in_dt_or_pipelines_is_flagged(path):
    assert flags(DOCKER, path, RAW), path                       # pipelines/db is not the layer: only dt/db is exempt


@pytest.mark.parametrize("path", ["dt/db/client.py", "dt/db/psql.py", "governance/x.py", "tests/unit/t.py", "dt/ingest/run.sh"])
def test_the_layer_and_files_outside_the_rule_are_not_read(path):
    assert not reads(DOCKER, path), path


def test_a_dt_db_call_is_clean_and_a_comment_is_read_too():
    assert not flags(DOCKER, "dt/ingest/x.py", VIA_DT_DB)
    assert flags(DOCKER, "dt/ingest/x.py", VIA_DT_DB + "# moved off docker exec\n")     # pygrep reads prose: reword it, never the pattern
    assert flags(DOCKER, "dt/ingest/x.py", 'BIN = shutil.which("docker_cli")\n')            # a substring, as the syntax-tree rule read it


# ---- the superuser rule: nobody spells the postgres superuser as the connecting user (decision 0023) --------------------------------

ALTERNATIVES = [a.strip() for a in SUPERUSER["entry"].removeprefix("(?x)").split(" | ")]
SHORT, LONG, PGUSER, URI, KEY, ENVIRON = range(6)
# One planted spelling per form: each is flagged, and each goes unseen when its own alternative is taken away (the test depends on the pattern).
SPELLINGS = {
    "short flag spaced":    ("governance/p.py", 'CMD = "docker exec -i c psql -U postgres -d x"\n', SHORT),
    "short flag glued":     ("governance/p.py", 'CMD = "docker exec c psql -Upostgres -d x"\n', SHORT),
    "short flag as list":   ("dt/ingest/p.py", 'subprocess.run(["docker", "exec", "-i", c, "psql", "-U", "postgres", "-d", "x"])\n', SHORT),
    "list over lines":      ("pipelines/p.py", 'subprocess.run([\n    "psql",\n    "-U",\n    "postgres",\n])\n', SHORT),
    "short flag in shell":  ("db/run.ps1", "docker exec -i c psql -U postgres -d x\n", SHORT),
    "short flag in a job":  (".github/workflows/w.yml", "run: docker exec c psql -U postgres -c 'select 1'\n", SHORT),
    "long flag":            ("governance/p.py", 'CMD = "docker exec c psql --username postgres -d x"\n', LONG),
    "long flag as list":    ("governance/p.py", 'subprocess.run(["psql", "--username", "postgres"])\n', LONG),
    "environment string":   ("governance/p.py", 'CMD = "PGUSER=postgres psql -d x"\n', PGUSER),
    "environment shell":    ("db/p.sh", "export PGUSER=postgres\npsql -d x\n", PGUSER),
    "environment yaml":     ("orchestration/p.yml", "env:\n  PGUSER: postgres\n", PGUSER),
    "environment dict":     ("governance/p.py", 'subprocess.run(["psql"], env={"PGUSER": "postgres"})\n', PGUSER),
    "uri":                  ("governance/p.py", 'DSN = "postgresql://postgres@localhost:5432/warehouse"\n', URI),
    "uri with password":    ("governance/p.py", 'DSN = "postgres://postgres:secret@h/db"\n', URI),
    "conninfo string":      ("governance/p.py", 'DSN = "host=h port=5432 user=postgres dbname=x"\n', KEY),
    "keyword argument":     ("governance/p.py", 'c = psycopg.connect(host="h", user="postgres")\n', KEY),
    "username keyword":     ("governance/p.py", 'c = x.connect(username="postgres")\n', KEY),
    "dict entry":           ("governance/p.py", 'CFG = {"user": "postgres", "host": "h"}\n', KEY),
    "environ assignment":   ("governance/p.py", 'os.environ["PGUSER"] = "postgres"\n', ENVIRON),
}
NOT_THE_SUPERUSER = [
    "psql -U pgdt_platform -d x", "psql -U postgres_ro", "PGUSER=pgdt_platform", "POSTGRES_USER: postgres",
    "postgresql://pgdt_platform@h/db", "user=pgdt_platform", "the postgres user is not named here",
    'x.connect(user="pgdt_platform", password="postgres")', 'db_user = "postgres"', 'psql -U "$(client_user)" -d x',
]


def test_the_entry_has_one_alternative_per_form():
    assert len(ALTERNATIVES) == 6 and all(ALTERNATIVES), ALTERNATIVES


@pytest.mark.parametrize("name", sorted(SPELLINGS))
def test_each_spelling_of_the_superuser_is_flagged_and_needs_its_own_alternative(name):
    path, text, own = SPELLINGS[name]
    assert flags(SUPERUSER, path, text), name
    rest = "(?x)" + " | ".join(a for i, a in enumerate(ALTERNATIVES) if i != own)
    assert not flags(SUPERUSER, path, text, entry=rest), f"{name} was still seen without its own alternative"


@pytest.mark.parametrize("text", NOT_THE_SUPERUSER)
def test_names_that_are_not_the_superuser_are_not_flagged(text):
    assert not flags(SUPERUSER, "db/n.sh", text + "\n") and not flags(SUPERUSER, "governance/n.py", f"X = {text!r}\n"), text


@pytest.mark.parametrize("directory", ["dt", "pipelines", "governance", "db", "orchestration", ".github"])
@pytest.mark.parametrize("name", ["scratch.py", "scratch.sh", "scratch.yml", "scratch.ps1", "scratch.json"])
def test_every_scanned_directory_is_read_nested_too(directory, name):
    assert reads(SUPERUSER, f"{directory}/{name}") and reads(SUPERUSER, f"{directory}/deep/er/{name}"), (directory, name)


@pytest.mark.parametrize("path", ["dt/db/client.py", "tests/unit/t.py", "docs/x.md", "governance/notes.md", "web/src/a.ts"])
def test_the_layer_tests_docs_and_other_types_are_not_read(path):
    assert not reads(SUPERUSER, path), path


SUPERUSER_BY_NATURE = {"db/tuning.py", "docker-compose.yml", "governance/safe_start_docker.ps1", "db/rehearsal/lib.sh",
                       "db/rehearsal/restore_rehearsal.sh"}


def test_the_exclude_list_holds_only_the_files_that_are_superuser_by_nature():
    """The exclude list only shrinks: a file may leave it, never join it (an added path would let code through unread). A listed file that
    is gone warns instead of failing, as in test_each_listed_file_exists_and_still_breaks_the_rule (#962): the Lead prunes the line."""
    listed = {a.removesuffix("$").replace("\\.", ".") for a in SUPERUSER["exclude"].removeprefix("^(").removesuffix(")").split("|")}
    assert listed - {"dt/db/"} <= SUPERUSER_BY_NATURE, listed
    for path in listed - {"dt/db/"}:
        if not (ROOT / path).exists():
            warnings.warn(f"no-superuser-literal: {path} is gone: its exclude line is stale, the Lead prunes the line", stacklevel=1)
            continue
        assert (ROOT / path).is_file() and not reads(SUPERUSER, path), path
    assert reads(SUPERUSER, "db/rehearsal/new.sh") and reads(SUPERUSER, "db/tuning_extra.py")                # each entry is one file


@pytest.mark.parametrize("path", ["dt/validate/coverage_reconcile.py", ".github/workflows/gates.yml", "governance/check_contracts.py",
                                  "governance/verify.py", "governance/check_role_grants.py"])
def test_files_that_left_the_old_ledgers_are_read(path):
    assert (ROOT / path).is_file() and reads(SUPERUSER, path), path


def test_the_hooks_read_files_that_exist_in_every_scanned_directory():
    """The net is not empty: every directory the superuser hook claims contributes a tracked-looking file, as does dt/ for the docker hook."""
    for directory in ("dt", "pipelines", "governance", "db", "orchestration", ".github"):
        here = [p for p in (ROOT / directory).rglob("*") if p.is_file() and reads(SUPERUSER, p.relative_to(ROOT).as_posix())]
        assert here, f"{directory}/ gives the superuser hook no file"
    assert any(reads(DOCKER, p.relative_to(ROOT).as_posix()) for p in (ROOT / "pipelines").rglob("*.py"))


# ---- the host path rule (#880; it replaced contract C16a and governance/host_paths.py) ----------------------------------------------------
#
# No path of one host and no name of the old pipeline in code or configuration. Every planted literal is assembled from two pieces, because
# the hook reads this file too.

HOST = HOOKS["no-host-path"]
D = "D" + ":"                       # the D drive
PROFILE = "C" + ":/Users/someone"    # a user profile
WSL_C = "/mnt/" + "c"                # the C drive as WSL mounts it
OLD_PIPELINE = "202606_" + "TEPCO_LT"


def test_the_host_path_hook_is_pygrep_on_files_in_every_stage():
    assert HOST["language"] == "pygrep" and "stages" not in HOST and "always_run" not in HOST and "pass_filenames" not in HOST
    assert "args" not in HOST                                                     # line by line: no literal spans two lines


@pytest.mark.parametrize("literal", [D + "\\backup\\x", D + "/pgdt_release", PROFILE + "/Workspace", PROFILE.replace("/", "\\") + "\\x",
                                     WSL_C + "/Users/someone", "/mnt/" + "d", "d" + ":/data", "C" + ":\\\\Users", "C" + ":/Users",
                                     OLD_PIPELINE])
@pytest.mark.parametrize("path, line", [("conf/x.yaml", "folder: {}\n"), ("dt/y.py", 'X = r"{}"\n'), ("z.sh", "cd '{}'\n"),
                                        ("Dockerfile.web", "COPY {} /srv\n"), ("governance/p.py", "# a comment that names {}\n"),
                                        ("conf/deploy/host.env.template", "DT_X=   # e.g. {}\n"), ("web/src/a.TS", "const p = '{}'\n")])
def test_each_form_of_a_host_path_is_flagged_in_code_and_configuration(literal, path, line):
    assert flags(HOST, path, line.format(literal)), (path, literal)


@pytest.mark.parametrize("text", ['re.compile(r"\\d:\\d")', '-v "$PWD:/repo:ro"', 'if p.startswith("/mnt/"):', "id:/x", "https://example.org/a",
                                  "C" + ":/Program Files/Git/bin/bash.exe", "/mnt/data/x", "${HOME}/pgdt", "%USERPROFILE%\\x", "202606_TEPCO"])
def test_what_is_not_a_host_path_is_not_flagged(text):
    assert not flags(HOST, "dt/a.py", text + "\n") and not flags(HOST, "conf/a.yaml", text + "\n"), text


@pytest.mark.parametrize("path", ["RUNBOOK.md", "data/x.csv", "dt/archive/old.py", "archive/x.yaml", "docs/changelog/2026.md",
                                  "docs/architecture/view.svg", "pipelines/archive/a.sql", "web/public/x.png", ".dockerignore", "conf/x.example"])
def test_documents_data_and_history_are_not_read_for_host_paths(path):
    assert not reads(HOST, path), path


@pytest.mark.parametrize("path", ["Makefile", "conf/gateway/Caddyfile", ".gitignore", "web/.gitattributes", ".env.example", "Dockerfile",
                                  "conf/Dockerfile.api", "orchestration/x.PS1", "conf/x.conf", "web/.prettierrc.json", ".pre-commit-config.yaml",
                                  "dt/archived.py", "docs/x.yaml"])
def test_code_and_configuration_by_suffix_or_name_are_read_for_host_paths(path):
    assert reads(HOST, path), path


def test_a_planted_literal_in_an_excluded_file_is_not_flagged_and_its_sibling_is():
    line = f"-- moved from {D}/backup\n"
    assert not flags(HOST, "db/migrate_022_drop_staging_leftovers.sql", line)          # an applied migration: a record of what ran
    assert flags(HOST, "db/migrate_999_new.sql", line)


# ---- the rules of governance/lint_ratchet.py (#878): language, file names, retired names, psql shell-outs, entry points -------------------
#
# Each `exclude` list holds a fixed part (where the rule does not apply by rule) and the files that broke the rule on the day the hook replaced
# the old per-file counts. Those files leave the list as they are cleaned and none joins it: a listed file must exist and still break the rule,
# so a cleaned file fails here until its line is deleted. A planted text names no retired name, psql call or CJK character itself: each is
# built from parts or code points, because the hooks read this file too.

ENGLISH, VERSION, RETIRED, RETIRED_PATH, PSQL, ENTRY = (HOOKS[h] for h in ("english-only", "no-version-in-file-name", "retired-names",
                                                                         "retired-names-in-paths", "psql-shell-out", "no-new-entry-point"))
RETIRED_WORD = "la" + "b"
PSQL_NAME = "ps" + "ql"


def listed(hook, fixed):
    """The files of a hook's exclude list after its fixed part, as paths."""
    alts = [a.strip().removesuffix("|") for a in hook["exclude"].strip().removeprefix("(?x)^(").removesuffix(")").splitlines() if a.strip()]
    assert len(alts) > fixed and all(alts), hook["id"]
    return [re.sub(r"\\(.)", r"\1", a.removesuffix("$")) for a in alts[fixed:]]


def test_the_moved_rules_are_pygrep_or_fail_hooks_on_files_in_every_stage():
    for h in (ENGLISH, VERSION, RETIRED, RETIRED_PATH, PSQL, ENTRY):
        assert h["language"] in ("pygrep", "fail") and "stages" not in h and "always_run" not in h and "pass_filenames" not in h, h["id"]
    assert VERSION["language"] == RETIRED_PATH["language"] == "fail"


@pytest.mark.parametrize("hook, fixed", [(ENGLISH, 5), (VERSION, 0), (RETIRED, 14), (RETIRED_PATH, 14), (PSQL, 1), (ENTRY, 1), (HOST, 2)])
def test_each_listed_file_exists_and_still_breaks_the_rule(hook, fixed):
    """A listed file is one file, not a folder, that the hook would read. A line for a file that is gone or clean now is stale: it warns, it
    does not fail. Claude Code refuses agents any edit to .pre-commit-config.yaml (a protected path), so a failure here stopped every agent
    pull request that deleted or cleaned a listed file (#962). Growth still fails, in the base comparison below; the Lead prunes stale lines."""
    for path in listed(hook, fixed):
        if not (ROOT / path).is_file():
            warnings.warn(f"{hook['id']}: {path} is gone: its exclude line is stale", stacklevel=1)
            continue
        assert reads({**hook, "exclude": "^$"}, path), f"{hook['id']}: {path} is not a file the hook reads"
        if hook["language"] == "pygrep" and not hits(hook, (ROOT / path).read_bytes()):
            warnings.warn(f"{hook['id']}: {path} is clean now: its exclude line is stale", stacklevel=1)
        folder, suffix = (path.rsplit("/", 1)[0] + "/" if "/" in path else ""), pathlib.PurePosixPath(path).suffix
        sibling = folder + {"no-version-in-file-name": "added_v9", "retired-names-in-paths": "added-" + RETIRED_WORD}.get(hook["id"], "added_file") + suffix
        assert not reads(hook, path) and reads(hook, sibling), (hook["id"], path, sibling)


def test_pre_commit_s_own_meta_hook_fails_an_exclude_that_matches_no_file():
    """pre-commit's `check-useless-excludes` fails an exclude (a hook's or the top-level one) that matches no file. It judges a whole
    regex, so one stale line of a list that still matches other files stays the warning of the test above."""
    meta = [r for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"] if r["repo"] == "meta"]
    assert [h["id"] for r in meta for h in r["hooks"]] == ["check-useless-excludes"]


# The language rule: kana, CJK ideographs and halfwidth katakana, the code points operator/cjk_check.py named, as UTF-8 bytes.
CJK = re.compile("[" + "".join(chr(a) + "-" + chr(b) for a, b in ((0x3040, 0x30FF), (0x3400, 0x9FFF), (0xFF66, 0xFF9F))) + "]")


def test_the_byte_pattern_is_exactly_the_cjk_code_points():
    """Every code point of the Basic Multilingual Plane, and a sample above it: the byte pattern matches its UTF-8 iff the code point is CJK."""
    rx = pattern(ENGLISH)
    for cp in [*range(0x80, 0xD800), *range(0xE000, 0x10000), 0x1F600, 0x20000, 0x2A6DF, 0x10FFFF]:
        assert bool(rx.search(chr(cp).encode())) is bool(CJK.match(chr(cp))), hex(cp)


@pytest.mark.parametrize("path", ["dt/x.py", "docs/x.md", "web/src/x.ts", "web/src/x.tsx", "db/x.sql", "conf/x.yaml", "governance/x.ps1", "x.toml"])
@pytest.mark.parametrize("cps", [(0x65E5, 0x672C, 0x8A9E), (0x3072, 0x3089, 0x304C, 0x306A), (0x30AB, 0x30BF, 0x30AB, 0x30CA),
                                 (0xFF8A, 0xFF9D, 0xFF76, 0xFF78), (0x4E2D, 0x6587)])
def test_a_japanese_or_chinese_word_in_a_text_file_is_flagged(path, cps):
    word = "".join(chr(c) for c in cps)
    assert flags(ENGLISH, path, f"# a comment: {word}\n") and flags(ENGLISH, path, f"x = 1  # cjk-ok: ja-ui {word}\n")   # a marker exempts no new file


@pytest.mark.parametrize("text", ["ASCII only", "caf" + chr(0xE9) + " " + chr(0xFC), chr(0x3001) + chr(0x300C), chr(0xFF01) + chr(0xFF21), ""])
def test_latin_accents_and_cjk_punctuation_are_not_flagged(text):
    assert not flags(ENGLISH, "docs/x.md", text + "\n")


@pytest.mark.parametrize("path", ["docs/GLOSSARY.md", "dt/publish/map.template.html", "data/raw/x.csv.md",
                                  "web/src/data/strings.served.ts", "web/src/data/strings.buildtime.ts", "web/public/x.png", "docs/x.pdf"])
def test_the_places_japanese_is_allowed_and_other_types_are_not_read(path):
    assert not reads(ENGLISH, path), path


# File names: a version or a state word as a part of the file name (split on _ - .), never a folder (decision 0026).

@pytest.mark.parametrize("name, bad", [("build_v2.py", True), ("report-new.md", True), ("x.final.md", True), ("data_old.sql", True),
                                       ("m_bak.sh", True), ("tables_v5r.py", True), ("estimate-0.6.5.md", False), ("v65_note.md", True),
                                       ("review.py", False), ("convert.py", False), ("renew.py", False), ("Draft.MD", True), ("x.tmp", True),
                                       ("migrate_023_latest_ingestion_view.sql", True), ("newton.py", False), ("covenant.py", False),
                                       ("flow_2026-10-20.md", False), ("wip", True), (".backup", True), ("copy_of_x.py", True)])
def test_a_version_or_state_word_in_a_file_name_fails(name, bad):
    assert reads(VERSION, "some/dir/" + name) is bad and reads(VERSION, name) is bad, name


@pytest.mark.parametrize("path", ["docs/method_v65/summary.md", "old/x.py", "a_new/b.py", "tmp/new_dir/x.md"])
def test_only_the_file_name_is_read_not_the_folders(path):
    assert not reads(VERSION, path), path


# Retired names: the registry (`names` of docs/architecture/model.yaml) and the pattern are held to each other.

REGISTRY = yaml.safe_load((ROOT / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))["names"]


@pytest.mark.parametrize("src, want", [
    ("DT_DB_CONTAINER=pgdt-db python governance/verify.py", False), (f"docker exec pgdt-db {PSQL_NAME} -d {RETIRED_WORD}_database", True),
    (f"FROM {RETIRED_WORD}_data.substation_master", True), (f"the {RETIRED_WORD} database", True), (f"the Windows account {RETIRED_WORD}-db", True),
    (f"task PGDT_Start{RETIRED_WORD.title()}Stack", True), (f"the {RETIRED_WORD}_stack folder", True), (f"{RETIRED_WORD.title()} list", True),
    ("label, labels, collaboration, laboratory", False), ("pgdt-db, pgdt_db", False)])
def test_a_retired_name_is_flagged_and_the_kept_name_and_lookalikes_are_not(src, want):
    assert flags(RETIRED, "docs/x.md", src + "\n") is want and flags(RETIRED, "dt/x.py", f"X = {src!r}\n") is want


def test_the_registry_and_the_hook_agree():
    for e in REGISTRY["retired"]:
        assert {"name", "kind", "target", "stage"} <= set(e) and e["stage"] in (1, 2, 3), e
        assert e["target"] != "open" or e.get("decide"), f"{e['name']}: an open target names who decides"
        if e.get("ratchet", True):
            assert pattern(RETIRED).search(e["name"].encode()), f"{e['name']}: retired, but the hook's pattern does not see it"
            assert re.search(RETIRED["entry"], e["name"]) and RETIRED_PATH["files"] == RETIRED["entry"]
    for glob in REGISTRY["unchanged"]["paths"]:                                     # a record the registry keeps unchanged is not read
        sample = glob.replace("**", "x/y.md").replace("*", "x")
        assert not reads(RETIRED, sample) and not reads(RETIRED_PATH, sample.replace("y.md", f"{RETIRED_WORD}_data.md")), glob
    assert not reads(RETIRED, "dt/archive/x.py") and not reads(RETIRED, "archive/x.md") and reads(RETIRED, "dt/archived.py")


@pytest.mark.parametrize("path, bad", [(f"db/init/09_{RETIRED_WORD}_data_more.sql", True), (f"governance/start_{RETIRED_WORD}_stack_too.ps1", True),
                                       (f"web/{RETIRED_WORD}.png", True), ("dt/label.py", False), ("docs/collaboration.md", False)])
def test_a_retired_name_in_a_path_fails(path, bad):
    assert reads(RETIRED_PATH, path) is bad, path


def test_the_alias_map_is_the_registry_s_targets_and_nothing_else():
    import importlib.util
    spec = importlib.util.spec_from_file_location("retired_names", ROOT / "dt" / "db" / "retired_names.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    pairs = {**m.LIVE, **m.SETTINGS}
    targets = {e["name"]: e["target"] for e in REGISTRY["retired"]}
    for new, old in pairs.items():
        assert targets.get(old) == new, f"{old} -> {new}: the registry gives {targets.get(old)!r}"
        assert not re.search(RETIRED["entry"], new) and re.search(RETIRED["entry"], old)
    assert len(set(pairs.values())) == len(pairs)                                                 # one new name per retired one
    by_target = {e["target"]: e for e in REGISTRY["retired"] if e.get("host_setting")}
    for new, setting in m.HOST_NAMED.items():                                                       # a name a host gives is the registry's too
        e = by_target[new]                                  # a role-described name the hook cannot see, or a retired name the hook refuses
        assert e["host_setting"] == setting and (e.get("ratchet") is False) is not bool(re.search(RETIRED["entry"], e["name"])), new
    assert m.LIVE == {} and m.HOST_NAMED["pgdt_db"] == "PGDT_DB_NAME"                                  # the database is host-named (#1373)


# The alias map is on the retired-names hook's exclude list because pygrep cannot scope a file to a block; this holds it to the old ratchet's
# rule (governance/lint_ratchet.py's alias_block_line_numbers and check_alias_map, #878): only the lines from `# naming-aliases-begin` to the
# first `# naming-aliases-end` after it may carry a retired name, and there only inside the map's own double-quoted strings. A begin with no
# end exempts nothing.
ALIASES = "dt/db/retired_names.py"
ALIAS_BEGIN, ALIAS_END = "# naming-aliases-begin", "# naming-aliases-end"


def alias_findings(text):
    """([1-based lines outside the block with a retired name], [1-based lines in the block with one outside the map's strings])."""
    rx, lines = re.compile(RETIRED["entry"]), text.splitlines()
    stripped = [ln.strip() for ln in lines]
    start = next((i for i, ln in enumerate(stripped) if ln == ALIAS_BEGIN), None)
    end = None if start is None else next((i for i in range(start + 1, len(lines)) if stripped[i] == ALIAS_END), None)
    block = set() if end is None else set(range(start, end + 1))
    outside = [i + 1 for i, ln in enumerate(lines) if i not in block and rx.search(ln)]
    strays = [i + 1 for i in sorted(block) if rx.search(re.sub(r'"[^"]*"', "", lines[i]))]
    return outside, strays


def test_the_alias_map_carries_retired_names_only_in_its_block_s_strings():
    assert ALIASES in listed(RETIRED, 14), f"{ALIASES} left the retired-names exclude list: delete this test's rule with it"
    text = (ROOT / ALIASES).read_text(encoding="utf-8")
    assert re.search(RETIRED["entry"], text), f"{ALIASES} carries no retired name: delete its line from the exclude list"
    outside, strays = alias_findings(text)
    assert not outside, f"{ALIASES}: a retired name outside the {ALIAS_BEGIN!r} block on lines {outside}"
    assert not strays, f"{ALIASES}: a retired name in the block outside the map's own strings on lines {strays}"


MAP = f'# {ALIAS_BEGIN[2:]}\nLIVE = {{\n    "pgdt_db": "{RETIRED_WORD}_database",  # the warehouse database\n}}\n# {ALIAS_END[2:]}\n'


@pytest.mark.parametrize("text, want", [
    ('"""The map."""\n' + MAP + "x = live('pgdt_db')\n", ([], [])),
    (f'"""The {RETIRED_WORD} database\'s map."""\n' + MAP, ([1], [])),                                    # a retired name above the block
    (MAP + f"DEFAULT = '{RETIRED_WORD}_data'\n", ([6], [])),                                               # below it, even in a string
    (MAP.replace("# the warehouse database", f"# the {RETIRED_WORD}_data schema"), ([], [3])),             # a comment inside the block
    (MAP.replace(f'"{RETIRED_WORD}_database"', f"'{RETIRED_WORD}_database'"), ([], [3])),                 # only double-quoted strings
    (MAP.replace(f"# {ALIAS_END[2:]}\n", ""), ([3], [])),                                                  # a begin with no end exempts nothing
])
def test_the_alias_rule_finds_a_planted_retired_name(text, want):
    assert alias_findings(text) == want


def test_live_docker_targets_are_not_throwaway_names():
    """The separator rule: a live container or volume never matches the throwaway grammar, read from the two places that enforce it."""
    features = (ROOT / "dt" / "grid" / "features.py").read_text(encoding="utf-8")
    rehearsal = (ROOT / "db" / "rehearsal" / "lib.sh").read_text(encoding="utf-8")
    grammars = re.findall(r'THROWAWAY_NAME = re\.compile\(r"([^"]+)"\)', features) + re.findall(r'reh_name_ok\(\) \{\n.*?=~ \^?([^ $]+)\$? \]\]',
                                                                                                  rehearsal, re.S)
    assert len(grammars) == 2, "the throwaway grammar moved: read it again from dt/grid/features.py and db/rehearsal/lib.sh"
    live = [e["target"] for e in REGISTRY["retired"] if e["kind"] in ("container", "volume") and e["target"] != "open"]
    assert live == ["pgdt-db", "pgdt-db-data"]
    for g in grammars:
        assert re.fullmatch(g, "pgdt_db") and not any(re.fullmatch(g, t) for t in live), (g, live)


# psql shell-outs (#345): the program as a string, the program run with a flag, or a call of dt.db's escape hatch.

@pytest.mark.parametrize("path, src", [
    ("dt/x.py", f"run(['docker', 'exec', '-i', c, '{PSQL_NAME}', '-U', u])\n"),
    ("dt/x.py", f"exe = shutil.which('{PSQL_NAME}')\n"),
    ("dt/x.py", f"subprocess.run(['/usr/bin/{PSQL_NAME}', '-d', d])\n"),
    ("dt/x.py", f"os.system('{PSQL_NAME} -d x -c q')\n"),
    ("dt/x.py", f"os.system(f'docker exec {{c}} {PSQL_NAME} -U {{u}} -c q')\n"),
    ("dt/x.py", f"from dt import db\ndb.{PSQL_NAME}(['-tAc', q])\n"),
    ("dt/x.py", f"from dt.db import {PSQL_NAME} as run_it\nrows = {PSQL_NAME}(['-tAc', q])\n"),
    ("dt/x.py", f"# a comment that runs {PSQL_NAME} -U x reads as one too: reword it\n"),
    ("db/run.sh", f"{PSQL_NAME} -U x -c 'select 1'\n"),
    ("db/run.ps1", f"& {PSQL_NAME}.exe -d x\n"),
    (".github/workflows/w.yml", f"  run: docker exec -i db {PSQL_NAME} -d x\n"),
    ("conf/run.bat", f"C:\\pg\\bin\\{PSQL_NAME}.exe -d x\n"),
])
def test_a_psql_shell_out_is_flagged(path, src):
    assert flags(PSQL, path, src), (path, src)


@pytest.mark.parametrize("src", [
    "q = 'SELECT a FROM t WHERE k = %s'\nrows(q, params=[k])\n", f"msg = f'no {PSQL_NAME} client on {{path}}'\n",
    f"# see the {PSQL_NAME} manual\n", f"BIN = '{PSQL_NAME}_helper'\n", f"x = {PSQL_NAME}_args\n"])
def test_prose_and_bound_queries_are_not_flagged(src):
    assert not flags(PSQL, "dt/x.py", src) and not flags(PSQL, "db/x.sh", src), src


@pytest.mark.parametrize("path", ["tests/unit/test_x.py", "docs/x.md", "dt/x.sql", "web/x.ts"])
def test_tests_documents_and_other_types_are_not_read_for_psql(path):
    assert not reads(PSQL, path), path


# ---- SQL built by string formatting: ruff's S608 over the repository; pyproject.toml lists the files that still do it --------------------

def test_sql_built_from_a_string_is_ruff_s608_and_the_listed_files_still_build_it():
    """One ruff run: a planted f-string statement fails in a new file and a listed file still has a finding (the list only shrinks)."""
    import sys
    ignores = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]["per-file-ignores"]
    assert "S608" in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]["select"]
    assert not any(k.startswith("!") for k in ignores) and ignores["tests/**"] == ["S608", "S311", "S324"]
    files = sorted(k for k, v in ignores.items() if "S608" in v and k != "tests/**")
    assert all((ROOT / f).is_file() for f in files), [f for f in files if not (ROOT / f).is_file()]
    p = subprocess.run([sys.executable, "-m", "ruff", "check", "--select", "S608", "--config", "lint.per-file-ignores = {}", "--output-format", "concise",
                        "--no-cache", "-q", *files], cwd=ROOT, capture_output=True, text=True)
    found = {line.split(":", 1)[0].replace("\\", "/") for line in p.stdout.splitlines() if "S608" in line}
    assert found == set(files), f"clean now, delete the line: {sorted(set(files) - found)}"
    planted = subprocess.run([sys.executable, "-m", "ruff", "check", "--stdin-filename", "dt/new_module.py", "--select", "S608", "--no-cache", "-q", "-"],
                             cwd=ROOT, input="def q(t, k):\n    return f'SELECT a FROM {t} WHERE k = {k}'\n", capture_output=True, text=True)
    assert planted.returncode == 1 and "S608" in planted.stdout


# Entry points: an `if __name__ == "__main__":` line, either operand order, at any indent (the project lead's rule of 2026-11-30).

GUARD = 'if __name__ == "__main__":\n    main()\n'


@pytest.mark.parametrize("src, want", [
    (GUARD, True), ("if __name__=='__main__': main()\n", True), ("if '__main__' == __name__:\n    run()\n", True),
    ("def f():\n    return 1\n\n" + GUARD, True), ("def g():\n    " + GUARD, True), ("x = (\n" + GUARD, True),
    ("x = 1\n", False), ("# " + GUARD, False), ("src = 'if __name__ == \"__main__\":'\n", False),
    ("runpy.run_path(p, run_name='__main__')\n", False), ("ns = {'__name__': '__main__'}\n", False),
    ("if __name__ != '__main__':\n    x = 1\n", False)])
def test_a_main_guard_line_is_flagged(src, want):
    assert flags(ENTRY, "dt/new_job.py", src) is want and flags(ENTRY, "tests/unit/test_x.py", src) is want     # tests are judged alike


@pytest.mark.parametrize("path", ["dt/archive/old_job.py", "archive/x.py", "dt/new_job.sh", "docs/x.md"])
def test_history_and_other_types_are_not_read_for_entry_points(path):
    assert not reads(ENTRY, path), path


# ---- the lists only shrink: a file may leave an exclude list or S608's per-file-ignores, never join one -----------------------------------
#
# Judged against the merge base with origin/main (what governance/lint_ratchet.py's compare_*_to_base did): every tracked file a hook of the base
# reads, this tree's hook of the same id still reads, and every tracked Python file S608 held at the base, it still holds. A hook or the S608
# rule that the base does not have is its own introduction, so there is nothing to compare it with.

def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def base_text(path):
    """The file at the merge base of HEAD and origin/main, or None when it is not there; skips when the clone has no origin/main."""
    if _git("rev-parse", "--verify", "--quiet", "refs/remotes/origin/main").returncode != 0:
        pytest.skip("no origin/main ref in this clone: the lists cannot be compared with the base (git fetch origin main)")
    mb = _git("merge-base", "HEAD", "origin/main")
    assert mb.returncode == 0, f"no merge base of HEAD and origin/main: {mb.stderr.strip()}"
    shown = _git("show", f"{mb.stdout.strip()}:{path}")
    return shown.stdout if shown.returncode == 0 else None


TRACKED = [p for p in _git("ls-files", "-z").stdout.split("\0") if p]


def renamed_from():
    """Each path of HEAD that git sees as a rename since the merge base, mapped to its path there: a moved file keeps the base's verdict."""
    mb = _git("merge-base", "HEAD", "origin/main").stdout.strip()
    out = _git("diff", "--name-status", "-M", "-z", mb, "HEAD").stdout.split("\0")
    pairs, i = {}, 0
    while i < len(out) - 1:
        if out[i].startswith("R"):
            pairs[out[i + 2]] = out[i + 1]
            i += 3
        else:
            i += 2
    return pairs


def test_no_hook_stops_reading_a_file_its_base_read():
    base = base_text(".pre-commit-config.yaml")
    assert base is not None, ".pre-commit-config.yaml is not at the merge base"
    base_hooks = {h["id"]: h for r in yaml.safe_load(base)["repos"] for h in r["hooks"]}
    was = renamed_from()
    archived = {p for p in was if re.search(r"(^|/)archive/", p)}       # a finished unit of work moved to its archive/ is history (CLAUDE.md discipline 7)
    joined = {hid: sorted(p for p in TRACKED if p not in archived and reads(base_hooks[hid], was.get(p, p)) and not reads(HOOKS[hid], p))
              for hid in set(HOOKS) & set(base_hooks)}
    assert not any(joined.values()), {hid: paths[:20] for hid, paths in joined.items() if paths}


def s608_held(pyproject, paths):
    """The Python files of `paths` that ruff's S608 checks under a pyproject.toml text (a `!pattern` key ignores every file outside it)."""
    lint = tomllib.loads(pyproject).get("tool", {}).get("ruff", {}).get("lint", {})
    if "S608" not in lint.get("select", []):
        return set()
    keys = [k for k, v in lint.get("per-file-ignores", {}).items() if "S608" in v]

    def ignored(p, k):          # fnmatch's `*` also crosses `/`: a key reads at least the files ruff's glob does, never fewer
        return not fnmatch.fnmatchcase(p, k[1:]) if k.startswith("!") else fnmatch.fnmatchcase(p, k)
    return {p for p in paths if p.endswith(".py") and not any(ignored(p, k) for k in keys)}


def test_s608_holds_every_file_it_held_at_the_base():
    base = base_text("pyproject.toml")
    assert base is not None, "pyproject.toml is not at the merge base"
    was = s608_held(base, TRACKED)
    if not was:
        pytest.skip("the base does not select S608: this tree introduces it")
    dropped = sorted(was - s608_held((ROOT / "pyproject.toml").read_text(encoding="utf-8"), TRACKED))
    assert not dropped, f"per-file-ignores widened against the base: S608 no longer reads {dropped[:20]}"


def test_s608_held_reads_ruff_s_keys():
    toml = '[tool.ruff.lint]\nselect = ["S608"]\n[tool.ruff.lint.per-file-ignores]\n"tests/**" = ["S608"]\n"db/pub/x.py" = ["S608", "E501"]\n'
    assert s608_held(toml, ["tests/unit/t.py", "db/pub/x.py", "db/pub/y.py", "dt/a.py", "README.md"]) == {"db/pub/y.py", "dt/a.py"}
    neg = '[tool.ruff.lint]\nselect = ["S608"]\n[tool.ruff.lint.per-file-ignores]\n"!dt/api/**" = ["S608"]\n'
    assert s608_held(neg, ["dt/api/a.py", "dt/b.py"]) == {"dt/api/a.py"}
    assert s608_held('[tool.ruff.lint]\nselect = ["F401"]\n', ["dt/a.py"]) == set()


# ---- the workflow linters: zizmor (security) and actionlint, remote hooks pinned by commit ---------------------------------------------

REPOS = {r["repo"]: r for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]}
LINTERS = {"https://github.com/zizmorcore/zizmor-pre-commit": "zizmor", "https://github.com/rhysd/actionlint": "actionlint"}


@pytest.mark.parametrize("repo", sorted(LINTERS))
def test_each_workflow_linter_is_pinned_by_commit_and_runs_in_every_stage(repo):
    """Pinned by a full commit (`pre-commit autoupdate --freeze`), never a moving tag; no `stages`, so the gate's manual stage runs it."""
    r = REPOS[repo]
    assert re.fullmatch(r"[0-9a-f]{40}", r["rev"]), r["rev"]
    (hook,) = r["hooks"]
    assert hook["id"] == LINTERS[repo] and "stages" not in hook and "files" not in hook and "exclude" not in hook


def test_zizmor_runs_offline_and_no_audit_is_disabled_as_a_whole():
    """Offline: the gate's unit job holds no GitHub token for the online audits, so a local run judges as the gate does. A finding is answered
    on its own line (`# zizmor: ignore[<audit>] <reason>`), never by a configuration that turns an audit off or ignores a whole file. The one
    configuration, zizmor.yml at the root, only tightens: `unpinned-uses` asks every action, actions/* included, for a full commit (#1901)."""
    assert HOOKS["zizmor"]["args"] == ["--no-progress", "--offline"]
    assert yaml.safe_load((ROOT / "zizmor.yml").read_text(encoding="utf-8")) == {"rules": {"unpinned-uses": {"config": {"policies": {"*": "hash-pin"}}}}}
    for name in ("zizmor.yaml", ".github/zizmor.yml", ".github/zizmor.yaml"):
        assert not (ROOT / name).exists(), name
    for path in sorted((ROOT / ".github").rglob("*.y*ml")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"#\s*zizmor:\s*ignore\[([^\]]*)\](.*)$", line)
            if m:
                assert m.group(1) and "," not in m.group(1), f"{path.name}:{n}: one audit per ignore comment"
                assert len(m.group(2).strip()) >= 20, f"{path.name}:{n}: an ignore comment carries its reason"


def test_actionlint_knows_every_self_hosted_label_the_workflows_ask_for():
    """actionlint refuses a runner label it does not know; .github/actionlint.yaml lists the custom ones, which .github/runners.yaml declares. A
    `runs-on` of `fromJSON(needs.<job>.outputs.<name>)` (promote.yml's gate) asks for each label list that output's expression can give."""
    known = set(yaml.safe_load((ROOT / ".github" / "actionlint.yaml").read_text(encoding="utf-8"))["self-hosted-runner"]["labels"])
    asked = set()
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}
        for job in jobs.values():
            labels = job.get("runs-on", [])
            m = re.fullmatch(r"\$\{\{ fromJSON\(needs\.([\w-]+)\.outputs\.([\w-]+)\) \}\}", labels) if isinstance(labels, str) else None
            choices = [yaml.safe_load(c) for c in re.findall(r"'(\[[^']*\])'", jobs[m.group(1)]["outputs"][m.group(2)])] if m else [labels]
            assert choices, path.name
            for labels in choices:
                if isinstance(labels, list) and "self-hosted" in labels:
                    asked |= set(labels) - {"self-hosted", "linux", "x64", "windows"}
    assert asked and asked == known, (asked, known)


# ---- the migration linters (#814; they replaced db/migration_txn.py and migration_engine_reads.refusals): Squawk, and the planner's statement list as pygrep ------------
#
# Flyway runs each migration file in one transaction with its history row (decision 0064). Squawk parses the file under db/squawk.toml; the
# pygrep line holds the statements PostgreSQL refuses inside a transaction. The planted files run through squawk only where it is on PATH
# (the hook installs its own copy), as the promtool tests do; the rest is read from the configuration.

SQUAWK, NOT_IN_TXN = HOOKS["squawk"], HOOKS["migration-not-in-a-transaction"]
SQUAWK_TOML = tomllib.loads((ROOT / "db" / "squawk.toml").read_text(encoding="utf-8"))
TXN_RULES = {"transaction-nesting", "ban-uncommitted-transaction", "ban-concurrent-index-creation-in-transaction", "ban-drop-database"}
MIGRATION_FILES = [p for p in TRACKED if re.fullmatch(r"db/(migrate_[^/]+|pub/migrate_pub_[^/]+|rollback/[^/]+)\.sql", p)]
OWN_TRANSACTION = ["BEGIN;\nCREATE TABLE t (a int);\nCOMMIT;\n", "  start transaction;\nSELECT 1;\ncommit;\n", "SELECT 1;\nEND;\n",
                   "CREATE TABLE t (a int);\nROLLBACK;\n", "BEGIN;\nCREATE TABLE t (a int);\n"]
# One planted statement per alternative of the pygrep entry, in its order: each is flagged, and each goes unseen without its own alternative.
NOT_IN_A_TRANSACTION = ["CREATE INDEX CONCURRENTLY i ON t (a);", "VACUUM t;", "ALTER SYSTEM SET work_mem = '1GB';", "CREATE DATABASE d;",
                        "DROP DATABASE d;", "ALTER TYPE mood\n  ADD VALUE 'ok';", "CREATE TABLESPACE s LOCATION '/x';", "\x5cconnect other\nSELECT 1;"]
SINGLE = "CREATE TABLE t (a int);\nINSERT INTO t VALUES (1);\nDO $$\nBEGIN\n  PERFORM 1;\nEND;\n$$;\n"     # a plpgsql END; is no COMMIT


def test_squawk_is_pinned_to_one_release_and_both_hooks_run_in_every_stage():
    """An exact release from PyPI, never a range; no `stages`, so the gate's manual stage runs both; the files reach them one by one."""
    (dep,) = SQUAWK["additional_dependencies"]
    assert re.fullmatch(r"squawk-cli==\d+\.\d+\.\d+", dep), dep
    assert SQUAWK["language"] == "python" and SQUAWK["entry"] == "squawk --config=db/squawk.toml"
    assert NOT_IN_TXN["language"] == "pygrep" and NOT_IN_TXN["args"] == ["--multiline"] and NOT_IN_TXN["files"] == SQUAWK["files"]
    for h in (SQUAWK, NOT_IN_TXN):
        assert "stages" not in h and "always_run" not in h and "pass_filenames" not in h, h["id"]


@pytest.mark.parametrize("path, read", [("db/migrate_099_x.sql", True), ("db/pub/migrate_pub_099_x.sql", True), ("db/rollback/099_x_before.sql", True),
                                        ("db/init/02_schemas.sql", False), ("db/pub/build_values.sql", False), ("db/migrate_099_x.py", False),
                                        ("dbt/models/x.sql", False), ("db/rehearsal/window2_checksums.sql", False)])
def test_the_hooks_read_the_three_kinds_of_migration_file_and_nothing_else(path, read):
    assert reads(SQUAWK, path) is read and reads(NOT_IN_TXN, path) is read, path


def test_the_exclude_list_is_the_old_files_with_their_own_transaction_at_or_below_flyway_s_baselines():
    """History, and it only shrinks: each entry is one tracked file that Flyway never runs (a rollback file, or a version at or below its
    configuration's baselineVersion), so its checksum forbids the edit; a new file beside it is read."""
    base = {name: int(tomllib.loads((ROOT / "db" / "flyway" / f"{name}.toml").read_text(encoding="utf-8"))["flyway"]["baselineVersion"])
            for name in ("warehouse", "pub")}
    paths = listed(SQUAWK, 0)
    assert paths and len(set(paths)) == len(paths)
    for path in paths:
        assert path in MIGRATION_FILES and not reads(SQUAWK, path) and reads(NOT_IN_TXN, path), path
        m = re.fullmatch(r"db/(pub/migrate_pub_|migrate_)(\d+)_[^/]+\.sql", path)
        assert path.startswith("db/rollback/") or int(m.group(2)) <= base["pub" if m.group(1).startswith("pub") else "warehouse"], path
        assert reads(SQUAWK, path.rsplit("/", 1)[0] + "/migrate_999_added.sql")


def test_squawk_assumes_flyway_s_transaction_and_keeps_only_the_transaction_rules():
    # the warehouse of record's major, the oldest a migration runs on (pgdt-pubdb, db/Dockerfile's plain build, is newer)
    pg_major = re.search(r'^IMAGE = SERVERS\["(\d+)"\]\.image', (ROOT / "db" / "dev_database.py").read_text(encoding="utf-8"), re.M).group(1)
    assert SQUAWK_TOML["assume_in_transaction"] is True and SQUAWK_TOML["pg_version"].split(".")[0] == pg_major
    excluded = SQUAWK_TOML["excluded_rules"]
    assert not TXN_RULES & set(excluded) and len(set(excluded)) == len(excluded) and "included_rules" not in SQUAWK_TOML
    assert set(SQUAWK_TOML) == {"assume_in_transaction", "pg_version", "excluded_rules"}            # no excluded_paths: the hook's list is the one


def test_the_entry_has_one_alternative_per_statement_and_each_is_needed():
    alts = [a.strip() for a in NOT_IN_TXN["entry"].removeprefix("(?ix)").split(" | ")]
    assert len(alts) == len(NOT_IN_A_TRANSACTION)
    for i, sql in enumerate(NOT_IN_A_TRANSACTION):
        text = f"CREATE TABLE t (a int);\n{sql}\n"
        assert flags(NOT_IN_TXN, "db/migrate_999_x.sql", text), sql
        assert flags(NOT_IN_TXN, "db/migrate_999_x.sql", text.lower()), sql                       # any case, as PostgreSQL reads it
        assert not hits(NOT_IN_TXN, text.encode(), entry="(?ix)" + " | ".join(a for j, a in enumerate(alts) if j != i)), sql


def test_a_file_that_runs_in_one_transaction_is_clean_and_so_is_every_tracked_migration():
    assert not flags(NOT_IN_TXN, "db/migrate_999_x.sql", SINGLE) and not flags(NOT_IN_TXN, "db/rollback/999_x_before.sql", SINGLE)
    assert len(MIGRATION_FILES) >= 100
    assert [p for p in MIGRATION_FILES if not reads(NOT_IN_TXN, p)] == []
    assert [p for p in MIGRATION_FILES if hits(NOT_IN_TXN, (ROOT / p).read_bytes())] == []


SQUAWK_BIN = shutil.which("squawk")


def squawk(*paths):
    return subprocess.run([SQUAWK_BIN, "--config=db/squawk.toml", *map(str, paths)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


@pytest.mark.skipif(SQUAWK_BIN is None, reason="squawk is not on PATH")
def test_squawk_fails_a_file_with_its_own_transaction_or_a_concurrent_index_and_passes_a_plain_one(tmp_path):
    for i, sql in enumerate([*OWN_TRANSACTION, "CREATE TABLE t (a int);\nCREATE INDEX CONCURRENTLY i ON t (a);\n", "DROP DATABASE d;\n"]):
        (tmp_path / f"bad_{i}.sql").write_text(sql, encoding="utf-8")
        assert squawk(tmp_path / f"bad_{i}.sql").returncode == 1, sql
    (tmp_path / "single.sql").write_text(SINGLE, encoding="utf-8")
    run = squawk(tmp_path / "single.sql")
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(SQUAWK_BIN is None, reason="squawk is not on PATH")
def test_squawk_passes_every_tracked_migration_it_reads_and_fails_each_listed_one():
    run = squawk(*[p for p in MIGRATION_FILES if reads(SQUAWK, p)])
    assert run.returncode == 0, run.stdout + run.stderr
    clean = [p for p in listed(SQUAWK, 0) if squawk(p).returncode == 0]
    assert clean == [], f"clean now, delete the line: {clean}"
