"""governance/contract_scope.py: the contracts fast tier cuts only database contracts, only for a change that cannot affect them, and never leaves a name undefined."""
import ast
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import contract_scope as cs  # noqa: E402

SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8").replace("\r\n", "\n")


def test_every_database_contract_is_a_section_of_the_runner():
    ids = [cid for cid, _, _ in cs.sections(SRC)]
    assert cs.DB_CONTRACTS <= set(ids) and len(ids) == len(set(ids))


def test_only_a_change_confined_to_the_safe_places_skips_the_database_contracts():
    assert not cs.db_contracts_needed(["web/src/App.tsx", "docs/product/x.md", "tests/unit/test_x.py", "orchestration/a.py", ".github/workflows/gates.yml",
                                    "docs/key_numbers.json"])
    for path in ("dt/api/app.py", "db/migrate_042.sql", "data/MANIFEST.yaml", "governance/check_contracts.py", "governance/policies/roles.yaml",
                 "pipelines/sync_canonical.py", "README.md", "CLAUDE.md", "dbt/models/x.sql"):
        assert cs.db_contracts_needed(["web/src/App.tsx", path]), path
    assert cs.db_contracts_needed([]) and cs.db_contracts_needed(None)                       # nothing listed: run everything


def test_a_documentary_change_cuts_database_contracts_and_nothing_else_and_keeps_the_line_numbers():
    skip, why = cs.plan(SRC, ["web/src/App.tsx"])
    assert skip and set(skip) <= cs.DB_CONTRACTS
    out = cs.cut(SRC, skip)
    ast.parse(out)
    assert out.count("\n") == SRC.count("\n")
    for cid in skip:
        assert f'check("{cid} (database contract, skipped by the fast tier' in out
    assert cs.plan(SRC, ["dt/api/app.py"])[0] == []


def test_a_section_that_a_kept_section_reads_from_is_kept_too_so_no_name_is_undefined():
    secs = cs.sections(SRC)
    deps = cs.dependencies(SRC, secs)
    skip, _ = cs.plan(SRC, ["web/src/App.tsx"])
    kept = [cid for cid, _, _ in secs if cid not in skip]
    assert all(not (deps.get(c, set()) & set(skip)) for c in kept)
    # the property itself: planting a dependency of a kept section on a database one keeps that one
    src = "x = 1\n# C14 a\nv = q('a')\ncheck('C14', v)\n# C16 b\ncheck('C16', v)\n# end of contracts\n"
    assert cs.plan(src, ["web/a.ts"])[0] == [] and cs.dependencies(src, cs.sections(src))["C16"] == {"C14"}
    src2 = "x = 1\n# C14 a\nv = q('a')\ncheck('C14', v)\n# C16 b\ncheck('C16', x)\n# end of contracts\n"
    assert cs.plan(src2, ["web/a.ts"])[0] == ["C14"]


def test_the_launcher_is_in_front_of_the_first_check_and_runs_the_cut_source_once():
    head = SRC.split("# The container the contracts read", 1)[0]
    assert '("--changed-from" in sys.argv or _STATE_OFF) and "_FAST_TIER" not in globals()' in head and "_cs.cut(_src, _skip, state_ids=" in head and "sys.exit(0)" in head


STATE = {"C1", "C33", "C34"}                      # C30 left the runner for dbt (#945)


def test_the_state_contracts_are_exactly_the_three_and_database_contracts():
    assert cs.STATE_CONTRACTS == STATE and STATE <= cs.DB_CONTRACTS


def test_on_a_pull_request_the_state_contracts_and_nothing_else_are_cut_whatever_the_change_is():
    skip, why = cs.plan(SRC, ["dt/api/app.py"], state=True, fast=False)
    assert set(skip) == STATE and "pull request" in why
    assert set(cs.plan(SRC, ["dt/engine/estimate/v6_5.py", "db/migrate_043.sql"], state=True, fast=False)[0]) == STATE
    assert "C14" not in skip                                                                   # a database contract that is not a state contract still runs


def test_without_a_pull_request_nothing_is_cut_for_state():
    assert cs.plan(SRC, None)[0] == [] and cs.plan(SRC, ["dt/x.py"])[0] == []                 # main, the daily run and a manual run


def test_a_documentary_change_on_a_pull_request_cuts_both_sets_and_keeps_what_a_kept_section_reads():
    skip, _ = cs.plan(SRC, ["web/src/App.tsx"], state=True)
    assert STATE <= set(skip)
    deps = cs.dependencies(SRC, cs.sections(SRC))
    kept = [c for c, _, _ in cs.sections(SRC) if c not in skip]
    assert all(not (deps.get(c, set()) & set(skip)) for c in kept)


def test_a_cut_state_contract_says_it_is_state_and_where_it_runs_and_the_count_does_not_move():
    skip, _ = cs.plan(SRC, ["dt/api/app.py"], state=True, fast=False)
    out = cs.cut(SRC, skip, state_ids=cs.STATE_CONTRACTS)
    ast.parse(out)
    assert out.count(chr(10)) == SRC.count(chr(10))
    for cid in STATE:
        assert f'check("{cid} (database state, not run on a pull request: it runs when the database is written and daily on main)"' in out


def test_the_values_the_cut_sections_hand_on_are_defined_outside_them():
    header = SRC[:SRC.index("# C1 ")]
    assert "\ndef q(sql, params=None):" in header and "\ndef check(name, ok, detail=" in header and "_fy" not in header.split("print(", 1)[1]
    assert "import flow_year as _fy" in SRC[SRC.index("# C1 "):SRC.index("# C14 ")]


def test_the_runner_turns_the_state_cut_on_for_a_pull_request_in_ci_and_on_request():
    head = SRC.split("# The container the contracts read", 1)[0]
    assert "_cs0.state_off(sys.argv, _ev)" in head and "_cs.run_plan(_src, sys.argv, _ev," in head      # run_plan asks state_off itself, with the same argv and environment
    assert "git" not in head.split("_cs.run_plan(", 1)[0].split("import contract_scope as _cs\n", 1)[1]  # the change is listed in contract_scope, never by a copy here


def test_an_edit_to_a_state_contract_itself_makes_it_run_on_the_pull_request():
    # C1's section and its self-test live in the runner; the judgement modules are what they call
    for planted in ("governance/check_contracts.py", "governance/contract_scope.py", "governance/flow_year.py", "governance/hold_rows.py", "dt/db/client.py"):
        skip, why = cs.plan(SRC, ["dt/api/app.py", planted], state=True, fast=False)
        assert STATE.isdisjoint(skip), (planted, skip)
        assert "they run" in why


def test_the_modules_a_state_contract_calls_are_found_in_its_source_and_the_ones_they_import_too():
    inputs = cs.state_inputs(SRC)
    assert {"governance/flow_year.py", "governance/hold_rows.py"} <= inputs
    assert "governance/check_contracts.py" not in inputs                        # that one is in STATE_ALWAYS_INPUTS
    assert not inputs & {"web/", "dt/api/app.py"}


def test_a_new_import_in_a_state_section_widens_the_inputs_without_anyone_editing_a_list(tmp_path):
    (tmp_path / "governance").mkdir()
    (tmp_path / "governance" / "m1.py").write_text("import m2" + chr(10), encoding="utf-8")
    (tmp_path / "governance" / "m2.py").write_text("x = 1" + chr(10), encoding="utf-8")
    src = chr(10).join(["# C1 a", "import m1 as _m", "check('C1', True)", "# C16 b", "import other", "check('C16', True)", "# end of contracts", ""])
    assert cs.state_inputs(src, tmp_path) == {"governance/m1.py", "governance/m2.py"}


def test_a_change_that_cannot_be_listed_cuts_no_state_contract():
    assert cs.plan(SRC, None, state=True)[0] == [] and cs.plan(SRC, None, state=True, fast=False)[0] == []


def test_only_a_pull_request_inside_actions_or_the_flag_turns_the_state_cut_on():
    pr = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true"}
    assert cs.state_off([], pr) and cs.state_off(["--skip-state"], {}) and not cs.state_off([], {})
    assert not cs.state_off([], {"GITHUB_EVENT_NAME": "pull_request"})                  # a shell that inherited the event name alone is not CI
    assert not cs.state_off([], {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_ACTIONS": "true"})


def test_a_full_run_is_never_cut_by_a_variable_it_inherited():
    leaked = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true", "PGDT_CONTRACTS_FULL": "1"}
    assert not cs.state_off([], leaked) and not cs.state_off(["--skip-state"], leaked)
    skip, _ = cs.plan(SRC, ["dt/api/app.py"], state=cs.state_off([], leaked), fast=False)
    assert skip == []                                                                   # all five run


def test_the_change_is_listed_against_the_base_branch_for_a_pull_request_and_the_previous_head_for_a_push_in_actions(tmp_path):
    before = "3" * 40
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"before": before, "after": "4" * 40}), encoding="utf-8")
    push = {"GITHUB_EVENT_NAME": "push", "GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(event)}
    assert cs.change_base({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}) == "origin/main"
    assert cs.change_base(push) == before
    assert cs.change_base({**push, "GITHUB_ACTIONS": ""}) == ""                          # a shell that inherited the event name is not CI
    assert cs.change_base({**push, "GITHUB_EVENT_NAME": "workflow_dispatch"}) == ""
    assert cs.change_base({**push, "GITHUB_EVENT_PATH": str(tmp_path / "missing.json")}) == ""
    assert cs.change_base({k: v for k, v in push.items() if k != "GITHUB_EVENT_PATH"}) == ""
    for text in ('{"before": "%s"}' % ("0" * 40), '{"before": "main"}', "[1]", "not json"):    # a new branch, not a commit, not an object, unreadable
        event.write_text(text, encoding="utf-8")
        assert cs.change_base(push) == "", text


def test_a_push_that_asks_for_the_state_cut_runs_the_state_contracts_when_its_merge_touches_their_inputs_and_in_doubt():
    skip, why = cs.plan(SRC, ["docs/decisions/0052.md", "dt/api/app.py"], state=cs.state_off(["--skip-state"], {"GITHUB_EVENT_NAME": "push"}), fast=False)
    assert STATE <= set(skip) and not (set(skip) & (cs.DB_CONTRACTS - STATE)) and "database state" in why      # only the five, never another database contract
    assert STATE.isdisjoint(cs.plan(SRC, ["dt/db/client.py"], state=True, fast=False)[0])
    assert cs.plan(SRC, None, state=True, fast=False)[0] == []                          # no base (change_base gave ''): nothing is cut
    assert not cs.state_off([], {"GITHUB_EVENT_NAME": "push", "GITHUB_ACTIONS": "true"})  # a push without the flag is never cut


def test_the_runner_lists_the_change_through_change_base_and_names_a_push_cut_as_such():
    head = SRC.split("# The container the contracts read", 1)[0]
    assert "_cs.run_plan(" in head and "not run for a merge to main that touches none of its inputs" in head


def test_the_change_is_listed_against_changed_from_or_else_change_base_and_only_when_a_cut_needs_it(monkeypatch, tmp_path):
    seen = []

    class Done:
        returncode, stdout = 0, "governance/check_contracts.py\n\nweb/a.ts\n"
    monkeypatch.setattr(cs.subprocess, "run", lambda args, **kw: seen.append((args, kw["cwd"])) or Done())
    pr = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true", "GITHUB_BASE_REF": "main"}
    assert cs.run_paths(["x"], pr, tmp_path) == ["governance/check_contracts.py", "web/a.ts"]
    assert seen[-1] == (["git", "diff", "--name-only", "--no-renames", "origin/main"], str(tmp_path))
    assert cs.run_paths(["x", "--changed-from", "abc"], pr, tmp_path) and seen[-1][0][-1] == "abc"
    assert cs.run_paths(["x"], {}, tmp_path) is None and len(seen) == 2                    # no base: nothing is listed, the change cannot be listed
    Done.returncode = 128
    assert cs.run_paths(["x"], pr, tmp_path) is None                                    # git failed: cannot be listed
    n = len(seen)
    shell = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}            # a base to list against, but not CI: no state cut
    assert cs.run_plan(SRC, ["x"], shell, tmp_path)[0] == cs.plan(SRC, None)[0] == [] and len(seen) == n   # no state cut, no fast tier: not listed


@pytest.mark.parametrize("args, event, changed, runs", [  # (the runner's arguments, the event, the changed files, do the state contracts run)
    ([], "pull_request", ["governance/check_contracts.py"], True),              # the runner itself
    ([], "pull_request", ["governance/flow_year.py", "web/src/App.tsx"], True),   # a module a state section imports
    ([], "pull_request", ["web/src/App.tsx", "docs/product/x.md"], False),       # the front end and documents only: cut
    ([], "pull_request", ["dt/api/app.py"], False),                              # a database contract's input, not a state contract's
    ([], "pull_request", None, True),                                             # the change cannot be listed: they run
    (["--skip-state"], "push", ["docs/decisions/0052.md"], False),                           # a merge that touches none of their inputs
    (["--skip-state"], "push", ["dt/db/client.py"], True),
    ([], "workflow_dispatch", ["docs/x.md"], True),                                          # a manual run runs every contract
])
def test_run_plan_cuts_the_state_contracts_by_the_runners_arguments_and_the_change(monkeypatch, args, event, changed, runs):
    monkeypatch.setattr(cs, "run_paths", lambda argv, env, root=None: changed)
    env = {"GITHUB_EVENT_NAME": event, "GITHUB_ACTIONS": "true", "GITHUB_BASE_REF": "main"}
    skip, _ = cs.run_plan(SRC, ["check_contracts.py"] + args, env)
    assert runs == (not STATE <= set(skip))
    assert skip == cs.plan(SRC, changed, state=cs.state_off(["x"] + args, env), fast=False)[0]


@pytest.mark.parametrize("diff, runs", [(["docs/decisions/0052.md"], False), (["dt/db/client.py"], True)])
def test_a_push_run_with_skip_state_lists_its_merge_against_the_previous_head_and_cuts_by_it(monkeypatch, tmp_path, diff, runs):
    """The runner's own path on a push (#371): run_plan with the runner's arguments lists the change through change_base and git, nothing stubbed but git."""
    before = "5" * 40
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"before": before, "after": "6" * 40}), encoding="utf-8")
    seen = []

    class Done:
        returncode, stdout = 0, "\n".join(diff) + "\n"
    monkeypatch.setattr(cs.subprocess, "run", lambda args, **kw: seen.append(args) or Done())
    env = {"GITHUB_EVENT_NAME": "push", "GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(event)}
    skip, why = cs.run_plan(SRC, ["check_contracts.py", "--skip-state"], env, tmp_path)
    assert seen == [["git", "diff", "--name-only", "--no-renames", before]]
    assert runs == STATE.isdisjoint(skip) and set(skip) <= STATE
    assert cs.run_plan(SRC, ["check_contracts.py"], env, tmp_path)[0] == [] and len(seen) == 1     # the same push without the flag: nothing cut, nothing listed


def test_verify_sets_the_flag_for_the_contracts_it_runs():
    verify = (REPO / "governance" / "verify.py").read_text(encoding="utf-8")
    assert '"PGDT_CONTRACTS_FULL": "1"' in verify


def test_the_marker_the_launcher_tests_split_the_runner_at_exists_so_the_split_cannot_silently_cover_the_whole_file():
    assert SRC.count("# The container the contracts read") == 1


def test_conf_is_narrowed_to_the_gateway_and_the_tally_names_the_skipped():
    assert cs.db_contracts_needed(["conf/gateway/Caddyfile"]) is False
    assert cs.db_contracts_needed(["conf/run/fy2024.yaml"]) is True and cs.db_contracts_needed(["conf/model/v6_5.yaml"]) is True
    assert "skipped by the fast tier: not run" in SRC and "_skipped = sum(1 for n in PASSES" in SRC


def test_a_change_to_the_lock_or_pyproject_runs_the_database_job_and_every_database_contract():
    """Zetrach-Solution/power-grid-dt-history#1858 (91 library updates, the lock alone) had its database job skipped: the lock was listed as a safe place. A library is what every contract computes with."""
    for f in ("requirements_lock.txt", "pyproject.toml", "./requirements_lock.txt"):
        assert cs.db_job_needed([f]) and cs.db_contracts_needed([f]), f
        assert cs.db_job_needed(["docs/decisions/0048.md", "web/src/a.tsx", f]), f
        assert cs.plan(SRC, [f])[0] == [], f                                                   # the fast tier cuts nothing either
    assert {"requirements_lock.txt", "pyproject.toml"} <= cs.DEPENDENCY_FILES
    assert not cs.DEPENDENCY_FILES & cs.SKIP_DB_FILES


# ---------------------------------------------------------------- the closing code: no cut reaches the summary or the exit status
# Until 2026-12-04 the last section (C27) ran to the end of the file. The database tier cuts C27, so it blanked the summary and `sys.exit(1)` with it, and the
# required database check of every pull request reported success while it printed FAIL lines.

def _closing_code():
    """The runner's own closing code: every line after its END_MARKER."""
    return chr(10).join(SRC.split(chr(10))[cs.end_line(SRC):])


def _mini_runner(header_fail=False):
    """A runner with the real closing code: a header like the runner's, C14 (records a failure), C27 (last), the end marker."""
    nl = chr(10)
    return nl.join(["import pathlib as _pl", "import sys", "PASSES, FAILS, TIMES = [], [], []",
                    "def check(name, ok, detail=''):", "    (PASSES.append(name) if ok else FAILS.append((name, detail)))",
                    "FAILS.append(('C0 planted', 'recorded before any section'))" if header_fail else "",
                    "# C14 the ladder", "check('C14 ladder', False, 'a note differs')",
                    "# C27 the count, last", "check('C27 count', True)",
                    "# end of contracts: closing code", _closing_code()])


def _exit_status(src, capsys):
    try:
        exec(compile(src, "check_contracts.py", "exec"), {"__name__": "__main__"})
    except SystemExit as e:
        return e.code, capsys.readouterr().out
    return 0, capsys.readouterr().out


def test_a_cut_of_the_last_section_keeps_the_summary_and_a_failure_exits_1(capsys, monkeypatch):
    monkeypatch.delenv("PGDT_CONTRACT_TIMINGS", raising=False)
    src = _mini_runner()
    rc, out = _exit_status(cs.cut(src, ["C27"], state_ids=["C27"], state_label="not run in this job"), capsys)
    assert rc == 1 and "passed 1 / failed 1" in out and "C14 ladder: a note differs" in out, out


def test_a_cut_of_every_section_still_runs_the_summary_and_exits_1_on_a_recorded_failure(capsys, monkeypatch):
    monkeypatch.delenv("PGDT_CONTRACT_TIMINGS", raising=False)
    src = _mini_runner(header_fail=True)
    every = [cid for cid, _, _ in cs.sections(src)]
    out_src = cs.cut(src, every, state_ids=every, state_label="not run in this job")
    assert out_src.endswith(_closing_code()) and out_src.count(chr(10)) == src.count(chr(10))
    rc, out = _exit_status(out_src, capsys)
    assert rc == 1 and "passed 2 / failed 1" in out and "C0 planted" in out, out
    rc, out = _exit_status(cs.cut(_mini_runner(), every, state_ids=every, state_label="x"), capsys)
    assert rc == 0 and "every contract holds" in out                                         # nothing recorded as failed: the cut alone does not fail a run


def test_every_cut_the_runner_makes_leaves_its_closing_code_whole():
    """The state cut, the fast tier and a cut of every section."""
    end = cs.end_line(SRC)
    assert SRC.count(chr(10) + "# end of contracts") == 1 and max(b for _, _, b in cs.sections(SRC)) == end - 1
    tail = _closing_code()
    assert 'print(f"\\npassed {len(PASSES)} / failed {len(FAILS)}"' in tail and "sys.exit(1)" in tail and "_total = sum(s for _, s in TIMES)" in tail
    cuts = [sorted(cs.STATE_CONTRACTS), cs.plan(SRC, ["web/src/App.tsx"])[0], [cid for cid, _, _ in cs.sections(SRC)]]    # the last: the last section is cut too
    for skip in cuts:
        assert cs.cut(SRC, skip, state_ids=skip, state_label="x").endswith(chr(10) + tail), skip


def test_a_runner_without_one_end_marker_after_its_last_heading_is_refused():
    nl = chr(10)
    for src in (nl.join(["# C1 a", "check('C1', True)", "print('summary')", ""]),                   # no marker: the old shape, where the last section reached the summary
                nl.join(["# C1 a", "# end of contracts", "# C2 b", "check('C2', True)", ""]),     # a heading after the marker
                nl.join(["# C1 a", "# end of contracts", "x = 1", "# end of contracts", ""])):    # two markers
        with pytest.raises(ValueError, match="end of contracts"):
            cs.sections(src)
    assert cs.sections("x = 1" + nl) == []


def test_a_section_the_closing_code_reads_from_is_kept():
    src = chr(10).join(["x = 1", "# C8 a", "v = q('a')", "# C16 b", "check('C16', x)", "# end of contracts", "print(v)", ""])
    assert cs.dependencies(src, cs.sections(src))[cs.END] == {"C8"} and cs.plan(src, ["web/a.ts"])[0] == []


# ---- test impact analysis: tests_needed

def _tree(tmp_path):
    """A small repository: a module chain (a <- b <- c), tests that import it, two that read a module as text, one unrelated."""
    for f, text in {
        "pyproject.toml": '[tool.setuptools.packages.find]\ninclude = ["pkg", "pkg.*"]\n',
        "pkg/__init__.py": "",
        "pkg/a.py": "X = 1\n",
        "pkg/b.py": "from pkg import a\n",
        "pkg/c.py": "import pkg.b\n",
        "pkg/lonely.py": "Y = 1\n",
        "tests/conftest.py": "",
        "tests/unit/test_direct.py": "from pkg import a\n",
        "tests/unit/test_two_hops.py": "import pkg.c\n",
        "tests/unit/test_text.py": 'T = open("pkg/lonely.py").read()\n',
        "tests/unit/test_dotted.py": 'N = "pkg.lonely"\n',
        "tests/unit/test_unrelated.py": "import json\n",
    }.items():
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def test_a_module_change_selects_the_tests_that_reach_it_even_two_hops_away(tmp_path):
    root = _tree(tmp_path)
    assert cs.tests_needed(["pkg/a.py"], root) == ["tests/unit/test_direct.py", "tests/unit/test_two_hops.py"]
    assert cs.tests_needed(["pkg/c.py"], root) == ["tests/unit/test_two_hops.py"]


def test_a_change_named_only_in_a_tests_text_selects_it(tmp_path):
    assert cs.tests_needed(["pkg/lonely.py"], _tree(tmp_path)) == ["tests/unit/test_dotted.py", "tests/unit/test_text.py"]


def test_a_module_of_the_linted_package_selects_the_test_that_runs_import_linter(tmp_path):
    root = _tree(tmp_path)
    (root / "tests" / "unit" / "test_imports.py").write_text('CMD = "lint-imports"\n', encoding="utf-8")
    assert cs.tests_needed(["pkg/lonely.py"], root) == ["tests/unit/test_dotted.py", "tests/unit/test_text.py"]      # no [tool.importlinter]: not selected
    with (root / "pyproject.toml").open("a", encoding="utf-8") as f:
        f.write('[tool.importlinter]\nroot_package = "pkg"\n')
    assert "tests/unit/test_imports.py" in cs.tests_needed(["pkg/lonely.py"], root)
    assert cs.tests_needed(["governance/x.py"], root) == []


def test_every_root_package_in_the_list_form_selects_it_found_through_its_src_folder(tmp_path):
    """`root_packages` as a list, one of them installed from packages/eng/src (`[tool.setuptools.packages.find] where`), as pddt_scenarios is."""
    root = _tree(tmp_path)
    (root / "packages" / "eng" / "src" / "eng").mkdir(parents=True)
    (root / "packages" / "eng" / "src" / "eng" / "core.py").write_text("Z = 1\n", encoding="utf-8")
    (root / "tests" / "unit" / "test_imports.py").write_text('CMD = "lint-imports"\n', encoding="utf-8")
    find = '[tool.setuptools.packages.find]\nwhere = [".", "packages/eng/src"]\ninclude = ["pkg", "pkg.*", "eng", "eng.*"]\n'
    (root / "pyproject.toml").write_text(find + '[tool.importlinter]\nroot_packages = ["pkg"]\n', encoding="utf-8")
    assert cs.tests_needed(["packages/eng/src/eng/core.py"], root) == []                    # not a root package: not selected
    (root / "pyproject.toml").write_text(find + '[tool.importlinter]\nroot_packages = ["pkg", "eng"]\n', encoding="utf-8")
    assert cs.tests_needed(["packages/eng/src/eng/core.py"], root) == ["tests/unit/test_imports.py"]
    assert "tests/unit/test_imports.py" in cs.tests_needed(["pkg/lonely.py"], root)


def test_a_change_to_pipelines_dt_api_or_pyproject_alone_selects_the_import_contracts_test():
    """The persist-engine-seam contract (decision 0034) and the dt.api contracts are checked at pull-request time. sync_canonical.py and
    dt/api/body.py are named nowhere in that test, so their selection comes only from `pipelines` and `dt` being root packages of this
    repository's `[tool.importlinter]`. pyproject.toml may select the whole suite (None), which runs it too."""
    for module in ("pipelines/persist_stage2_fy2024.py", "pipelines/sync_canonical.py", "dt/api/body.py", "pyproject.toml"):
        needed = cs.tests_needed([module], REPO)
        assert (needed is None and module == "pyproject.toml") or "tests/unit/test_import_contracts.py" in (needed or []), (module, needed)


def test_a_front_end_change_selects_the_tests_that_read_what_the_web_image_builds(tmp_path):
    """#2074: a change under web/src is named by no test, but it can break the image's `tsc -p` (#1970): the tests that name the build command check its inputs."""
    root = _tree(tmp_path)
    (root / "tests" / "unit" / "test_image.py").write_text('CMD = "npm run ' + 'build"\n', encoding="utf-8")       # split, so this file does not name it itself
    assert cs.tests_needed(["web/src/a.ts"], root) == cs.tests_needed(["docs/product/copy/x.yml"], root) == ["tests/unit/test_image.py"]
    assert cs.tests_needed(["docs/a.md"], root) == []
    naming = sorted(t.relative_to(REPO).as_posix() for t in (REPO / "tests").rglob("test_*.py") if "npm run " + "build" in t.read_text(encoding="utf-8"))
    assert naming == ["tests/unit/test_web_image.py"]                 # the one file the rule adds to a web/ change (tests_scope on the whole repository takes ~10 s)


def test_a_test_file_that_changed_is_selected_and_a_package_init_reaches_its_importers(tmp_path):
    root = _tree(tmp_path)
    assert cs.tests_needed(["tests/unit/test_unrelated.py"], root) == ["tests/unit/test_unrelated.py"]
    picked = cs.tests_needed(["pkg/__init__.py"], root)       # the package name "pkg" is also in the text of the two tests that name a module of it
    assert {"tests/unit/test_direct.py", "tests/unit/test_two_hops.py"} <= set(picked) and "tests/unit/test_unrelated.py" not in picked


@pytest.mark.parametrize("paths", [
    ["tests/conftest.py"], ["tests/ci_shard.py"], ["tests/unit/fixture.json"], ["tests/unit/conftest.py"],
    ["requirements_lock.txt"], ["pyproject.toml"], [], None])
def test_the_whole_suite_runs_when_the_rule_cannot_tell(tmp_path, paths):
    files, why = cs.tests_scope(paths, _tree(tmp_path))
    assert files is None and why and cs.tests_needed(paths, _tree(tmp_path)) is None


def test_a_file_that_is_not_python_selects_the_tests_that_name_it_not_the_whole_suite(tmp_path):
    """2026-12-09: 22 of the last 25 merges ran all 322 test files because a RUNBOOK or workflow line was in the diff. Now such a file selects the tests that name it."""
    root = _tree(tmp_path)
    (root / "tests" / "unit" / "test_reads_config.py").write_text('import pathlib\nP = pathlib.Path("config") / "x.yml"\n', encoding="utf-8")
    (root / "tests" / "unit" / "test_globs_workflows.py").write_text('import pathlib\nW = sorted(pathlib.Path(".github", "workflows").glob("*.yml"))\n', encoding="utf-8")
    assert cs.tests_needed(["config/x.yml"], root) == ["tests/unit/test_reads_config.py"]
    assert cs.tests_needed([".github/workflows/gates.yml"], root) == ["tests/unit/test_globs_workflows.py"]
    assert cs.tests_needed(["RUNBOOK.md"], root) == []                                            # named by no test: nothing to run for it
    assert cs.tests_needed(["pkg/a.py", "docs/a.md"], root) == ["tests/unit/test_direct.py", "tests/unit/test_two_hops.py"]


def test_an_unreadable_module_means_the_whole_suite(tmp_path):
    root = _tree(tmp_path)
    (root / "pkg" / "b.py").write_text("def (:\n", encoding="utf-8")
    assert cs.tests_needed(["pkg/a.py"], root) is None


def test_every_dependency_file_is_the_whole_suite():
    assert cs.DEPENDENCY_FILES and all(cs.tests_needed([f]) is None for f in cs.DEPENDENCY_FILES)
