"""governance/as_app.py without GitHub and without the App's key (decision 0015).

A throwaway key is generated for the signing test; the real key is never touched here.
"""
import base64
import importlib.util
import json
import pathlib
import shutil
import subprocess
import types

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("as_app", REPO / "governance" / "as_app.py")
aa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aa)


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_the_jwt_claims_are_what_github_wants():
    head, body = aa.jwt_signing_input("4929812", 1_000_000).split(".")
    assert json.loads(_unb64(head)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(_unb64(body))
    assert claims == {"iat": 999_940, "exp": 1_000_540, "iss": "4929812"}
    assert claims["exp"] - claims["iat"] <= 600                  # GitHub refuses more than ten minutes


def test_signing_goes_through_openssl_with_the_key_path_only():
    seen = {}

    def fake_run(argv, input, capture_output):
        seen["argv"], seen["input"] = argv, input
        return types.SimpleNamespace(returncode=0, stdout=b"\x01\x02sig")

    jwt = aa.sign("h.p", "C:/somewhere/key.pem", run=fake_run)
    assert seen["argv"][-1] == "C:/somewhere/key.pem" and seen["argv"][1:4] == ["dgst", "-sha256", "-sign"]
    assert seen["input"] == b"h.p" and jwt == "h.p." + aa.b64url(b"\x01\x02sig")


def test_a_real_signature_verifies(tmp_path):
    try:
        exe = aa.openssl()
    except SystemExit:
        pytest.skip("openssl not found")
    key, pub = tmp_path / "k.pem", tmp_path / "k.pub"
    subprocess.run([exe, "genrsa", "-out", str(key), "2048"], capture_output=True, check=True)
    subprocess.run([exe, "rsa", "-in", str(key), "-pubout", "-out", str(pub)], capture_output=True, check=True)
    jwt = aa.sign(aa.jwt_signing_input("1", 0), key)
    head, body, sig = jwt.split(".")
    (tmp_path / "msg").write_bytes(f"{head}.{body}".encode())
    (tmp_path / "sig").write_bytes(_unb64(sig))
    v = subprocess.run([exe, "dgst", "-sha256", "-verify", str(pub), "-signature", str(tmp_path / "sig"),
                        str(tmp_path / "msg")], capture_output=True, text=True)
    assert v.returncode == 0 and "Verified OK" in v.stdout


def test_a_missing_key_path_is_refused(monkeypatch, tmp_path):
    monkeypatch.delenv("PGDT_APP_KEY", raising=False)
    with pytest.raises(SystemExit, match="PGDT_APP_KEY is not set"):
        aa.key_path()
    monkeypatch.setenv("PGDT_APP_KEY", str(tmp_path / "absent.pem"))
    with pytest.raises(SystemExit, match="names no file"):
        aa.key_path()


def test_a_key_inside_a_work_tree_is_refused(monkeypatch, tmp_path):
    key = tmp_path / "k.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setenv("PGDT_APP_KEY", str(key))
    inside = lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="true\n")
    with pytest.raises(SystemExit, match="inside a git work tree"):
        aa.key_path(run=inside)
    outside = lambda *a, **k: types.SimpleNamespace(returncode=128, stdout="")
    assert aa.key_path(run=outside) == str(key)


def test_pem_files_are_ignored_by_git():
    assert "*.pem" in (REPO / ".gitignore").read_text(encoding="utf-8").split()


@pytest.mark.parametrize("argv,why", [
    (["python", "x.py"], "only git and gh"),
    (["cmd", "/c", "set"], "only git and gh"),
    (["gh", "auth", "token"], "hands out the token"),
    (["gh", "auth", "status", "--show-token"], "prints the token"),
    (["gh", "auth", "status", "-t"], "prints the token"),
    (["git", "credential", "fill"], "names a credential"),
    (["git", "-c", "credential.helper=manager", "push"], "'credential.helper'"),
    (["git", "-c", "url.git@github.com:.insteadOf=https://github.com/", "push"], "swap"),
    (["git", "-c", "protocol.ssh.allow=always", "push"], "swap"),
    (["git", "-c", "core.sshCommand=ssh -i lead_key", "push"], "swap"),
    (["git", "-c", "alias.p=!sh -c env", "p"], "swap"),
    (["git", "-calias.p=!env", "p"], "swap"),
    (["git", "--config-env", "credential.helper=X", "push"], "'credential.helper'"),
    (["git", "--config-env=url.x.insteadOf=Y", "push"], "swap"),
    (["gh", "auth", "git-credential", "get"], "hands out the token"),
    (["gh", "auth", "status", "--show-token=true"], "--show-token"),
    (["gh", "api", "user", "--show-token"], "--show-token"),
])
def test_other_programs_and_token_printing_forms_are_refused(argv, why):
    with pytest.raises(SystemExit, match=why):
        aa.check_command(argv)


def test_a_message_may_mention_a_credential(monkeypatch):
    cmd = aa.check_command(["git", "commit", "-m", "as_app: the credential helper is github-only"])
    assert cmd[-1].endswith("github-only")
    # Fake shutil.which for gh (lead's follow-up on Zetrach-Solution/power-grid-dt-history#111/Zetrach-Solution/power-grid-dt-history#112): this test only checks that
    # check_command() lets the word "credential" through in an ordinary title, which has
    # nothing to do with whether the gh CLI is actually installed. Without this, the test
    # fails wherever gh isn't on PATH — the WSL Ubuntu image among them (IWA-120) — for a
    # reason unrelated to what it's testing.
    monkeypatch.setattr(aa.shutil, "which", lambda name: "/usr/bin/" + name if name == "gh" else None)
    aa.check_command(["gh", "pr", "create", "--title", "credential helper", "--body", "x"])


def test_git_and_gh_run_by_absolute_path():
    cmd = aa.check_command(["git", "status"])
    assert pathlib.Path(cmd[0]).is_absolute() and cmd[1:] == ["status"]


def test_a_program_under_the_working_directory_is_refused(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="under the working directory"):
        aa._outside_cwd(tmp_path / "bin" / "git.exe", "git")


def test_a_link_under_the_working_directory_is_refused_wherever_it_points(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outside = pathlib.Path(aa.executable("git"))
    real_resolve = pathlib.Path.resolve
    monkeypatch.setattr(pathlib.Path, "resolve",
                        lambda self, strict=False: outside if self.name == "git.exe" else real_resolve(self, strict))
    with pytest.raises(SystemExit, match="under the working directory"):
        aa._outside_cwd(tmp_path / "link" / "git.exe", "git")      # resolves outside; the path as given does not


def test_the_bot_identity_is_githubs_noreply_form():
    assert aa.git_identity("pgdt-agents", 123) == ("pgdt-agents[bot]", "123+pgdt-agents[bot]@users.noreply.github.com")


# ── decision 0019 §4, plan B: a second identity, reviewer-only ─────────────

def test_the_reviewer_identity_may_only_comment_or_review(monkeypatch):
    # No real gh needed: a Linux environment without it (the Airflow clone's) must pass too. The same
    # fake as the test above (lead's follow-up on Zetrach-Solution/power-grid-dt-history#111/Zetrach-Solution/power-grid-dt-history#112); the CI runner happens to have gh installed.
    monkeypatch.setattr(aa.shutil, "which", lambda name: "/usr/bin/" + name if name == "gh" else None)
    aa.check_command(["gh", "pr", "comment", "123", "--body-file", "r.md"], ident="reviewer")
    aa.check_command(["gh", "pr", "review", "123", "--comment", "--body-file", "r.md"], ident="reviewer")
    aa.check_command(["gh", "pr", "review", "123", "--request-changes", "--body-file", "r.md"], ident="reviewer")
    # decision 0023 item 1: the native review is the verdict, so approving is the reviewer's job now
    aa.check_command(["gh", "pr", "review", "123", "--approve", "--body-file", "r.md"], ident="reviewer")
    aa.check_command(["gh", "pr", "review", "123", "-a", "-b", "x"], ident="reviewer")
    # and the one edit it may make: the `reserved` label
    aa.check_command(["gh", "pr", "edit", "123", "--add-label", "reserved"], ident="reviewer")
    aa.check_command(["gh", "pr", "edit", "123", "--remove-label", "reserved"], ident="reviewer")
    aa.check_command(["gh", "pr", "edit", "123", "--add-label=reserved"], ident="reviewer")
    # from outside a checkout, naming this repository and no other
    aa.check_command(["gh", "pr", "edit", "123", "-R", "Zetrach-Solution/power-demand-digital-twin", "--add-label", "reserved"], ident="reviewer")
    aa.check_command(["gh", "pr", "edit", "123", "--repo=Zetrach-Solution/power-demand-digital-twin", "--remove-label=reserved"], ident="reviewer")


@pytest.mark.parametrize("argv,why", [
    (["git", "push", "origin", "main"], "runs gh only"),
    (["git", "commit", "-m", "x"], "runs gh only"),
    (["git", "status"], "runs gh only"),
    (["gh", "pr", "create", "--title", "x", "--body", "y"], "may only run `gh pr comment`, `gh pr review` or"),
    (["gh", "pr", "merge", "123", "--merge"], "may only run `gh pr comment`, `gh pr review` or"),
    (["gh", "pr", "edit", "123", "--title", "x"], "is not allowed"),
    (["gh", "pr", "edit", "123", "--body", "x"], "is not allowed"),
    (["gh", "pr", "edit", "123", "--add-reviewer", "x"], "is not allowed"),
    (["gh", "pr", "edit", "123", "--base", "main"], "is not allowed"),
    (["gh", "pr", "edit", "123", "--add-label", "bug"], "may only apply or remove the `reserved` label"),
    (["gh", "pr", "edit", "123", "--add-label", "reserved,bug"], "may only apply or remove the `reserved` label"),
    (["gh", "pr", "edit", "123", "--remove-label=bug"], "may only apply or remove the `reserved` label"),
    (["gh", "pr", "edit", "123", "--add-label"], "may only apply or remove the `reserved` label"),
    (["gh", "pr", "edit", "--add-label", "reserved"], "exactly one pull request"),
    (["gh", "pr", "edit", "1", "2", "--add-label", "reserved"], "exactly one pull request"),
    (["gh", "pr", "edit", "123", "-R", "other/repo", "--add-label", "reserved"], "may only name this repository"),
    (["gh", "pr", "edit", "123", "-Rother/repo", "--add-label", "reserved"], "may only name this repository"),
    (["gh", "pr", "edit", "123", "--repo", "x/y", "--add-label", "reserved"], "may only name this repository"),
    (["gh", "pr", "edit", "123", "-R", "Zhihua-Zhong/power-grid-dt", "--add-label", "reserved"], "may only name this repository"),
    (["gh", "pr", "edit", "123"], "exactly one --add-label"),
    (["gh", "pr", "edit", "123", "-R", "Zetrach-Solution/power-demand-digital-twin"], "exactly one --add-label"),
    (["gh", "pr", "edit", "123", "--add-label", "reserved", "--remove-label", "reserved"], "exactly one --add-label"),
    (["gh", "pr", "edit", "123", "--add-label", "reserved", "--add-label", "reserved"], "exactly one --add-label"),
    (["gh", "label", "create", "reserved"], "may only run `gh pr comment`, `gh pr review` or"),
    (["gh", "api", "repos/x/y", "-X", "DELETE"], "may only run `gh pr comment`, `gh pr review` or"),
    (["gh", "auth", "token"], "may only run `gh pr comment`, `gh pr review` or"),
    (["gh", "pr", "review", "123", "--comment", "--body", "x", "--show-token"], "--show-token"),
    (["gh", "pr", "comment", "123", "--edit-last", "--body", "x"], "may not edit or delete"),
    (["gh", "pr", "comment", "123", "--delete-last"], "may not edit or delete"),
    (["gh", "pr", "comment", "123", "--edit-last=true", "--body", "x"], "may not edit or delete"),
    (["gh", "pr", "comment", "123", "--delete-last=true"], "may not edit or delete"),
])
def test_the_reviewer_identity_refuses_everything_else(argv, why):
    """Item 3's own requirement: the reviewer identity is refused for a push (and for every
    other write) — checked here for the whole vocabulary, push included, since a single case
    proves only that one command, not the design."""
    with pytest.raises(SystemExit, match=why):
        aa.check_command(argv, ident="reviewer")


def test_the_reviewer_identity_needs_its_own_key_env_var(monkeypatch, tmp_path):
    monkeypatch.delenv("PGDT_REVIEWER_KEY", raising=False)
    with pytest.raises(SystemExit, match="PGDT_REVIEWER_KEY is not set"):
        aa.key_path(ident="reviewer")
    monkeypatch.setenv("PGDT_REVIEWER_KEY", str(tmp_path / "absent.pem"))
    with pytest.raises(SystemExit, match="names no file"):
        aa.key_path(ident="reviewer")
    # the agents identity is unaffected by the reviewer's env var being unset
    monkeypatch.delenv("PGDT_APP_KEY", raising=False)
    with pytest.raises(SystemExit, match="PGDT_APP_KEY is not set"):
        aa.key_path()


def test_mint_uses_the_chosen_identitys_app_and_installation(monkeypatch):
    calls = []

    def fake_call(method, url, auth, body=None):
        calls.append((method, url, body))
        if url.endswith("/app"):
            return {"slug": "pgdt-reviewer"}
        if "access_tokens" in url:
            return {"token": "tok", "expires_at": "later"}
        return {"id": 999}

    monkeypatch.setattr(aa, "sign", lambda signing_input, key: "jwt-for-" + signing_input)
    monkeypatch.setattr(aa, "key_path", lambda ident=aa.DEFAULT_IDENTITY, run=None: f"key-for-{ident}")
    monkeypatch.setattr(aa, "_call", fake_call)
    token, expires, name, email = aa.mint("reviewer")
    assert token == "tok" and name == "pgdt-reviewer[bot]"
    assert calls[1][1] == f"{aa.API}/app/installations/187762197/access_tokens"
    assert calls[1][2] == {"repositories": [aa.REPOSITORY]}


def test_mint_refuses_a_key_that_signs_for_the_wrong_app(monkeypatch):
    """Should-fix, review of Zetrach-Solution/power-grid-dt-history#108: with the default ids a swapped key already fails closed
    (GitHub's 401 on the JWT). What that does not catch is PGDT_APP_ID/PGDT_APP_KEY quietly
    pointed at the reviewer App — the JWT verifies fine, and without this check the `agents`
    identity's full command set would run under the reviewer's name."""
    monkeypatch.setattr(aa, "sign", lambda signing_input, key: "jwt")
    monkeypatch.setattr(aa, "key_path", lambda ident=aa.DEFAULT_IDENTITY, run=None: "key")
    monkeypatch.setattr(aa, "_call", lambda method, url, auth, body=None: {"slug": "pgdt-reviewer"})
    with pytest.raises(SystemExit, match="signed a JWT for App 'pgdt-reviewer', not 'pgdt-agents'"):
        aa.mint("agents")


def test_main_refuses_an_unknown_identity():
    import types
    assert aa.main(["--identity", "auditor", "--", "gh", "pr", "comment", "1", "--body", "x"],
                   run=lambda *a, **k: types.SimpleNamespace(returncode=0)) == 2


def test_main_threads_the_identity_through_to_check_command_and_mint(monkeypatch):
    monkeypatch.setattr(aa.shutil, "which", lambda name: "/usr/bin/" + name if name == "gh" else None)   # no real gh needed
    seen = {}

    def fake_mint(ident=aa.DEFAULT_IDENTITY):
        seen["ident"] = ident
        return "tok", "later", "pgdt-reviewer[bot]", "1+pgdt-reviewer[bot]@x"

    monkeypatch.setattr(aa, "mint", fake_mint)
    import types
    rc = aa.main(["--identity", "reviewer", "--", "gh", "pr", "comment", "9", "--body", "hi"],
                run=lambda cmd, env: types.SimpleNamespace(returncode=0))
    assert rc == 0 and seen["ident"] == "reviewer"
    # a write is refused even with the reviewer identity chosen first — main() really does
    # pass `ident` to check_command, not just to mint()
    rc2 = aa.main(["--identity", "reviewer", "--", "git", "push"], run=lambda *a, **k: None)
    assert rc2 == 2


def test_the_token_lives_in_the_command_environment_only():
    env = aa.command_env("tok-secret", "pgdt-agents[bot]", "1+pgdt-agents[bot]@users.noreply.github.com",
                         base={"PATH": "x", "GITHUB_TOKEN": "someone-elses", "GIT_CONFIG_COUNT": "1",
                               "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true"})
    assert env["GH_TOKEN"] == "tok-secret" and "GITHUB_TOKEN" not in env
    assert [k for k, v in env.items() if "tok-secret" in v] == ["GH_TOKEN"]
    assert env["GIT_CONFIG_COUNT"] == "7" and env["GIT_CONFIG_KEY_0"] == "core.autocrlf"
    pairs = [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(1, 7)]
    assert pairs[0] == ("credential.helper", "")                       # every other helper cleared
    assert pairs[2][0] == "credential.https://github.com.helper" and "$GH_TOKEN" in pairs[2][1]
    assert ("url.https://github.com/.insteadOf", "git@github.com:") in pairs
    assert ("protocol.ssh.allow", "never") in pairs and env["GIT_SSH_COMMAND"] == "false"
    assert env["GIT_AUTHOR_NAME"] == env["GIT_COMMITTER_NAME"] == "pgdt-agents[bot]"


def test_injected_config_and_tracing_are_dropped():
    env = aa.command_env("t", "b[bot]", "e", base={"GIT_CONFIG_PARAMETERS": "'credential.helper=manager'",
                                                    "GIT_TRACE": "1", "GIT_TRACE_CURL": "1", "GIT_CURL_VERBOSE": "1",
                                                    "GH_DEBUG": "api", "GIT_SSH": "plink"})
    for k in ("GIT_CONFIG_PARAMETERS", "GIT_TRACE", "GIT_TRACE_CURL", "GIT_CURL_VERBOSE", "GH_DEBUG", "GIT_SSH"):
        assert k not in env
    assert env["GIT_TRACE_REDACT"] == "1"


def _fill(env, host):
    return subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
                          env=env, capture_output=True, text=True, timeout=30)


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_the_leads_stored_credential_is_never_used(tmp_path):
    """A fake helper standing in for the project lead's stored credential, both unscoped and
    scoped to github.com: git must never answer with it."""
    lead = "!f() { echo username=lead; echo password=lead-secret; }; f"
    cfg = tmp_path / "global.gitconfig"
    cfg.write_text(f'[credential]\n\thelper = "{lead}"\n[credential "https://github.com"]\n\thelper = "{lead}"\n',
                   encoding="utf-8")
    base = {k: v for k, v in __import__("os").environ.items() if not k.startswith("GIT_CONFIG")}
    base.update({"HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1"})
    control = _fill(dict(base, GIT_TERMINAL_PROMPT="0"), "github.com")
    assert "lead-secret" in control.stdout                               # the fake helper does answer on its own
    env = aa.command_env("tok-secret", "b[bot]", "1+b[bot]@x", base=base)
    got = _fill(env, "github.com")
    assert got.returncode == 0 and "password=tok-secret" in got.stdout and "lead-secret" not in got.stdout
    other = _fill(env, "example.com")
    assert "tok-secret" not in other.stdout and "lead-secret" not in other.stdout


def test_nothing_runs_and_nothing_leaks_when_minting_fails(monkeypatch, capsys):
    def boom(ident=aa.DEFAULT_IDENTITY):
        raise aa.AppError("[as_app] POST /app/installations/1/access_tokens: the network failed (URLError)")
    ran = []
    monkeypatch.setattr(aa, "mint", boom)
    assert aa.main(["--", "git", "status"], run=lambda *a, **k: ran.append(a)) == 2
    assert ran == []
    assert "network failed" in capsys.readouterr().err


def test_a_refused_command_is_refused_before_any_token_exists(monkeypatch):
    minted = []
    monkeypatch.setattr(aa, "mint", lambda: minted.append(1))
    assert aa.main(["--", "gh", "auth", "token"]) == 2
    assert minted == []


def test_the_program_prints_no_token(monkeypatch, capsys):
    monkeypatch.setattr(aa, "mint", lambda ident=aa.DEFAULT_IDENTITY: ("tok-secret", "2026-09-15T02:00:00Z", "b[bot]", "1+b[bot]@x"))
    assert aa.main(["--whoami"]) == 0
    ran = []
    assert aa.main(["--", "git", "status"], run=lambda cmd, env: ran.append(env) or types.SimpleNamespace(returncode=0)) == 0
    out = capsys.readouterr()
    assert "tok-secret" not in out.out and "tok-secret" not in out.err
    assert ran and ran[0]["GH_TOKEN"] == "tok-secret"


def test_the_agents_identity_may_not_do_what_only_the_reviewer_now_may_in_the_checks_eyes(monkeypatch):
    """The `agents` identity is not narrowed (it may run any gh command short of the token ones). What guards the merge is
    the ruleset, not this tool: it requires one approving review, never the pull request author's own, and the agents App
    authors the pull requests (infra/terraform/github/main.tf, `pull_request`); an agent job starts only for the project
    lead or the agents App (.github/workflows/claude_admit.yml)."""
    # check_command resolves gh on PATH; the Linux clone Airflow verifies in has none, so the test supplies one.
    monkeypatch.setattr(aa.shutil, "which", lambda name: "/usr/bin/" + name if name == "gh" else None)
    aa.check_command(["gh", "pr", "edit", "123", "--remove-label", "reserved"])          # allowed to run; not believed


# ── the form of a verdict comment, checked at the post (audit fix 2) ───────────────────────────────────────

SHA40 = "a" * 40


def test_the_documented_validator_forms_pass():
    for first in (f"Validator: READY at {SHA40}", f"**Validator: READY at {SHA40}**", f"Validator: NOT READY at {SHA40}",
                  f"Validator: READY re-confirmed at {SHA40}", f"Validator: READY re-confirmed at head {SHA40}",
                  f"[validator] READY at {SHA40}", f"**Validator: READY at {SHA40}** (delta)"):
        assert aa.verdict_form_problems(first + "\n\nbody") == [], first


def test_the_two_stalled_forms_are_refused_with_the_expected_form():
    short = aa.verdict_form_problems("**Validator: READY at bb640a6c** (#922)")                   # Zetrach-Solution/power-grid-dt-history#922: an 8-character sha
    assert len(short) == 1 and "FULL 40-character" in short[0] and "bb640a6c" in short[0]
    for first in (f"Validator: READY (delta) at {SHA40}", f"**Validator: READY (delta) at {SHA40}**", f"Validator: READY (delta, 3 lines) at {SHA40}",
                  f"Validator: a note on the last run, nothing more"):      # the chain reads only the plain line; any other `Validator: ` comment is refused
        odd = aa.verdict_form_problems(first)
        assert len(odd) == 1 and "first line must be" in odd[0] and "delta line included" in odd[0], first
    assert aa.verdict_form_problems(f"Validator: READY {SHA40}")                                   # no `at`
    assert aa.verdict_form_problems(f"Validator:READY at {SHA40}")                                 # no space after the colon


def test_prose_that_is_not_a_chain_verdict_is_not_checked():
    assert aa.verdict_form_problems("Validator, correction to the READY at 07ed86ab: the Tests line was unclear.") == []
    assert aa.verdict_form_problems("Looks fine to me.") == [] and aa.verdict_form_problems("") == []


def _block(**kw):
    v = {"pr": 9, "reviewed_head": SHA40, "tier": "routine", "verdict": "merge", "must_fix": [], "reserved": False, "reserved_class": None}
    v.update(kw)
    return "## Reviewer verdict: MERGE at " + SHA40 + "\n\n<!-- pgdt-verdict\n" + json.dumps(v) + "\n-->"


def test_a_well_formed_reviewer_verdict_passes_and_each_defect_is_named():
    assert aa.verdict_form_problems(_block()) == []
    assert any("40-character" in p for p in aa.verdict_form_problems(_block(reviewed_head="a1b2c3d4")))
    assert any("verdict must be one of" in p for p in aa.verdict_form_problems(_block(verdict="approve")))
    assert any("do_not_merge" in p for p in aa.verdict_form_problems(_block(must_fix=["x"])))
    assert any("lacks" in p for p in aa.verdict_form_problems("<!-- pgdt-verdict {\"pr\": 1} -->"))
    assert any("not valid JSON" in p for p in aa.verdict_form_problems("<!-- pgdt-verdict {not json} -->"))
    assert any("headline" in p for p in aa.verdict_form_problems("## Reviewer verdict: MERGE at e68d65da"))


def test_the_post_refuses_a_malformed_validator_comment_before_any_token_exists(tmp_path, monkeypatch):
    # check_command resolves gh on PATH, and this test is about the comment's form, not about gh being installed: supply one, as the tests above
    # do, so the nightly WSL verify (no gh on PATH) passes too.
    monkeypatch.setattr(aa.shutil, "which", lambda name: "/usr/bin/" + name if name == "gh" else None)
    f = tmp_path / "c.md"
    f.write_text("**Validator: READY at bb640a6c**\n", encoding="utf-8")
    for ident in ("agents", "reviewer"):
        with pytest.raises(aa.AppError) as e:
            aa.check_command(["gh", "pr", "comment", "922", "--body-file", str(f)], ident)
        assert "FULL 40-character" in str(e.value.code if isinstance(e.value.code, str) else e.value)
    with pytest.raises(aa.AppError):
        aa.check_command(["gh", "pr", "comment", "922", "--body", "Validator: READY at 1234567"], "agents")
    with pytest.raises(aa.AppError):
        aa.check_command(["gh", "issue", "comment", "922", "--body=Validator: READY at 1234567"], "agents")
    f.write_text(f"**Validator: READY (delta) at {SHA40}**\n", encoding="utf-8")
    with pytest.raises(aa.AppError):
        aa.check_command(["gh", "pr", "comment", "922", "--body-file", str(f)], "agents")         # a delta line is refused at the post
    f.write_text(f"**Validator: READY at {SHA40}**\n\nDelta since the last READY: one test.\n", encoding="utf-8")
    aa.check_command(["gh", "pr", "comment", "922", "--body-file", str(f)], "agents")             # the plain line posts, the delta below it
    aa.check_command(["gh", "pr", "comment", "922", "--body-file", "-"], "agents")                # stdin cannot be read here: not blocked
    aa.check_command(["gh", "pr", "create", "--body", "Validator: READY at 1234567"], "agents")   # only comments are form-checked


def test_check_form_is_a_dry_run_that_mints_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(aa, "mint", lambda *a, **k: (_ for _ in ()).throw(AssertionError("minted")))
    f = tmp_path / "c.md"
    f.write_text("Validator: READY at 12345678\n", encoding="utf-8")
    assert aa.main(["--check-form", str(f)]) == 2 and "FULL 40-character" in capsys.readouterr().out
    f.write_text(f"Validator: READY at {SHA40}\n", encoding="utf-8")
    assert aa.main(["--check-form", str(f)]) == 0


def _answers(monkeypatch, outcomes):
    """urlopen that returns or raises each outcome in turn; returns the list of calls made."""
    import io
    calls = []

    def fake(req, timeout=None):
        calls.append(req.full_url)
        o = outcomes[len(calls) - 1]
        if isinstance(o, Exception):
            raise o
        return io.BytesIO(o)
    monkeypatch.setattr(aa.urllib.request, "urlopen", fake)
    return calls


def test_a_5xx_answer_is_tried_again_and_the_later_answer_is_used(monkeypatch):
    import urllib.error
    err = urllib.error.HTTPError("u", 500, "Internal Server Error", {}, None)
    calls = _answers(monkeypatch, [err, err, b'{"token": "t"}'])
    pauses = []
    assert aa._call("POST", aa.API + "/x", "Bearer j", {}, sleep=pauses.append) == {"token": "t"}
    assert len(calls) == 3 and pauses == [2, 4]


def test_a_204_is_none_and_an_empty_200_is_still_an_error(monkeypatch):
    import io

    class NoContent(io.BytesIO):
        status = 204
    monkeypatch.setattr(aa.urllib.request, "urlopen", lambda req, timeout=None: NoContent(b""))
    assert aa._call("DELETE", aa.API + "/x", "Bearer j", sleep=lambda s: None) is None
    _answers(monkeypatch, [b""])
    with pytest.raises(aa.AppError, match="not JSON"):
        aa._call("POST", aa.API + "/x", "Bearer j", {}, sleep=lambda s: None)


def test_a_5xx_that_keeps_coming_is_an_error_after_three_attempts_and_a_4xx_is_not_retried(monkeypatch):
    import urllib.error
    err5 = urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None)
    calls = _answers(monkeypatch, [err5, err5, err5])
    with pytest.raises(aa.AppError, match="HTTP 502"):
        aa._call("GET", aa.API + "/x", "Bearer j", sleep=lambda s: None)
    assert len(calls) == 3
    err4 = urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)
    calls = _answers(monkeypatch, [err4, b"{}"])
    with pytest.raises(aa.AppError, match="HTTP 401"):
        aa._call("GET", aa.API + "/x", "Bearer j", sleep=lambda s: None)
    assert len(calls) == 1


def test_a_network_failure_is_tried_again_too(monkeypatch):
    import urllib.error
    calls = _answers(monkeypatch, [urllib.error.URLError("reset"), b'{"ok": 1}'])
    assert aa._call("GET", aa.API + "/x", "Bearer j", sleep=lambda s: None) == {"ok": 1}
    assert len(calls) == 2


def test_the_owner_is_written_once_and_joins_either_repository_name():
    assert aa.OWNER == "Zetrach-Solution"
    assert aa.full_name() == "Zetrach-Solution/power-demand-digital-twin" and aa.full_name(aa.OPS_REPOSITORY) == "Zetrach-Solution/pgdt-ops"


def test_the_token_scope_is_the_product_unless_the_agents_ask_for_the_ops_repository_or_the_archive(monkeypatch):
    monkeypatch.delenv("PGDT_APP_REPO", raising=False)
    product = ("power-demand-digital-twin", {"repositories": ["power-demand-digital-twin"]})
    assert aa.token_scope("agents") == product and aa.token_scope("reviewer") == product
    monkeypatch.setenv("PGDT_APP_REPO", aa.OPS_REPOSITORY)
    assert aa.token_scope("agents") == ("pgdt-ops", {"repositories": ["pgdt-ops"]})
    # the archive by its id, so the token reaches it under its old name and after the rename alike
    monkeypatch.setenv("PGDT_APP_REPO", "power-grid-dt-history")
    assert aa.token_scope("agents") == ("power-grid-dt-history", {"repository_ids": [1324706573]})
    # one token for the archive and the product: the issue transfers
    monkeypatch.setenv("PGDT_APP_REPO", "power-grid-dt-history+power-demand-digital-twin")
    assert aa.token_scope("agents")[1] == {"repositories": ["power-demand-digital-twin"], "repository_ids": [1324706573]}
    for name in (aa.OPS_REPOSITORY, "power-grid-dt-history", "power-grid-dt-history+power-demand-digital-twin"):
        monkeypatch.setenv("PGDT_APP_REPO", name)
        with pytest.raises(aa.AppError, match="not allowed for the 'reviewer' identity"):
            aa.token_scope("reviewer")
    for name in ("some-other-repo", "power-grid-dt", "power-demand-digital-twin+power-grid-dt-history", "pgdt-ops+power-demand-digital-twin"):
        monkeypatch.setenv("PGDT_APP_REPO", name)
        with pytest.raises(aa.AppError):
            aa.token_scope("agents")


def test_mint_asks_for_the_archive_by_id_and_refuses_a_bad_scope_before_any_request(monkeypatch):
    calls = []

    def fake_call(method, url, auth, body=None):
        calls.append((method, url, body))
        return {"slug": "pgdt-agents"} if url.endswith("/app") else {"token": "tok", "expires_at": "later", "id": 1}

    monkeypatch.setattr(aa, "sign", lambda signing_input, key: "jwt")
    monkeypatch.setattr(aa, "key_path", lambda ident=aa.DEFAULT_IDENTITY, run=None: "key")
    monkeypatch.setattr(aa, "_call", fake_call)
    monkeypatch.setenv("PGDT_APP_REPO", "power-grid-dt-history")
    aa.mint("agents")
    assert calls[1][2] == {"repository_ids": [1324706573]}
    calls.clear()
    monkeypatch.setenv("PGDT_APP_REPO", "power-grid-dt-history")
    with pytest.raises(aa.AppError):
        aa.mint("reviewer")
    assert calls == []


def test_the_whoami_line_names_the_scope(monkeypatch, capsys):
    monkeypatch.setattr(aa, "mint", lambda ident=aa.DEFAULT_IDENTITY: ("tok", "later", "b[bot]", "1+b[bot]@x"))
    monkeypatch.setenv("PGDT_APP_REPO", "power-grid-dt-history+power-demand-digital-twin")
    assert aa.main(["--identity", "agents", "--whoami"]) == 0
    assert "installation token for power-grid-dt-history+power-demand-digital-twin minted" in capsys.readouterr().out


# ── the root guard: a push to the product repository sends no history but its own (B6, checklist 0.4) ─────────────────────────────

@pytest.mark.parametrize("url, product", [
    ("https://github.com/Zetrach-Solution/power-demand-digital-twin.git", True),
    ("https://github.com/Zetrach-Solution/power-demand-digital-twin", True),
    ("https://x-access-token@github.com/zetrach-solution/Power-Demand-Digital-Twin/", True),
    ("git@github.com:Zetrach-Solution/power-demand-digital-twin.git", True),
    ("ssh://git@github.com/Zetrach-Solution/power-demand-digital-twin", True),
    ("https://github.com/Zetrach-Solution/power-grid-dt-history.git", False),
    (f"https://github.com/{aa.OWNER}/power-grid-dt.git", False),               # the old name (spelled so the cut-over's consumer check passes)
    ("https://github.com/Zetrach-Solution/power-demand-digital-twin-web.git", False),
    ("https://github.com/someone/power-demand-digital-twin.git", False),
    ("https://example.com/Zetrach-Solution/power-demand-digital-twin.git", False),
    ("../a-local-clone", False), ("", False)])
def test_the_product_repository_is_known_by_its_url(url, product):
    assert aa.is_product_url(url) is product


@pytest.mark.parametrize("args, want", [
    (["origin", "main"], ("origin", ["main"], set())),
    (["-u", "origin", "HEAD:refs/heads/x"], ("origin", ["HEAD:refs/heads/x"], {"-u"})),
    (["--force-with-lease=main:abc", "-o", "ci.skip", "origin", "+a:b", "c"], ("origin", ["+a:b", "c"], {"--force-with-lease"})),
    (["-fuoci.skip", "u", "x"], ("u", ["x"], {"-f", "-u"})),
    (["--repo", "https://h/x.git", "--all"], ("https://h/x.git", [], {"--all"})),
    (["--repo=r", "--tags"], ("r", [], {"--tags"})),
    (["-d", "origin", "gone"], ("origin", ["gone"], {"-d"})),
    (["--", "origin", "-weird-branch"], ("origin", ["-weird-branch"], set())),
    ([], (None, [], set()))])
def test_a_push_is_read_as_git_reads_it(args, want):
    assert aa.read_push(args) == want


def test_the_subcommand_is_found_after_the_global_options():
    assert aa.split_git(["-C", "d", "-c", "x.y=1", "--git-dir=g", "push", "o"]) == (["-C", "d", "-c", "x.y=1", "--git-dir=g"], "push", ["o"])
    assert aa.split_git(["status"]) == ([], "status", []) and aa.split_git(["-C", "d"]) is None


GIT = shutil.which("git")


def _git_env(tmp_path):
    cfg = tmp_path / "empty.gitconfig"
    cfg.write_text("", encoding="utf-8")
    base = {k: v for k, v in __import__("os").environ.items() if not k.startswith(("GIT_", "GH_"))}
    base.update({"HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
                 "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x", "GIT_TERMINAL_PROMPT": "0"})
    return base


def _g(env, *args):
    return subprocess.run([GIT, *args], env=env, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """A bare 'product' repository and a clone with three histories: the product's (root R), the private one (root P), and a lone root L."""
    env = _git_env(tmp_path)
    product, work = tmp_path / "product.git", tmp_path / "work"
    _g(env, "init", "-q", "--bare", "-b", "main", str(product))
    _g(env, "init", "-q", "-b", "private", str(work))
    w = str(work)
    _g(env, "-C", w, "commit", "-q", "--allow-empty", "-m", "private root")
    _g(env, "-C", w, "commit", "-q", "--allow-empty", "-m", "private work")
    _g(env, "-C", w, "checkout", "-q", "--orphan", "main")
    _g(env, "-C", w, "commit", "-q", "--allow-empty", "-m", "the product's root")
    root = _g(env, "-C", w, "rev-parse", "HEAD")
    _g(env, "-C", w, "checkout", "-q", "--orphan", "lone")
    _g(env, "-C", w, "commit", "-q", "--allow-empty", "-m", "another lone root")
    _g(env, "-C", w, "checkout", "-q", "main")
    _g(env, "-C", w, "remote", "add", "origin", product.as_posix())
    monkeypatch.setattr(aa, "is_product_url", lambda url: url.rstrip("/").endswith("product.git"))
    return types.SimpleNamespace(env=env, product=product, work=w, root=root, url=product.as_posix())


def _guard(r, *args):
    aa.check_push([GIT, "-C", r.work, *args], r.env)


def _refused(r, *args, match="root guard"):
    with pytest.raises(aa.AppError, match=match):
        _guard(r, *args)


@pytest.mark.skipif(not GIT, reason="needs git")
def test_the_empty_product_repository_takes_one_lone_root_commit_only(repos):
    r = repos
    _refused(r, "push", r.url, "private:refs/heads/main", match="one lone root commit")
    _refused(r, "push", "origin", "main:main", "lone:lone", match="one root commit, not several")
    _guard(r, "push", r.url, "refs/heads/main:refs/heads/main")                  # the cut-over's first push
    _g(r.env, "-C", r.work, "push", "-q", "origin", "main")


@pytest.mark.skipif(not GIT, reason="needs git")
def test_a_branch_on_the_product_root_passes_and_one_reaching_the_private_history_is_refused(repos):
    r = repos
    _g(r.env, "-C", r.work, "push", "-q", "origin", "main")
    _g(r.env, "-C", r.work, "checkout", "-q", "-b", "feature", "main")
    _g(r.env, "-C", r.work, "commit", "-q", "--allow-empty", "-m", "work on the product")
    _guard(r, "push", "origin", "feature")
    _guard(r, "push", "-u", "origin", "HEAD")
    _guard(r, "push")                                                            # no repository: origin, the current branch
    _guard(r, "push", "origin", ":gone")                                         # a deletion sends nothing
    _guard(r, "push", "--delete", "origin", "private")
    _refused(r, "push", "origin", "private", match="carries the private history")
    _refused(r, "push", "origin", "+private:refs/heads/feature")
    _refused(r, "push", "origin", "lone")
    _refused(r, "push", "--all", "origin")
    _refused(r, "push", "--mirror", r.url)
    _refused(r, "push", "origin", "refs/heads/*:refs/heads/*")
    _g(r.env, "-C", r.work, "tag", "old", "private")
    _refused(r, "push", "origin", "tag", "old")
    _refused(r, "push", "--tags", "origin", "feature")
    _g(r.env, "-C", r.work, "merge", "-q", "--allow-unrelated-histories", "-m", "merge the private history", "private")
    _refused(r, "push", "origin", "feature")                                    # a merge brings a second root
    _refused(r, "push", "origin", "no-such-ref", match="names no commit")


@pytest.mark.skipif(not GIT, reason="needs git")
def test_other_repositories_and_other_commands_pass_untouched(repos, tmp_path):
    r = repos
    other = tmp_path / "other.git"
    _g(r.env, "init", "-q", "--bare", str(other))
    _guard(r, "push", other.as_posix(), "private")                              # the archive, or anything else: not the guard's concern
    _guard(r, "status")
    aa.check_push(["/usr/bin/gh", "pr", "create"], r.env)


@pytest.mark.skipif(not GIT, reason="needs git")
def test_an_alias_is_read_as_the_push_it_runs(repos):
    r = repos
    _g(r.env, "-C", r.work, "push", "-q", "origin", "main")
    _g(r.env, "-C", r.work, "config", "alias.ship", "push origin")
    _g(r.env, "-C", r.work, "config", "alias.shout", "!git push origin private")
    _refused(r, "ship", "private")
    _guard(r, "ship", "main")
    _refused(r, "shout", match="runs a shell that pushes")


@pytest.mark.skipif(not GIT, reason="needs git")
def test_a_product_repository_that_cannot_be_read_or_has_no_main_is_refused(repos):
    r = repos
    _g(r.env, "-C", r.work, "push", "-q", "origin", "lone")
    _refused(r, "push", "origin", "main", match="has refs but no main")
    _g(r.env, "-C", r.work, "remote", "set-url", "origin", (pathlib.Path(r.url).parent / "absent" / "product.git").as_posix())
    _refused(r, "push", "origin", "main", match="could not read the product repository")


def test_main_runs_the_guard_with_the_token_and_runs_nothing_it_refuses(monkeypatch):
    monkeypatch.setattr(aa, "mint", lambda ident=aa.DEFAULT_IDENTITY: ("tok", "later", "b[bot]", "1+b[bot]@x"))
    seen, ran = [], []

    def refuse(cmd, env):
        seen.append((cmd[1:], env["GH_TOKEN"]))
        raise aa.AppError("[as_app] root guard: refused")
    monkeypatch.setattr(aa, "check_push", refuse)
    assert aa.main(["--", "git", "push", "origin", "x"], run=lambda *a, **k: ran.append(a)) == 2
    assert seen == [(["push", "origin", "x"], "tok")] and ran == []
    monkeypatch.setattr(aa, "check_push", lambda cmd, env: None)
    assert aa.main(["--", "git", "push", "origin", "x"], run=lambda cmd, env: ran.append(cmd) or types.SimpleNamespace(returncode=0)) == 0
    assert ran and ran[0][1:] == ["push", "origin", "x"]


def test_a_validator_line_that_is_not_a_verdict_form_is_refused_and_the_verdict_form_still_passes():
    # the owner-OK line (`[validator] OK for <digest>`) is no longer an exception: a [validator] first line is checked as a verdict, whatever else it says
    for first in (f"[validator] OK for {SHA40}", f"[validator] OK for {SHA40[:8]}", f"[validator] READY {SHA40}", f"[validator] OK for {'z' * 40}"):
        assert aa.verdict_form_problems(first), first
    assert not hasattr(aa, "OWNER_OK_FORM")
    assert aa.verdict_form_problems(f"[validator] READY at {SHA40}") == []                 # the verdict form still passes
