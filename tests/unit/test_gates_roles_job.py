"""gates.yml: the agent-role probes are not a job of the pull request workflow (they need the superuser; verify.py runs them), and no step of the workflow spells the superuser.

Read as text and as YAML; nothing runs.
"""
import pathlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
JOBS = WF["jobs"]


def steps_text(job):
    return "\n".join(str(s.get("run", "")) + " " + str(s.get("name", "")) for s in JOBS[job]["steps"])


def test_no_step_of_the_workflow_spells_the_superuser():
    assert "-U postgres" not in TEXT


def test_the_role_probes_are_not_a_job_of_this_workflow():
    # The probes SET ROLE as the superuser, so they need Docker; no runner of a pull request has Docker (2026-11-24). They run as step 1b of verify.py, in the 05:00 run on the main checkout.
    assert "roles" not in JOBS
    assert "check_role_grants.py" not in TEXT
    assert "roles" not in JOBS["changes"]["outputs"]
    assert not [s for s in JOBS["changes"]["steps"] if s.get("id") == "r"]


def test_verify_py_still_runs_the_role_probes():
    v = (ROOT / "governance" / "verify.py").read_text(encoding="utf-8")
    assert "check_role_grants.py" in v and "1b. Agent role permissions" in v


def test_the_database_job_runs_on_the_database_runners_and_checks_its_role():
    job = JOBS["gates"]
    assert job["runs-on"] == ["self-hosted", "linux", "x64", "esi-db"]
    assert job["env"]["DT_DB_ROLE"] == "pgdt_ci_ro" and "DT_DSN" not in job["env"]                       # dt/db's read-only route, from PGDT_CI_RO_DSN_FILE
    reach = [s for s in job["steps"] if s.get("name") == "the database must be reachable, as the read-only role"][0]["run"]
    code = "\n".join(l for l in reach.splitlines() if not l.lstrip().startswith("#"))
    assert "current_user" in code and '"dsn pgdt_ci_ro pgdt_ci_ro"' in code
    assert 'if [ -n "${DT_DB_CONTAINER:-}" ]' in code and 'if [ -n "${DT_DSN:-}" ]' in code and "PGDT_CI_RO_DSN_FILE" in code
    assert "docker" not in code.lower() and "-U postgres" not in code
    assert "cat " not in code and "PGPASSFILE" not in code                                                 # neither file's content is printed
    steps = [s.get("name") or s.get("uses", "") for s in job["steps"]]
    assert steps.index("the database must be reachable, as the read-only role") < steps.index("contracts and the golden reference")
    assert job["steps"][0]["with"]["fetch-depth"] == 0 and job["timeout-minutes"] == 120
    run = "\n".join(str(s.get("run", "")) for s in job["steps"])
    assert "uv sync --frozen --project dbt" in run and "governance/golden.py --check" in run
    assert 'mode=(--db-only)' in run and 'mode=(--skip-state)' in run


def test_the_database_password_is_masked_right_after_the_route_check_and_never_printed():
    names = [s.get("name") or s.get("uses", "") for s in JOBS["gates"]["steps"]]
    reach = names.index("the database must be reachable, as the read-only role")
    assert names[reach + 1] == "the database password is masked in this job's log"
    run = JOBS["gates"]["steps"][reach + 1]["run"]
    code = [l.strip() for l in run.splitlines() if not l.lstrip().startswith("#")]
    assert code[0].startswith('pw="$(head -n 1 "${PGPASSFILE:?') and "cut -d: -f5-" in code[0]
    assert [l for l in code if "$pw" in l and l.startswith("echo")] == ['echo "::add-mask::$pw"']           # the mask command alone carries it
    assert "set -x" not in run and "cat " not in run and code[-1] == "unset pw"


def test_no_step_of_the_database_job_names_a_container():
    for step in JOBS["gates"]["steps"]:
        assert "DT_DB_CONTAINER" not in (step.get("env") or {}), step.get("name")
