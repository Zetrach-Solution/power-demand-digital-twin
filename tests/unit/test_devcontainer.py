"""The agent sandbox, .devcontainer/ (RUNBOOK.md, "Agent sandbox"), and the runner pool's stage of its Dockerfile (RUNBOOK.md, "Runner pool on
ESI"): what must hold without building it. No docker here: these tests read the files. The base image pins are held by
tests/unit/test_image_digests.py with the other Dockerfiles; the scaler that starts the runner containers by tests/unit/test_runner_pool.py.
"""
import json
import pathlib
import re
import subprocess

import pytest
from bash_support import usable_bash

BASH = usable_bash()
REPO = pathlib.Path(__file__).resolve().parents[2]
DC = REPO / ".devcontainer"
ALLOWLIST = (DC / "egress-allowlist.sh").read_text(encoding="utf-8")
DOCKERFILE = (DC / "Dockerfile").read_text(encoding="utf-8")

AGREED_NAMES = ["api.anthropic.com", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org",    # the egress allowlist; change it with the script
                "hub.getdbt.com", "codeload.github.com"]                                       # dbt Hub's index and the tarballs it points to
AGREED_GITHUB_KEYS = ["web", "api", "git"]
AGREED_RUNNER_DOMAINS = "actions_inbound.full_domains"             # api.github.com/meta .domains.<this>: the runner image's names only
RUNNER_PROFILE = "/etc/pgdt/egress-profile"
META_COPY = "/etc/pgdt/github-meta.json"                           # the scaler's copy of api.github.com/meta, mounted into every runner


def _array(name):
    m = re.search(rf"^{name}=\((.*?)\)", ALLOWLIST, re.S | re.M)
    assert m, f"{name}=( ... ) is not in egress-allowlist.sh"
    return [w for ln in m.group(1).splitlines() for w in ln.split("#", 1)[0].split()]                # a name's comment is not a name


def test_devcontainer_json_is_plain_json_with_the_allowlist_caps_ipv6_off_and_the_start_order():
    conf = json.loads((DC / "devcontainer.json").read_text(encoding="utf-8"))
    assert conf["runArgs"] == ["--cap-add=NET_ADMIN", "--cap-add=NET_RAW", "--sysctl=net.ipv6.conf.all.disable_ipv6=1"]
    assert conf["remoteUser"] == "dev" and conf["workspaceFolder"] == "/workspace" and "target=/workspace," in conf["workspaceMount"]
    assert conf["postStartCommand"] == "sudo /usr/local/bin/egress-allowlist.sh" and conf["waitFor"] == "postStartCommand"
    claude = [m for m in conf["mounts"] if "target=/home/dev/.claude," in m and "type=volume" in m]
    assert len(claude) == 1 and "source=pgdt-agent-sandbox-claude-${devcontainerId}," in claude[0]                # one volume per container
    assert conf["build"]["dockerfile"] == "Dockerfile" and conf["build"]["context"] == ".." and conf["build"]["target"] == "sandbox"
    assert set(conf["customizations"]["vscode"]["extensions"]) == {"anthropic.claude-code", "ms-python.python", "charliermarsh.ruff"}


@pytest.mark.skipif(BASH is None, reason="no usable bash")
@pytest.mark.parametrize("script", ["egress-allowlist.sh", "post-create.sh"])
def test_the_scripts_parse_as_bash(script):
    text = (DC / script).read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "\nset -euo pipefail\n" in text
    r = subprocess.run([BASH, "-n"], input=text, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr


def test_the_allowlist_is_exactly_the_agreed_names_and_github_keys_with_no_wildcard():
    names, keys = _array("ALLOWED_NAMES"), _array("GITHUB_META_KEYS")
    assert names == AGREED_NAMES and keys == AGREED_GITHUB_KEYS
    assert all(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", n) for n in names), names                          # no *, no ?, no bare suffix
    assert ")" not in re.search(r"^ALLOWED_NAMES=\((.*?)\n\)", ALLOWLIST, re.S | re.M).group(1)               # a comment cannot end the array early
    assert ALLOWLIST.count("ALLOWED_NAMES=(") == 1 and "ALLOWED_PROBE=api.anthropic.com" in ALLOWLIST
    assert "DENIED_PROBE=example.com" in ALLOWLIST and "example.com" not in names


def test_the_egress_allowlist_drops_by_default_rejects_the_rest_and_never_opens_the_host_lan():
    for chain in ("INPUT", "FORWARD", "OUTPUT"):
        assert f"iptables -P {chain} DROP" in ALLOWLIST, chain
    assert ALLOWLIST.rindex("iptables -P OUTPUT DROP") < ALLOWLIST.rindex("iptables -A OUTPUT -j REJECT")
    assert "127\\.0\\.0\\.11" in ALLOWLIST                                                                         # Docker's embedded DNS is kept
    assert "default via" not in ALLOWLIST and "ip route" not in ALLOWLIST                                         # no rule for the gateway or its subnet


def test_ipv6_fails_closed_when_it_is_still_on_and_ip6tables_cannot_drop():
    code = ALLOWLIST[ALLOWLIST.index('ipv6_disabled="$('):]
    assert "/proc/sys/net/ipv6/conf/all/disable_ipv6" in code.splitlines()[0]
    branch = code[:code.index(chr(10) + "fi" + chr(10))]
    assert 'if [ "$ipv6_disabled" != 1 ]; then' in branch
    for chain in ("INPUT", "FORWARD", "OUTPUT"):
        assert f"ip6tables -P {chain} DROP" in branch, chain
    assert "|| die " in branch and "disable_ipv6=1" in branch.split("|| die ", 1)[1]                            # fails, naming the fix
    assert ALLOWLIST.index('ipv6_disabled="$(') < ALLOWLIST.index("# ---- 5. self-check")                      # before anything says it holds


def test_sudo_lets_dev_run_the_egress_allowlist_script_and_nothing_else():
    rules = [ln for ln in DOCKERFILE.splitlines() if "NOPASSWD" in ln]
    assert len(rules) == 1, rules
    granted = rules[0].split("NOPASSWD:", 1)[1].split('"', 1)[0].split(",")
    assert [g.strip() for g in granted] == ["/usr/local/bin/egress-allowlist.sh"]
    assert "dev ALL=(root) NOPASSWD:" in rules[0] and "*" not in rules[0]
    assert "usermod -aG sudo" not in DOCKERFILE and "%sudo" not in DOCKERFILE


def _stage(name):
    """The lines of one stage of the Dockerfile, from its FROM line to the next."""
    lines = DOCKERFILE.splitlines()
    start = next(i for i, ln in enumerate(lines) if re.match(rf"FROM \S+ AS {name}$", ln))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("FROM ")), len(lines))
    return lines[start:end]


def test_the_runner_stage_is_built_from_the_sandbox_and_the_sandbox_stays_the_devcontainers_target():
    froms = [ln for ln in DOCKERFILE.splitlines() if ln.startswith("FROM ")]
    assert re.fullmatch(r"FROM \S+:3\.12-slim@sha256:[0-9a-f]{64} AS sandbox", froms[-2]) and froms[-1] == "FROM sandbox AS runner", froms[-2:]
    assert not [ln for ln in _stage("sandbox") if RUNNER_PROFILE in ln and not ln.startswith("#")]  # the sandbox's list is never widened


def test_the_runner_is_pinned_and_its_hash_is_checked_before_it_is_unpacked():
    runner = "\n".join(_stage("runner"))
    version = re.search(r"^ARG RUNNER_VERSION=(\d+\.\d+\.\d+)$", runner, re.M)
    digest = re.search(r"^ARG RUNNER_SHA256=([0-9a-f]{64})$", runner, re.M)
    assert version and digest, "the runner's version and sha256 are pinned"
    assert "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-x64-${RUNNER_VERSION}.tar.gz" in runner
    assert runner.index('echo "${RUNNER_SHA256}  /tmp/actions-runner.tar.gz" | sha256sum -c -') < runner.index("tar -xzf /tmp/actions-runner.tar.gz")
    assert f"v{version.group(1)}" in DOCKERFILE.split("FROM sandbox AS runner")[0]                       # the comment names the release read


def test_the_runner_carries_bun_and_a_warm_cache_for_the_pinned_claude_code_action():
    """2026-12-09: the action's own Bun install took 181 s on the pool (PR #688). The image carries Bun, checked by sha256, and the cache for the
    action's commit, which git verifies; a job's install reads the cache."""
    runner = "\n".join(_stage("runner"))
    assert re.search(r"^ARG BUN_VERSION=\d+\.\d+\.\d+$", runner, re.M) and re.search(r"^ARG BUN_SHA256=[0-9a-f]{64}$", runner, re.M)
    assert re.search(r"^ARG CLAUDE_CODE_ACTION_SHA=[0-9a-f]{40}$", runner, re.M)
    assert runner.index('echo "${BUN_SHA256}  /tmp/bun.zip" | sha256sum -c -') < runner.index("zipfile.ZipFile")       # checked before it is unpacked
    assert 'test "$(git -C /tmp/cca rev-parse HEAD)" = "${CLAUDE_CODE_ACTION_SHA}"' in runner
    assert runner.index("rev-parse HEAD") < runner.index("bun install --frozen-lockfile")                             # installed only from the pinned commit
    assert "ENV BUN_INSTALL_CACHE_DIR=/home/dev/.bun/install/cache" in runner


def test_the_runner_runs_as_dev_with_the_allowlist_first_and_no_docker_socket():
    runner = _stage("runner")
    users = [ln for ln in runner if ln.startswith("USER ")]
    assert users[-1] == "USER dev"
    assert runner[-1] == 'ENTRYPOINT ["/usr/local/bin/runner-entrypoint.sh"]'
    assert any(ln.startswith("COPY --chown=root:root --chmod=0755 orchestration/runners/entrypoint.sh ") for ln in runner)
    assert any(f"echo runner > {RUNNER_PROFILE}" in ln and "chmod 0644" in ln for ln in runner)
    assert "docker.sock" not in DOCKERFILE and "docker.io" not in "\n".join(runner)
    ignore = (DC / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert ignore[ignore.index("*"):] == ["*", "!requirements_lock.txt", "!.devcontainer/egress-allowlist.sh", "!orchestration/runners/entrypoint.sh"]


def test_the_runner_profile_adds_githubs_published_runner_names_only_from_a_root_owned_file():
    assert f"RUNNER_PROFILE_FILE={RUNNER_PROFILE}" in ALLOWLIST and f"RUNNER_META_DOMAINS={AGREED_RUNNER_DOMAINS}" in ALLOWLIST
    gate = next(ln for ln in ALLOWLIST.splitlines() if ln.startswith('if [ -f "$RUNNER_PROFILE_FILE" ]'))
    assert 'stat -c %u "$RUNNER_PROFILE_FILE")" = 0' in gate and '= runner ]' in gate                    # root's file, saying runner
    assert "grep -v '[*]'" in ALLOWLIST                                                                     # wildcards are never resolved
    assert ALLOWLIST.index("runner_addresses[") < ALLOWLIST.index("# ---- 2. flush")                      # gathered before any rule changes
    assert 'if [ "$runner" = yes ] && ! curl' in ALLOWLIST                                                   # and checked at the end


def test_the_runner_image_carries_the_uv_and_python_3_12_the_setup_actions_linux_step_calls():
    """.github/actions/setup-pgdt's Linux step calls `uv` and `python3.12` by name and downloads neither, so the runner image must put both on
    PATH: uv copied from Astral's image into /usr/local/bin, Python 3.12 from the python:3.12 base image (its /usr/local/bin/python3.12, which the
    sandbox's own venv is built with), and no ENV that drops the base image's PATH. The runner stage is built from the sandbox (the test above)."""
    action = (REPO / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8")
    linux = action[action.index("(Linux)"):]
    assert "uv venv -q .venv --python python3.12" in linux and "uv pip install" in linux
    assert re.search(r"^FROM \S+/python:3\.12-\S*@sha256:[0-9a-f]{64} AS sandbox$", DOCKERFILE, re.M), "the base image is a python:3.12 image"
    assert re.fullmatch(r"FROM ghcr\.io/astral-sh/uv:[0-9.]+@sha256:[0-9a-f]{64} AS uv", _stage("uv")[0]), _stage("uv")[0]
    sandbox = _stage("sandbox")
    assert "COPY --from=uv /uv /uvx /usr/local/bin/" in sandbox
    assert any(ln.startswith("RUN /usr/local/bin/python3.12 -m venv ") for ln in sandbox)                # the build itself fails without it
    paths = [ln.strip() for ln in DOCKERFILE.splitlines() if re.match(r"(ENV\s+)?PATH=", ln.strip())]
    assert paths and all(re.search(r"PATH=\S*:\$PATH\b", ln) for ln in paths), paths                    # PATH is only ever prepended to


def test_the_image_records_the_sha256_of_the_lock_its_environment_was_built_from_where_the_setup_action_reads_it():
    """The runner pool's jobs reuse the image's locked environment only when the checkout's lock is the one it was built from
    (.github/actions/setup-pgdt). The hash is written in the same RUN as the environment, from the same copy of the lock, so it cannot name another
    lock; VIRTUAL_ENV names the environment, and the action reads the hash from there."""
    sandbox = _stage("sandbox")
    text = "\n".join(sandbox)
    build = text[text.index("RUN /usr/local/bin/python3.12 -m venv --without-pip /opt/venv"):]
    build = build[:build.index("\n\n") if "\n\n" in build else len(build)]
    assert "--require-hashes -r /tmp/requirements_lock.txt" in build
    assert "sha256sum /tmp/requirements_lock.txt | cut -d' ' -f1 > /opt/venv/.pgdt-lock-sha256" in build
    assert build.index("--require-hashes") < build.index("sha256sum") < build.index("rm /tmp/requirements_lock.txt")    # written after a successful install, in the same layer
    assert "COPY --chown=dev:dev requirements_lock.txt /tmp/requirements_lock.txt" in sandbox
    assert any(re.match(r"\s*VIRTUAL_ENV=/opt/venv\b", ln) for ln in sandbox)
    action = (REPO / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8")
    assert '"$VIRTUAL_ENV/.pgdt-lock-sha256"' in action and "sha256sum requirements_lock.txt" in action


def test_the_image_carries_the_node_major_web_pins_and_no_browser():
    """The agent sandbox and the agent job work in web/ with Node.js of the major web/.nvmrc names. No browser is baked in: the end-to-end specs run on
    GitHub-hosted runners (2026-12-09), where e2e.yml installs Playwright's headless shell at the locked version."""
    nvmrc = (REPO / "web" / ".nvmrc").read_text(encoding="utf-8").strip()
    node = re.search(r"^FROM \S+/node:(\d+)\.\S*@sha256:[0-9a-f]{64} AS node$", DOCKERFILE, re.M)
    assert node and node.group(1) == nvmrc.split(".")[0], (node and node.group(1), nvmrc)
    assert not [ln for ln in DOCKERFILE.splitlines() if "playwright" in ln.lower() and not ln.startswith("#")]
    e2e = (REPO / ".github" / "workflows" / "e2e.yml").read_text(encoding="utf-8")
    assert "npx playwright install --with-deps --only-shell chromium" in e2e


def test_a_runner_reads_the_meta_from_the_scalers_root_owned_copy_and_anything_else_from_api_github_com():
    """The 2026-12-04 outage: unauthenticated, /meta allows 60 requests an hour for the server's one address, and the pool's starts spent
    them. A runner reads the scaler's copy; the sandbox, and a runner without the copy, read api.github.com as before."""
    assert f"\nGITHUB_META_FILE={META_COPY}\n" in ALLOWLIST
    lines = ALLOWLIST.splitlines()
    gate = next(i for i, ln in enumerate(lines) if ln.startswith('if [ "$runner" = yes ] && [ -f "$GITHUB_META_FILE" ]'))
    assert '[ ! -L "$GITHUB_META_FILE" ]' in lines[gate] and '"$(stat -c %u "$GITHUB_META_FILE")" = 0' in lines[gate]
    block = lines[gate:lines.index("fi", gate) + 1]
    assert block[1:3] == ['  meta_source="the scaler\'s copy"', '  meta="$(cat "$GITHUB_META_FILE")" || die "cannot read $GITHUB_META_FILE"']
    assert block[3] == "else" and block[4] == '  meta_source="api.github.com"'
    assert block[5].startswith('  meta="$(curl -fsS ') and "https://api.github.com/meta" in block[5]
    assert ALLOWLIST.count("https://api.github.com/meta)") == 1                                     # the one read, in the fallback
    assert ALLOWLIST.index("  runner=yes") < gate_offset(gate)                                       # the profile is known before the meta
    assert ALLOWLIST.index('jq_keys="$(printf') > gate_offset(gate)                                  # and both sources are checked alike
    assert "ranges, from $meta_source)" in ALLOWLIST                                                 # the summary names the source
    assert "${GITHUB_META_FILE" not in ALLOWLIST.split("# ---- 2. flush")[1]                         # read only while gathering


def gate_offset(i):
    return sum(len(ln) + 1 for ln in ALLOWLIST.splitlines()[:i])


@pytest.mark.skipif(BASH is None, reason="no usable bash")
@pytest.mark.parametrize("runner, owner, link, source", [
    ("yes", "0", False, "the scaler's copy"),
    ("no", "0", False, "api.github.com"),          # the sandbox: no runner profile
    ("yes", "1000", False, "api.github.com"),      # not root's: dev could have written it
    ("yes", "0", True, "api.github.com"),          # a link is never followed
    ("yes", "0", None, "api.github.com"),          # no copy: the scaler has none yet
])
def test_the_meta_source_is_chosen_as_the_script_says(tmp_path, runner, owner, link, source):
    """The script's own lines that choose the source, run in bash with stand-ins for stat (the owner) and curl (no network)."""
    lines = ALLOWLIST.splitlines()
    gate = next(i for i, ln in enumerate(lines) if ln.startswith('if [ "$runner" = yes ] && [ -f "$GITHUB_META_FILE" ]'))
    block = "\n".join(lines[gate:lines.index("fi", gate) + 1])
    copy = tmp_path / "copy.json"
    if link is not None:
        target = tmp_path / "target.json"
        target.write_text('{"from": "copy"}', encoding="utf-8")
        if link:
            try:
                copy.symlink_to(target)
            except OSError:
                pytest.skip("this host cannot make a link")
        else:
            copy.write_text('{"from": "copy"}', encoding="utf-8")
    script = "\n".join([
        "set -euo pipefail",
        'die() { echo "die: $*"; exit 1; }',
        f"stat() {{ echo {owner}; }}",
        "curl() { echo '{\"from\": \"api\"}'; }",
        f"runner={runner}",
        f"GITHUB_META_FILE='{copy.as_posix()}'",
        block,
        'echo "$meta_source|$meta"',
    ])
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    got_source, got_meta = r.stdout.strip().split("|", 1)
    assert got_source == source and ('"copy"' in got_meta) == (source == "the scaler's copy")
