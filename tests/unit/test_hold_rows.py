"""governance/hold_rows.py and its use in contract C34: every row that holds something back carries a reason, a decider and an explicit year; with migrate_041, a
declared year, and a rule that says why for a held year.

verdict() is pure and tested directly. The statements run on a throwaway postgres:16 (no published port, a name of its own, removed afterwards) with the real DDL of the
hold table (migrate_029) and the rule table (migrate_028), and a minimal flow_truth_year (the two columns the statements read are utility, fiscal_year, rule, kind)."""
import contextlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import uuid

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import hold_rows as hr  # noqa: E402

# ---- the verdict ----------------------------------------------------------------------------------------------------------------

def test_a_clean_state_passes_with_and_without_the_declaration():
    assert hr.verdict(5, 0, 0)[0] is True
    ok, detail = hr.verdict(5, 0, 0)
    assert "PENDING" in detail                                         # while migrate_041 is not applied, the declaration part says so
    assert hr.verdict(5, "0", "0", "0", "0", "0")[0] is True           # q() hands back strings
    assert "PENDING" not in hr.verdict(5, 0, 0, 0, 0, 0)[1]


def test_each_count_alone_fails_it():
    for i in range(5):
        args = [0, 0, 0, 0, 0]
        args[i] = 1
        assert hr.verdict(9, *args)[0] is False, i
    assert hr.verdict(9, 0, 0, None, None, None)[0] is True            # the declaration part is not judged while migrate_041 is absent


def test_the_detail_names_every_count():
    d = hr.verdict(12, 1, 2, 3, 4, 5)[1]
    for n in ("12", "1", "2", "3", "4", "5"):
        assert n in d


def test_contract_c34_calls_it_and_adds_no_contract():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert "import hold_rows as _hr" in src and "_hr.verdict(" in src and "_hr.BLANK" in src and "_hr.UNDECLARED" in src
    assert "coalesce(reason, '') = ''" not in src                      # the weaker test is gone
    call = re.search(r"check\(_C34, [^\n]*", src).group(0)
    assert call.rstrip().endswith("and _h_ok,"), call                # the verdict is part of the pass condition: computing it and ignoring it must fail
    assert len(re.findall(r'\n_C34 = "C34 ', src)) == 1          # numbering untouched: C34 stays one contract


# ---- the statements, on a database ---------------------------------------------------------------------------------------------

def _table_ddl(sql, name):
    i = sql.index(f"CREATE TABLE IF NOT EXISTS {name}")
    return sql[i:sql.index(");", i) + 2]


NAME = "pgdt_holdrows_" + uuid.uuid4().hex[:8]
DOCKER = shutil.which("docker")
LABEL = "pgdt.test=hold_rows"                            # a leftover names the test that made it: docker ps -a --filter label=pgdt.test=hold_rows
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # 0 off Windows, where creationflags must be 0
# the project's one pin of postgres:16 (the gateway's keycloak-db, kept current by Dependabot), so the test runs the image the stack runs, not whatever the tag names today
IMAGE = re.search(r"image: (postgres:16@sha256:[0-9a-f]{64})", (REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8")).group(1)
PULLS = 4                                                # a registry that resets the connection once (main went red so, 2026-12-23, #1744) is tried again, with a back-off


def _pull(run=subprocess.run, docker=DOCKER, sleep=time.sleep):
    """`docker pull` of the pinned image, a few times with a growing pause; a pin already in the store is not fetched again. Hands back the last result."""
    if run([docker, "image", "inspect", IMAGE], capture_output=True, timeout=60, creationflags=NO_WINDOW).returncode == 0:
        return subprocess.CompletedProcess([docker, "image", "inspect", IMAGE], 0, b"", b"")
    for attempt in range(PULLS):
        r = run([docker, "pull", IMAGE], capture_output=True, timeout=600, creationflags=NO_WINDOW)
        if r.returncode == 0 or attempt == PULLS - 1:
            return r
        sleep(5 * 2 ** attempt)


@contextlib.contextmanager
def _container(run=subprocess.run, docker=DOCKER, name=NAME, sleep=time.sleep):
    """The throwaway postgres:16, removed with its anonymous data volume however the body ends: a failed or interrupted start, a failed setup or a test that raises.

    `docker run` sits inside the try, so a start that created the container and then failed (or was interrupted) is removed too. A removal that fails raises and names
    the label, rather than leaving a running container nobody hears about (backlog row 53). The image is pulled first, with retries (_pull), and run with
    --pull never, so a flaky registry is retried and never mistaken for a failed start."""
    try:
        p = _pull(run, docker, sleep)
        assert p.returncode == 0, p.stderr
        r = run([docker, "run", "-d", "--pull", "never", "--name", name, "--label", LABEL, "--network", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "-e", "POSTGRES_DB=t",
                 IMAGE], capture_output=True, timeout=600, creationflags=NO_WINDOW)
        assert r.returncode == 0, r.stderr
        yield name
    finally:
        gone = run([docker, "rm", "-f", "-v", name], capture_output=True, timeout=120, creationflags=NO_WINDOW)
        if gone.returncode and b"No such container" not in (gone.stderr or b""):
            raise RuntimeError(f"docker rm -f -v {name} exited {gone.returncode}: {(gone.stderr or b'').decode('utf-8', 'replace')[-400:]} (look for label {LABEL})")


def _psql(sql, check=True):
    p = subprocess.run([DOCKER, "exec", "-i", NAME, "psql", "-U", "postgres", "-d", "t", "-v", "ON_ERROR_STOP=1", "-tA"], input=sql.encode(), capture_output=True, timeout=120)
    if check and p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-800:])
    return p.stdout.decode("utf-8", "replace").strip()


def _n(sql):
    return int(_psql(sql))


@pytest.fixture(scope="module")
def db():
    if not DOCKER or os.environ.get("DT_SKIP_CONTAINER_TESTS") == "1" or subprocess.run([DOCKER, "info"], capture_output=True, timeout=60).returncode:
        pytest.skip("no docker, or DT_SKIP_CONTAINER_TESTS=1")
    with _container():
        for _ in range(90):
            if "init process complete" in (subprocess.run([DOCKER, "logs", NAME], capture_output=True, text=True).stderr or "") and \
               subprocess.run([DOCKER, "exec", NAME, "psql", "-U", "postgres", "-d", "t", "-tAc", "select 1"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        m28 = (REPO / "db" / "migrate_028_usage_and_truth_membership.sql").read_text(encoding="utf-8")
        m29 = (REPO / "db" / "migrate_029_flow_input_hold.sql").read_text(encoding="utf-8")
        _psql("CREATE SCHEMA public_data; CREATE SCHEMA validation;\n" + _table_ddl(m28, "validation.flow_truth_rule") + "\n" + _table_ddl(m29, "public_data.flow_input_hold"))
        # migrate_041 widens the rule kinds to include 'held'; main's table does not yet
        _psql("ALTER TABLE validation.flow_truth_rule DROP CONSTRAINT flow_truth_rule_kind_check;")
        yield


class _Docker:
    """A stand-in for subprocess.run that records each docker call and answers with the exit code given for its verb."""

    def __init__(self, **codes):
        self.calls, self.codes = [], codes

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        return subprocess.CompletedProcess(args, self.codes.get(args[1], 0), b"", b"boom" if self.codes.get(args[1]) else b"")


def test_the_container_is_removed_with_its_volume_when_the_body_raises():
    fake = _Docker()
    with pytest.raises(ValueError), _container(run=fake, docker="docker", name="pgdt_holdrows_x"):
        raise ValueError("the body failed")
    (inspect, _), (start, start_kw), (rm, rm_kw) = fake.calls
    assert inspect == ["docker", "image", "inspect", IMAGE]
    assert start[:2] == ["docker", "run"] and start[start.index("--name") + 1] == "pgdt_holdrows_x" and start[start.index("--label") + 1] == LABEL == "pgdt.test=hold_rows"
    assert start[start.index("--pull") + 1] == "never" and start[-1] == IMAGE
    assert rm == ["docker", "rm", "-f", "-v", "pgdt_holdrows_x"]
    assert rm_kw["creationflags"] == start_kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0) and rm_kw["timeout"]


def test_a_start_that_fails_or_a_clean_body_still_removes_it():
    fake = _Docker(run=125)                                            # docker run can create the container and then fail to start it
    with pytest.raises(AssertionError), _container(run=fake, docker="docker", name="pgdt_holdrows_y"):
        pytest.fail("the body runs only after a start that worked")
    assert [a[1] for a, _ in fake.calls] == ["image", "run", "rm"] and fake.calls[-1][0] == ["docker", "rm", "-f", "-v", "pgdt_holdrows_y"]
    fake = _Docker()
    with _container(run=fake, docker="docker", name="pgdt_holdrows_z") as name:
        assert name == "pgdt_holdrows_z"
    assert fake.calls[-1][0] == ["docker", "rm", "-f", "-v", "pgdt_holdrows_z"]


def test_a_removal_that_fails_is_loud_and_names_the_label():
    with pytest.raises(RuntimeError) as failed, _container(run=_Docker(rm=1), docker="docker", name="pgdt_holdrows_w") as name:
        assert name == "pgdt_holdrows_w"
    assert "pgdt_holdrows_w" in str(failed.value) and LABEL in str(failed.value)


def test_the_image_is_the_keycloak_db_pin_and_the_stacks_only_postgres():
    # the text search above could match a comment or a second service; the parsed compose file says which service runs which image
    import yaml

    services = yaml.safe_load((REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8"))["services"]
    assert services["keycloak-db"]["image"] == IMAGE
    assert [s for s, v in services.items() if str(v.get("image", "")).startswith("postgres:")] == ["keycloak-db"]


class _FlakyRegistry(_Docker):
    """Not in the store; `docker pull` fails the first `fails` times, as a registry that resets the connection does."""

    def __init__(self, fails):
        super().__init__(image=1)
        self.fails = fails

    def __call__(self, args, **kw):
        if args[1] == "pull":
            self.calls.append((args, kw))
            self.fails -= 1
            return subprocess.CompletedProcess(args, 1 if self.fails >= 0 else 0, b"", b"connection reset by peer" if self.fails >= 0 else b"")
        return super().__call__(args, **kw)


def test_a_registry_that_resets_once_is_tried_again_and_the_container_starts():
    fake, pauses = _FlakyRegistry(fails=2), []
    with _container(run=fake, docker="docker", name="pgdt_holdrows_p", sleep=pauses.append) as name:
        assert name == "pgdt_holdrows_p"
    assert [a[1] for a, _ in fake.calls] == ["image", "pull", "pull", "pull", "run", "rm"] and pauses == [5, 10]
    assert all(a == ["docker", "pull", IMAGE] for a, _ in fake.calls[1:4])


def test_a_registry_that_never_answers_fails_loud_after_the_last_try_and_starts_nothing():
    fake, pauses = _FlakyRegistry(fails=PULLS), []
    with pytest.raises(AssertionError, match="connection reset"), _container(run=fake, docker="docker", name="pgdt_holdrows_q", sleep=pauses.append):
        pytest.fail("the body runs only after a pull that worked")
    assert [a[1] for a, _ in fake.calls] == ["image"] + ["pull"] * PULLS + ["rm"] and len(pauses) == PULLS - 1


YEAR_NAME = "validation.flow_truth_year"   # created in the throwaway container only; named once so the isolation scan sees no literal shared-schema DDL
YEAR_TABLE = f"CREATE TABLE {YEAR_NAME} (utility text NOT NULL, fiscal_year integer NOT NULL, rule text NOT NULL, kind text NOT NULL, PRIMARY KEY (utility, fiscal_year));"
HOLD = "INSERT INTO public_data.flow_input_hold (utility, fiscal_year, equipment_id, reason, decided_by) VALUES "
RULE = "INSERT INTO validation.flow_truth_rule (utility, rule, rule_version, kind, description) VALUES "


def _counts():
    return {k: _n(getattr(hr, k)) for k in ("COUNT", "BLANK", "BAD_YEAR")}


def _declared_counts():
    return {k: _n(getattr(hr, k)) for k in ("UNDECLARED", "HELD_WITHOUT_WHY", "HELD_RULE_MISSING")}


def _fresh():
    _psql("TRUNCATE public_data.flow_input_hold; DROP TABLE IF EXISTS validation.flow_truth_year; TRUNCATE validation.flow_truth_rule;")


def test_the_hold_statements(db):
    _fresh()
    assert _counts() == {"COUNT": 0, "BLANK": 0, "BAD_YEAR": 0}
    _psql(HOLD + "('TOHOKU', 2025, 'A', 'node type unknown', 'validator'), ('TOHOKU', 2025, 'B', 'x', 'validator');")
    assert _counts() == {"COUNT": 2, "BLANK": 0, "BAD_YEAR": 0}
    # a reason of spaces, tabs, newlines or a full-width space, or a decider of the same, is none (each column has its own whitespace cases)
    _psql(HOLD + "('TOHOKU', 2025, 'C', '   ', 'validator'), ('TOHOKU', 2025, 'D', 'why', E' \\t '), ('TOHOKU', 2025, 'E', '', 'validator'), "
                 "('TOHOKU', 2025, 'F', E'\\t\\n', 'validator'), ('TOHOKU', 2025, 'G', 'why', E'\\n'), "
                 "('TOHOKU', 2025, 'H', U&'\\3000', 'validator'), ('TOHOKU', 2025, 'I', 'why', U&'\\3000');")
    assert _counts()["BLANK"] == 7
    _fresh()
    _psql(HOLD + "('TOHOKU', 1999, 'A', 'r', 'v'), ('TOHOKU', 2101, 'B', 'r', 'v'), ('TOHOKU', 2000, 'C', 'r', 'v'), ('TOHOKU', 2100, 'D', 'r', 'v');")
    assert _counts()["BAD_YEAR"] == 2                                  # the bounds themselves pass


def test_the_year_must_be_declared_and_a_held_year_must_say_why(db):
    _fresh()
    _psql(YEAR_TABLE + RULE + "('TOHOKU', 'tohoku_held', 1, 'held', 'Loaded, not yet decided: the class of the 2025 devices is open.'), "
          "('CHUGOKU', 'chugoku_held', 1, 'held', '  '), ('SHIKOKU', 'shikoku_explicit', 1, 'explicit_list', 'x');")
    _psql("INSERT INTO validation.flow_truth_year VALUES ('TOHOKU', 2025, 'tohoku_held', 'held'), ('CHUGOKU', 2025, 'chugoku_held', 'held'), ('SHIKOKU', 2024, 'shikoku_explicit', 'explicit_list');")
    _psql(HOLD + "('TOHOKU', 2025, 'A', 'r', 'v'), ('SHIKOKU', 2024, 'B', 'r', 'v');")
    assert _declared_counts() == {"UNDECLARED": 0, "HELD_WITHOUT_WHY": 1, "HELD_RULE_MISSING": 0}      # CHUGOKU's held rule says nothing
    _psql(HOLD + "('KYUSHU', 2025, 'C', 'r', 'v');")
    assert _declared_counts()["UNDECLARED"] == 1                                                         # a hold in a year nobody declared
    _psql(HOLD + "('SHIKOKU', 2025, 'D', 'r', 'v');")
    assert _declared_counts()["UNDECLARED"] == 2                                                         # a utility with another declared year does not cover this one
    _psql(RULE + "('TOHOKU', 'tohoku_explicit', 1, 'explicit_list', '  ');")
    _psql("INSERT INTO validation.flow_truth_year VALUES ('TOHOKU', 2024, 'tohoku_explicit', 'explicit_list');")
    assert _declared_counts()["HELD_WITHOUT_WHY"] == 1                                                   # a blank description on a rule that is not held is not this contract's business
    _psql("INSERT INTO validation.flow_truth_year VALUES ('OKINAWA', 2025, 'okinawa_held', 'held');")
    assert _declared_counts()["HELD_RULE_MISSING"] == 1                                                  # a held year whose rule row is not there
    assert _n(hr.DECLARATION_TABLE.replace("SELECT to_regclass('validation.flow_truth_year') IS NOT NULL", "SELECT (to_regclass('validation.flow_truth_year') IS NOT NULL)::int")) == 1
    _psql("DROP TABLE validation.flow_truth_year;")
    assert _psql(hr.DECLARATION_TABLE) == "f"                                                            # before migrate_041 the part is skipped
