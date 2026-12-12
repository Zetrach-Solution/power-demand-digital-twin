"""governance/policy.py and governance/policies/roles.yaml: every tracked path has one owner (0015 §3)."""
import importlib.util
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("policy", REPO / "governance" / "policy.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


def test_every_tracked_path_has_one_owner():
    assert policy.problems(policy.tracked_paths()) == []


def test_the_self_test_bites():
    ok, lines = policy.self_test()
    assert ok, lines


def test_codeowners_is_generated_from_the_policy():
    assert (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8") == policy.codeowners()


def test_known_paths_resolve_as_the_charter_says():
    pol, paths = policy.load(), policy.tracked_paths()
    want = {
        "dt/engine/estimate/v6_5/engine.py": ("estimation", "full", "claims"),
        "docs/key_numbers.json": ("platform", "full", "claims"),
        "artifacts/golden/fy2024.json": ("platform", "full", "claims"),
        "dbt/grants.yml": ("control_plane", "full", None),
        ".github/CODEOWNERS": ("lead", "full", "authority"),
        "governance/policies/roles.yaml": ("lead", "full", "lead_assistant_pr"),
        "CLAUDE.md": ("lead", "full", "lead_assistant_pr"),
        ".pre-commit-config.yaml": ("platform", "full", None),
        "dt/validate/station_scores.py": ("validator", "routine", None),
        "db/migrate_018_agent_roles.sql": ("platform", "full", None),
        "pipelines/persist_stage2_fy2024.py": ("estimation", "full", "claims"),
        "docs/DATA_CONTRACT.md": ("platform", "full", "project_lead_approval"),
    }
    for p, (owner, tier, reserved) in want.items():
        assert p in paths, f"{p} is not tracked: a pin on a missing file proves nothing"
        r = policy.resolve(p, pol, paths)
        assert (r["owner"], r["tier"], r["reserved"]) == (owner, tier, reserved), (p, r)


def test_the_reviewer_approves_every_class_and_codeowners_names_only_the_gate_files():
    """Decision 0047: no path is the project lead's and the reviewer approves every class. Decision 0048 (A-narrow, ruling of 2026-11-24): CODEOWNERS names exactly
    the gate files and the engine registry listed as code_owner_review, for the project lead's account."""
    pol = policy.load()
    assert set(pol["reserved_approver"].values()) == {"reviewer"}
    assert not [r for r, e in pol["paths"].items() if (e or {}).get("owner") == "project_lead"]
    named = [ln for ln in policy.codeowners(pol).splitlines() if ln and not ln.startswith("#")]
    assert named == [f"{'' if policy.unanchored(p) else '/'}{p} {pol['project_lead_account']}" for p in sorted(pol["code_owner_review"])]
    assert sorted(pol["code_owner_review"]) == sorted([
        ".github/CODEOWNERS",
        "governance/guarded_paths.py", "governance/policies/guarded_paths.yaml",
        "governance/policy.py", "orchestration/setup_pgdt_env.ps1",
        "dt/__init__.py", "dt/engine/__init__.py", "dt/engine/registry.py", "dt/engine/interface.py", "dt/engine/estimate/__init__.py", "dt/engine/estimate/national_estimate.py", "conf/model/engines/",
        "**/.gitattributes", "*.pyc", "*.pyo", "*.pyd", "*.so", "__pycache__/"])


def test_a_conditional_reservation_is_returned_so_the_gate_can_ask_the_reviewer():
    pol, paths = policy.load(), policy.tracked_paths()
    assert policy.resolve("dt/engine/estimate/v6_5/engine.py", pol, paths)["conditional"] is True
    assert policy.resolve("docs/key_numbers.json", pol, paths)["conditional"] is False
    assert policy.resolve("docs/DATA_CONTRACT.md", pol, paths)["conditional"] is False


def test_the_glossary_is_append_only_from_any_role():
    pol, paths = policy.load(), policy.tracked_paths()
    r = policy.resolve("docs/GLOSSARY.md", pol, paths)
    assert r["owner"] == "writer" and r["append_only_from_anywhere"] is True
    assert policy.resolve("docs/ACCURACY.md", pol, paths)["append_only_from_anywhere"] is False


def test_a_test_follows_the_code_under_test():
    pol, paths = policy.load(), policy.tracked_paths()
    assert policy.resolve("tests/unit/test_station_scores.py", pol, paths)["owner"] == "validator"
    assert policy.resolve("tests/unit/test_runs.py", pol, paths)["owner"] == "platform"
    assert policy.resolve("tests/unit/test_lf_adj_v5.py", pol, paths)["owner"] == "estimation"


# ---- a test of dt/ingest code is the data engineer's, whatever the file is called -----------------------------------------------------
# The name rule (test_<module>.py) covers most of dt/ingest. A test whose name is not a module's name falls back to platform unless roles.yaml names it,
# so this reads what each test file refers to: a dt/ingest module, and no module of any other package, means data_engineer.

def _ingest_only_tests(pol, paths):
    import re
    ingest = {pathlib.PurePosixPath(p).stem for p in paths if p.startswith("dt/ingest/") and p.endswith(".py") and not p.endswith("__init__.py")}
    found = []
    for p in paths:
        if not (p.startswith("tests/") and p.endswith(".py") and pathlib.PurePosixPath(p).name.startswith("test_")):
            continue
        if p in ("tests/unit/test_policy.py", "tests/unit/test_english_only_markers.py"):      # this file quotes the import forms it looks for; the marker test lists paths as data, not code under test
            continue
        text = (REPO / p).read_text(encoding="utf-8")
        named = set(re.findall(r"dt/ingest/(\w+)\.py", text))
        named |= {a or b for a, b in re.findall(r"from dt\.ingest(?:\.(\w+))? import (\w+)", text)}
        named |= {m for m in re.findall(r"(?m)^\s*import (\w+)", text) if m in ingest}
        if named & ingest and not re.search(r"from (?:dt\.(?!ingest)\w+|governance\.\w+|orchestration\.\w+)", text):
            found.append(p)
    return found


def test_a_test_of_ingest_code_alone_belongs_to_the_data_engineer():
    pol, paths = policy.load(), policy.tracked_paths()
    found = _ingest_only_tests(pol, paths)
    assert "tests/unit/test_flow_sources.py" in found and "tests/unit/test_ingest_official_syscapa.py" in found      # the reader sees them
    wrong = [p for p in found if policy.resolve(p, pol, paths)["owner"] != "data_engineer"]
    assert wrong == []


def test_the_ingest_ownership_check_bites_when_a_naming_entry_is_removed():
    """The mutant: roles.yaml without the three entries that name tests whose file name is not a module's name. The check above must then fail on exactly them."""
    pol, paths = policy.load(), policy.tracked_paths()
    named = ["tests/unit/test_flow_sources.py", "tests/unit/test_flow_chubu_scope.py", "tests/unit/test_flow_followups.py"]
    assert all(n in pol["paths"] for n in named)
    mutant = dict(pol, paths={k: v for k, v in pol["paths"].items() if k not in named})
    wrong = sorted(p for p in _ingest_only_tests(mutant, paths) if policy.resolve(p, mutant, paths)["owner"] != "data_engineer")
    assert wrong == sorted(named)


def test_a_test_naming_ingest_and_another_package_is_not_taken_for_the_data_engineers():
    pol, paths = policy.load(), policy.tracked_paths()
    assert "tests/unit/test_db_lock_writers.py" not in _ingest_only_tests(pol, paths)
    assert policy.resolve("tests/unit/test_db_lock_writers.py", pol, paths)["owner"] == "platform"


def test_the_ingest_reader_sees_the_submodule_import_form(tmp_path, monkeypatch):
    """`from dt.ingest.flow_reload import reload_partition` names the module in the first group, not the second."""
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_x.py").write_text("from dt.ingest.flow_reload import reload_partition\n", encoding="utf-8")
    (tmp_path / "tests" / "unit" / "test_y.py").write_text("from dt.ingest import flow_reload\n", encoding="utf-8")
    monkeypatch.setitem(globals(), "REPO", tmp_path)
    paths = ["dt/ingest/flow_reload.py", "tests/unit/test_x.py", "tests/unit/test_y.py"]
    assert sorted(_ingest_only_tests(None, paths)) == ["tests/unit/test_x.py", "tests/unit/test_y.py"]
