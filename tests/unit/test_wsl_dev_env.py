"""The development environment in WSL (RUNBOOK, "Development environment (WSL)"): install_linux_env.sh --dev and the project lead's
root script install_dev_prereqs_root.sh. Neither is run for real here, since each changes a Linux account; these tests read their bytes.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import textwrap

import pytest
from bash_support import usable_bash

BASH = usable_bash()
REPO = pathlib.Path(__file__).resolve().parents[2]
WSL = REPO / "orchestration" / "wsl"
DEV = (WSL / "install_linux_env.sh").read_text(encoding="utf-8")
ROOT = (WSL / "install_dev_prereqs_root.sh").read_text(encoding="utf-8")


def _code(text):
    """The lines a shell runs: comments and here-document bodies (printed text) left out."""
    out, end = [], None
    for line in text.splitlines():
        if end is not None:
            end = None if line.strip() == end else end
            continue
        if line.lstrip().startswith("#"):
            continue
        out.append(line)
        m = re.search(r"<<-?\s*'?(\w+)'?", line)
        if m:
            end = m.group(1)
    return out


def test_dev_is_a_mode_of_the_one_installer_and_refuses_root_before_anything():
    code = "\n".join(_code(DEV))
    assert "--dev) mode=dev ;;" in code and "[--env | --dev]" in code
    assert code.index('if [ "$(id -u)" = 0 ]; then') < code.index('if [ "$mode" = dev ]; then')
    assert not any(re.search(r"(^|[;&|(]\s*)sudo\b", line.strip()) for line in _code(DEV))


def test_the_dev_checkout_is_lf_and_its_origin_is_github():
    code = "\n".join(_code(DEV))
    assert code.count("-c core.autocrlf=false -c core.eol=lf") == 2          # both clone routes
    assert 'git -C "$DEV" config core.autocrlf false' in code and 'git -C "$DEV" config core.eol lf' in code
    assert 'remote set-url origin "$GITHUB_URL"' in code
    assert "GITHUB_URL=https://github.com/Zetrach-Solution/power-demand-digital-twin.git" in code


def test_the_key_is_handed_to_as_app_by_path_and_never_shown():
    lines = _code(DEV)
    assert not any(re.search(r"\bset\s+(-\w*x|-o\s+xtrace)", line) for line in lines)
    shown = re.compile(r"\b(echo|printf|cat|head|tail|less|more|od|xxd|base64|cp|tee|grep)\b")
    value = re.compile(r"\$\{?(key|PGDT_APP_KEY)\b")
    assert not [line for line in lines if value.search(line) and shown.search(line)]
    clone = next(i for i, line in enumerate(lines) if "governance/as_app.py" in line)
    assert lines[clone].lstrip().startswith('PGDT_APP_KEY="$key" python3 -I ')
    assert 'git clone --branch main -c core.autocrlf=false -c core.eol=lf "$GITHUB_URL" "$DEV"' in lines[clone + 1]
    assert 'wslpath -u "$key"' in "\n".join(lines)                           # a Windows path in PGDT_APP_KEY is translated


def test_the_node_gate_agrees_with_web():
    engines = json.loads((REPO / "web" / "package.json").read_text(encoding="utf-8"))["engines"]["node"]
    assert engines == ">=24.16.0 <25"
    assert "NODE_MAJOR=24" in DEV and "NODE_MINOR=16" in DEV
    assert (REPO / "web" / ".nvmrc").read_text(encoding="utf-8").strip().startswith("24.")
    assert "node_24.x" in ROOT


def test_the_hook_finds_python():
    hooks = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert all(h["command"].startswith("python ") for entry in hooks for h in entry["hooks"])
    assert 'ln -s "${py3:-$(command -v python3)}" "$HOME/.local/bin/python"' in DEV


def _dev_block():
    code = "\n".join(_code(DEV))
    start = code.index('if [ "$mode" = dev ]; then')
    return code[start:code.index("\nfi\n", start)]


def test_dev_links_the_pinned_uv_onto_path_once():
    """Gap of the first WSL session: uv lived in $PGDT_HOME/tools/bin alone, so CLAUDE.md's `uv venv` found nothing."""
    assert 'UV="$PGDT_HOME/tools/bin/uv"' in DEV
    dev = _dev_block()
    link = [line.strip() for line in dev.splitlines() if 'ln -s "$UV" "$HOME/.local/bin/uv"' in line]
    assert link == ['[ -e "$HOME/.local/bin/uv" ] || [ -L "$HOME/.local/bin/uv" ] || ln -s "$UV" "$HOME/.local/bin/uv"']
    assert 'echo "uv: $HOME/.local/bin/uv -> ' in dev
    assert "$HOME/.local/bin/uv" not in "\n".join(_code(DEV)).replace(dev, "")     # --dev only


def _system_command():
    code = "\n".join(_code(DEV))
    start = code.index("  system_command() {")
    return textwrap.dedent(code[start:code.index("\n  }\n", start) + len("\n  }\n")])


def test_python_is_decided_from_the_system_not_from_command_v():
    """Gap of the first WSL session: with Airflow's venv on PATH, `command -v python` found the venv and no link was made."""
    dev = _dev_block()
    assert "command -v python " not in dev and "command -v python)" not in dev
    assert 'py="$(system_command python)"' in dev and 'py3="$(system_command python3)"' in dev
    body = _system_command()
    assert "/mnt/*) continue" in body and '[ -f "${dir%/*}/pyvenv.cfg" ] && continue' in body


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a Linux bash")
def test_system_command_skips_a_venv_and_answers_empty_under_set_e(tmp_path):
    venv, system = tmp_path / "airflow" / "bin", tmp_path / "usr" / "bin"
    for d in (venv, system):
        d.mkdir(parents=True)
        for name in ("python", "python3"):
            (d / name).write_text("#!/bin/sh\n")
            (d / name).chmod(0o755)
    (venv.parent / "pyvenv.cfg").write_text("home = /usr/bin\n")
    script = "set -euo pipefail\n" + _system_command() + 'py="$(system_command "$1")"\necho "[$py]"\n'

    def run(path, name="python"):
        r = subprocess.run([shutil.which("bash"), "-c", script, "-", name], env={"PATH": path}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    assert run(f"{venv}::{system}") == f"[{system / 'python'}]"           # the venv's python is skipped, and so is an empty entry
    assert run(f"{venv}:{system}", "python3") == f"[{system / 'python3'}]"
    assert run(str(venv)) == "[]"                                           # only a venv: none, so the link is made


def test_the_root_script_installs_and_edits_but_restarts_nothing():
    code = [line for line in _code(ROOT) if line.strip()]
    assert code[0] == "set -euo pipefail"
    root_check = next(i for i, line in enumerate(code) if line.startswith('if [ "$(id -u)" != 0 ]; then'))
    first_change = next(i for i, line in enumerate(code) if re.match(r"\s*(apt-get|install |useradd|usermod)", line))
    assert root_check < first_change and "exit 1" in code[root_check]          # a non-root run stops before any change
    for word in ("wsl", "systemctl", "shutdown", "reboot", "service"):
        assert not [line for line in code if re.search(rf"(^|[;&|]\s*){word}\b", line.strip())], word
    assert not [line for line in code if re.search(r"\bsystemctl\b", line)]                   # it touches no unit
    assert not [line for line in code if re.search(r"\|\s*(sudo\s+)?(ba)?sh\b", line)]       # no script piped into a shell
    assert ROOT.count("signed-by=/etc/apt/keyrings/") == 2
    assert "appendWindowsPath=false" in ROOT and '"$conf.before_$(date -u' in ROOT
    assert "wsl --terminate Ubuntu-24.04" in ROOT and "Never `wsl --shutdown`" in ROOT
    for pkg in ("python3.12-venv", "postgresql-client", "gh nodejs"):
        assert pkg in ROOT
    assert not re.search(r"^apt-get install .*\brclone\b", ROOT, re.M), "Ubuntu 24.04's rclone 1.60.1 lacks --onedrive-hard-delete"
    pinned = re.search(r"^RCLONE_VERSION=(\d+)\.(\d+)\.\d+$", ROOT, re.M)
    assert pinned and (int(pinned.group(1)), int(pinned.group(2))) >= (1, 67), "rclone's own release, at least the off-site copy's minimum"
    sums = re.findall(r"rclone_sum=([0-9a-f]+) ;;", ROOT)
    assert len(sums) == 2 and all(len(s) == 64 for s in sums), "each architecture's .deb is pinned by its SHA-256"
    check, install = ROOT.index("sha256sum --check"), ROOT.index('dpkg -i "$deb_dir/$rclone_deb"')
    assert check < install and "https://downloads.rclone.org/v$RCLONE_VERSION/" in ROOT, "the download is checked before it is installed"


def _stub(folder, name, text):
    (folder / name).write_text("#!/usr/bin/env bash\n" + text, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)


# ---- --env with the uv on PATH (the data platform account pgdt-svc of the ESI server: python3 3.10, no venv module, no sudo)

UV_PIN = re.search(r"^UV_VERSION=(\S+)$", DEV, re.M).group(1)


def _env_mode(tmp_path, uv_version, python3_version):
    """install_linux_env.sh --env, the script copied into a stand-in checkout (a lock file and dbt's), with stand-ins on PATH for python3
    (that version, no venv module) and uv (that version; it records each call and makes the folders a real one would), and the shell's own
    tools. Returns the run and uv's calls."""
    checkout, home, stubs = tmp_path / "checkout", tmp_path / "home", tmp_path / "stubs"
    (checkout / "orchestration" / "wsl").mkdir(parents=True)
    (checkout / "dbt").mkdir()
    home.mkdir()
    stubs.mkdir()
    shutil.copy(WSL / "install_linux_env.sh", checkout / "orchestration" / "wsl" / "install_linux_env.sh")
    (checkout / "requirements_lock.txt").write_text("pyyaml==6.0.2\n", encoding="utf-8", newline="\n")
    (checkout / "dbt" / "uv.lock").write_text("version = 1\n", encoding="utf-8", newline="\n")
    _stub(stubs, "python3", f'case "$2" in *version_info*) echo {python3_version} ;; *) exit 1 ;; esac\n')
    _stub(stubs, "uv", 'echo "$*" >> "$HOME/calls"\ncase "$1" in\n'
                       f'  --version) echo "uv {uv_version}" ;;\n'
                       "  venv) mkdir -p .venv/bin && printf '#!/usr/bin/env bash\\necho stand-in\\n' > .venv/bin/python && chmod 755 .venv/bin/python ;;\n"
                       "  sync) mkdir -p dbt/.venv ;;\nesac\n")
    tools = pathlib.Path(BASH).parent if os.name != "nt" else pathlib.Path(BASH).parents[1] / "usr" / "bin"
    env = dict(os.environ, HOME=home.as_posix(), PGDT_HOME=(home / "pgdt").as_posix(),
               PATH=os.pathsep.join([str(stubs), str(tools)] + ([] if os.name == "nt" else ["/usr/bin", "/bin"])))
    r = subprocess.run([BASH, (checkout / "orchestration" / "wsl" / "install_linux_env.sh").as_posix(), "--env"],
                       capture_output=True, text=True, env=env, timeout=120)
    calls = (home / "calls").read_text(encoding="utf-8").splitlines() if (home / "calls").exists() else []
    return r, calls, checkout, home


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_env_uses_the_pinned_uv_on_path_and_its_python_3_12_without_a_venv_module(tmp_path):
    r, calls, checkout, home = _env_mode(tmp_path, UV_PIN, "3.10")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "python3 is 3.10; uv (" in r.stdout
    assert "venv .venv --python 3.12" in calls and "sync --frozen --project dbt --python 3.12" in calls
    assert "pip sync -p .venv/bin/python requirements_lock.txt" in calls
    assert not (home / "pgdt" / "tools").exists()                                       # no pip-installed uv, so no python3 -m venv
    assert (checkout / ".venv" / ".lock_sha256").is_file() and (checkout / "dbt" / ".venv" / ".lock_sha256").is_file()


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_env_with_a_python3_of_3_12_keeps_it_and_a_uv_of_another_version_is_not_used(tmp_path):
    r, calls, _, _ = _env_mode(tmp_path / "a", UV_PIN, "3.12")
    assert r.returncode == 0, r.stdout + r.stderr
    venv = next(c for c in calls if c.startswith("venv .venv --python "))
    assert venv.endswith("/python3") and "uv (" not in r.stdout                           # python3 itself, so uv fetches nothing
    r, calls, _, _ = _env_mode(tmp_path / "b", "0.1.0", "3.10")
    assert r.returncode == 1 and "python3 is 3.10, the lock file is built for 3.12" in r.stderr
    assert calls == ["--version"]                                                       # asked its version, then left alone
