"""The user-space host's setup (RUNBOOK, "A user-space host (no sudo)"): orchestration/host/install_user_env.sh and the user units it installs,
every role's housekeeping timers, conf/deploy/systemd/common, and conf/deploy/host_tasks.yaml user_host_services (the runner pool's scaler, the
development database); for --role stg the staging account pgdt-stg's stg_host_services; for --role svc, the
data platform account pgdt-svc's svc_host_services and its timers' unit files, conf/deploy/systemd/svc (to-do E13, decision 0079), and for
--role prd the same of the production account pgdt-prd. Nothing here changes an account: --check runs against a temporary HOME, stand-ins for id, uname,
docker, systemctl and curl, and the host's files under PGDT_HOST_ROOT; the PATH step runs, sourced, in a temporary HOME; --disk-budget measures
temporary folders. As the WSL installer's tests do, the rest read the script's bytes.
"""
import base64
import hashlib
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

import pytest
import yaml
from bash_support import usable_bash

BASH = usable_bash()
REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO / "orchestration" / "host" / "install_user_env.sh"
SCRIPT = SCRIPT_PATH.read_text(encoding="utf-8")
sys.path.insert(0, str(REPO / "governance"))
import host_tasks as ht  # noqa: E402

DECLARED = ht.load(ht.DECLARED)
COMMON_FILES = {p.name: p.read_text(encoding="utf-8") for p in sorted((REPO / "conf" / "deploy" / "systemd" / "common").iterdir())}
USER_FILES = {p.name: p.read_text(encoding="utf-8") for p in sorted((REPO / "conf" / "deploy" / "systemd" / "user").iterdir())}
HOST_UNITS = {**COMMON_FILES, **{unit: text for unit, (_, text) in ht.user_host_units(DECLARED).items()}, **USER_FILES}
SERVICE_UNITS = {unit for entry in DECLARED[ht.USER_HOST_SERVICES].values() for unit in entry["units"]}
STG_UNITS = {**COMMON_FILES, **{unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "stg").items()}}
STG_SERVICES = {unit for entry in DECLARED[ht.STG_HOST_SERVICES].values() for unit in entry["units"]}
SVC_FILES = {p.name: p.read_text(encoding="utf-8") for p in sorted((REPO / "conf" / "deploy" / "systemd" / "svc").iterdir())}
SVC_UNITS = {**COMMON_FILES, **{unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "svc").items()}, **SVC_FILES}
SVC_SERVICES = {unit for entry in DECLARED[ht.SVC_HOST_SERVICES].values() for unit in entry["units"]}
SVC_TIMERS = {unit for unit in SVC_FILES if unit.endswith(".timer")}
PRD_FILES = {p.name: p.read_text(encoding="utf-8") for p in sorted((REPO / "conf" / "deploy" / "systemd" / "prd").iterdir())}
PRD_UNITS = {**COMMON_FILES, **{unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "prd").items()}, **PRD_FILES}
# the services each role's installer enables and starts (`enabled: true`, #1543); every other service is written only
ENABLED = {role: [u for s in sections for e in DECLARED[s].values() if e.get("enabled") for u in e["units"]] for role, sections in ht.HOST_ROLES.items()}
needs_bash = pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")


def _code(text):
    """The lines a shell runs: comments left out."""
    return [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _setting(name):
    m = re.search(rf"^{name}=(\S+)", SCRIPT, re.M)
    assert m, name
    return m.group(1)


def _role_list(table, role):
    """The words of `[<role>]="..."` in the script's associative array `table` (ROLE_UNITS)."""
    block = SCRIPT[SCRIPT.index(f"declare -A {table}=("):]
    block = block[:block.index("\n)\n")]
    return re.search(rf'^  \[{role}\]="([^"]*)"$', block, re.M).group(1).split()


def _sections(text):
    """A unit file as {section: [(key, value)]}: systemd's form, where a key may repeat (ExecStart). Any other line fails."""
    out, section = {}, None
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            section = m.group(1)
            out.setdefault(section, [])
            continue
        key, sep, value = line.partition("=")
        assert section and sep and re.fullmatch(r"[A-Z][A-Za-z]+", key), line
        out[section].append((key, value))
    return out


# ---- the script as written


def test_the_script_is_strict_and_runs_no_sudo_itself():
    code = _code(SCRIPT)
    assert code[0] == "set -euo pipefail"
    runs = [line for line in code if not line.lstrip().startswith("admin+=(")]
    assert not [line for line in runs if re.search(r"(^|[;&|(]\s*|run )sudo\b", line.strip())]           # no line runs sudo
    commands = [line for line in code if re.search(r"\bsudo (usermod|loginctl|modprobe|tee)\b", line)]
    assert len(commands) == 4 and all(line.lstrip().startswith("admin+=(") for line in commands), commands   # printed for an administrator
    assert all("--user" in line for line in code if re.search(r"(^|[;&|(]\s*|run )systemctl\b", line.strip()))
    for word in ("wsl", "ssh", "powershell", "loginctl", "modprobe", "apt-get", "usermod"):
        assert not [line for line in code if re.search(rf"(^|[;&|(]\s*|run ){word}\b", line.strip())], word
    assert 'if [ -n "$host" ] && [ "$mode" != check ]; then echo "PGDT_HOST_ROOT is for --check only"' in SCRIPT
    assert 'if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi' in SCRIPT


def test_every_pinned_tool_has_its_version_checksum_and_source_in_one_table():
    table = SCRIPT[SCRIPT.index("# ---- the pinned tools"):SCRIPT.index("\nBUDGET_GB=")]
    assert _setting("BUILDX_VERSION") == "0.39.1"
    rows = {"BUILDX_SHA256": (64, "checksums.txt"), "UV_SHA256": (64, ".sha256"), "DEVCONTAINER_CLI_SHA512": (128, "dist.integrity"),
            "SOPS_SHA256": (64, "sops-v3.13.3.checksums.txt"), "AGE_SHA256": (64, "sha256 digest of age-v1.4.0-linux-amd64.tar.gz")}
    for name, (length, source) in rows.items():
        m = re.search(rf"^{name}=([0-9a-f]+)\s+# (.*)$", table, re.M)
        assert m and len(m.group(1)) == length and source in m.group(2), name
    for name in ("BUILDX_URL", "UV_URL", "DEVCONTAINER_CLI_URL", "SOPS_URL", "AGE_URL"):
        assert re.search(rf"^{name}=https://\S+$", table, re.M), name
    assert "buildx-v$BUILDX_VERSION.linux-amd64" in table and "/download/$UV_VERSION/" in table and "cli-$DEVCONTAINER_CLI_VERSION.tgz" in table
    # sops and age (RUNBOOK, "Staging on ESI"): the official GitHub releases, an exact version each; the checksum's comment names that version
    assert (_setting("SOPS_VERSION"), _setting("AGE_VERSION")) == ("3.13.3", "1.4.0")
    assert _setting("SOPS_URL") == "https://github.com/getsops/sops/releases/download/v$SOPS_VERSION/sops-v$SOPS_VERSION.linux.amd64"
    assert _setting("AGE_URL") == "https://github.com/FiloSottile/age/releases/download/v$AGE_VERSION/age-v$AGE_VERSION-linux-amd64.tar.gz"
    # rclone (the role svc's off-site copy): the .deb the root installer of the WSL host pins, the same version and the same sha256
    m = re.search(r"^RCLONE_SHA256=([0-9a-f]{64})\s+# (.*)$", table, re.M)
    assert m and "SHA256SUMS" in m.group(2) and "rclone-v1.76.1-linux-amd64.deb" in m.group(2)
    assert _setting("RCLONE_URL") == "https://downloads.rclone.org/v$RCLONE_VERSION/rclone-v$RCLONE_VERSION-linux-amd64.deb"
    root = (REPO / "orchestration" / "wsl" / "install_dev_prereqs_root.sh").read_text(encoding="utf-8")
    assert f"\nRCLONE_VERSION={_setting('RCLONE_VERSION')}\n" in root
    assert f"rclone_deb=rclone-v$RCLONE_VERSION-linux-amd64.deb; rclone_sum={m.group(1)} ;;" in root
    # 7zz (the role svc's backups): 7-Zip's own GitHub release; the version written once, the asset's name made from it
    assert _setting("SEVEN_ZIP_VERSION") == "26.06"
    assert _setting("SEVEN_ZIP_URL") == "https://github.com/ip7z/7zip/releases/download/$SEVEN_ZIP_VERSION/7z${SEVEN_ZIP_VERSION//./}-linux-x64.tar.xz"
    m = re.search(r"^SEVEN_ZIP_SHA256=([0-9a-f]{64})\s+# (.*)$", table, re.M)
    assert m and "release asset 7z2606-linux-x64.tar.xz" in m.group(2)
    assert "TODO" not in table                                                         # every row is pinned
    # npm publishes the integrity as base64; the table holds it as hex, and its comment quotes the published form's start
    sri = base64.b64encode(bytes.fromhex(_setting("DEVCONTAINER_CLI_SHA512"))).decode()
    assert re.search(r"\(sha512-([A-Za-z0-9+/]+)\.\.\.\)", table).group(1) == sri[:len("KrrvqwpO")]


def test_each_download_is_checked_before_anything_is_put_in_place():
    fetch = SCRIPT.split("fetch() {", 1)[1].split("\n}\n", 1)[0]
    assert '--check --quiet --strict' in fetch and "exit 1" in fetch and "--proto '=https'" in fetch
    assert fetch.index("curl ") < fetch.index("--check --quiet --strict")
    tools = SCRIPT.split("install_tools() {", 1)[1].split("\n}\n", 1)[0]
    for sum_name, placed in (("UV_SHA256", 'run install -D -m 755 "$work/uv-x86_64-unknown-linux-gnu/uv" "$LOCAL_BIN/uv"'),
                             ("DEVCONTAINER_CLI_SHA512", 'run mv "$work/cli/package" "$CLI_DIR"')):
        assert tools.index(f'"${sum_name}"') < tools.index(placed), sum_name
    # buildx and sops through release_file, age, 7zz and gh through archive_bin: each helper fetches, so checks, before it puts anything in place
    for helper, placed in (("release_file", 'run install -D -m 755 "$work/$1" "$5"'), ("archive_bin", 'run install -D -m 755 "$dir/$inner$tool" "$LOCAL_BIN/$tool"')):
        body = SCRIPT.split(f"{helper}() {{", 1)[1].split("\n}\n", 1)[0]
        assert body.index("fetch ") < body.index(placed), helper
    assert 'release_file buildx "v$BUILDX_VERSION" "$BUILDX_URL" "$BUILDX_SHA256" "$PLUGIN"' in tools
    assert 'release_file sops "$SOPS_VERSION" "$SOPS_URL" "$SOPS_SHA256" "$SOPS_BIN"' in tools
    assert 'archive_bin "$AGE_URL" "$AGE_SHA256" age.tar.gz age/ age age-keygen' in tools
    assert 'archive_bin "$GH_URL" "$GH_SHA256" gh.tar.gz "gh_${GH_VERSION}_linux_amd64/bin/" gh' in SCRIPT.split("gh_tool() {", 1)[1].split("\n}\n", 1)[0]
    backups = SCRIPT.split("backup_tools() {", 1)[1].split("\n}\n", 1)[0]                # the role svc's two
    assert 'archive_bin "$SEVEN_ZIP_URL" "$SEVEN_ZIP_SHA256" 7z.tar.xz "" 7zz' in backups and 'SEVEN_ZIP_BIN="$LOCAL_BIN/7zz"' in SCRIPT
    for sum_name, placed in (("RCLONE_SHA256", 'run install -D -m 755 "$work/rclone/usr/bin/rclone" "$RCLONE_BIN"'),
                             ("RESTIC_SHA256", 'run install -D -m 755 "$work/restic" "$RESTIC_BIN"')):
        assert backups.index(f'"${sum_name}"') < backups.index(placed), sum_name


def test_restics_row_is_the_releases_bz2_and_its_pin_is_whole_or_open():
    """Decision 0071: restic's GitHub release binary, checked against the release's SHA256SUMS. The pin is the Lead's to fill in (#530, Pins):
    until it is, both values are empty and backup_tools installs nothing of restic; a half-filled pin is refused here."""
    table = SCRIPT[SCRIPT.index("# ---- the pinned tools"):SCRIPT.index("\nBUDGET_GB=")]
    assert _setting("RESTIC_URL") == "https://github.com/restic/restic/releases/download/v$RESTIC_VERSION/restic_${RESTIC_VERSION}_linux_amd64.bz2"
    version = re.search(r"^RESTIC_VERSION=(\S*)", table, re.M).group(1)
    m = re.search(r"^RESTIC_SHA256=(\S*)\s+# (.*)$", table, re.M)
    assert m and "SHA256SUMS" in m.group(2)
    assert (version, m.group(1)) == ("", "") or (re.fullmatch(r"\d+\.\d+\.\d+", version) and re.fullmatch(r"[0-9a-f]{64}", m.group(1)))
    assert 'RESTIC_BIN="$LOCAL_BIN/restic"' in SCRIPT
    profiles = (REPO / "conf" / "deploy" / "restic" / "profiles.yaml").read_text(encoding="utf-8")
    assert 'restic-binary: "{{ .Env.HOME }}/.local/bin/restic"' in profiles                     # the binary resticprofile runs is the one put there


def test_flyway_is_pinned_checked_before_it_is_unpacked_and_installed_for_the_role_svc_only():
    table = SCRIPT[SCRIPT.index("# ---- the pinned tools"):SCRIPT.index("\nBUDGET_GB=")]
    assert _setting("FLYWAY_VERSION") == "13.13.0"
    assert _setting("FLYWAY_URL") == ("https://github.com/flyway/flyway/releases/download/flyway-$FLYWAY_VERSION/"
                                      "flyway-commandline-$FLYWAY_VERSION-linux-x64.tar.gz")
    m = re.search(r"^FLYWAY_SHA256=([0-9a-f]{64})\s+# (.*)$", table, re.M)
    assert m and "flyway-commandline-13.13.0-linux-x64.tar.gz" in m.group(2)
    assert m.group(1) == "f803cf630f721446877b0b8ad5cd15742cbc856560f8ec96e415abc3be53d97e"      # #761's Dockerfile stage, 13c6632b
    tool = SCRIPT.split("flyway_tool() {", 1)[1].split("\n}\n", 1)[0]
    assert 'unpack_tool flyway "$FLYWAY_VERSION" "$FLYWAY_URL" "$FLYWAY_SHA256" "$FLYWAY_DIR" 1 flyway' in tool   # checked, then unpacked
    assert "REDGATE_DISABLE_TELEMETRY=true exec" in tool and 'put_wrapper flyway "$FLYWAY_BIN" "$wrapper"' in tool
    tools = SCRIPT.split("install_tools() {", 1)[1].split("\n}\n", 1)[0]
    assert 'if [ "$role" = svc ]; then flyway_tool; fi' in tools


@needs_bash
def test_flyway_is_unpacked_once_with_its_pin_and_a_second_run_changes_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    payload = tmp_path / "flyway.tar.gz"
    payload.write_bytes(b"a stand-in for Flyway's archive\n")
    pin = hashlib.sha256(payload.read_bytes()).hexdigest()

    def flyway_tool(sha):
        script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=svc\nwork="$(mktemp -d)"\nstamp=T\nFLYWAY_SHA256={sha}\n'
                  f'curl() {{ while [ "$1" != -o ]; do shift; done; cp "{payload.as_posix()}" "$2"; echo "$2" >> "$HOME/fetched"; }}\n'
                  'tar() { printf \'#!/bin/sh\\necho Flyway\\n\' > "$4/flyway"; chmod 755 "$4/flyway"; }\n'
                  'flyway_tool\nprintf "failed: %s\\n" "${failed[@]}"\n')
        return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)

    folder, wrapper = home / ".local" / "opt" / "flyway-13.13.0", home / ".local" / "bin" / "flyway"
    r = flyway_tool("0" * 64)
    assert r.returncode == 1 and "flyway.tar.gz: its sha256 is not the pinned one; nothing was installed" in r.stderr
    assert not folder.exists() and not wrapper.exists()
    r = flyway_tool(pin)
    assert r.returncode == 0 and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert (folder / "flyway").is_file() and (folder / ".pgdt-sha256").read_text(encoding="utf-8").strip() == pin
    assert f"exec '{folder.as_posix()}/flyway'" in wrapper.read_text(encoding="utf-8")
    r = flyway_tool(pin)
    assert r.returncode == 0 and "ok: flyway 13.13.0" in r.stdout and "+ " not in r.stdout, r.stdout
    assert len((home / "fetched").read_text(encoding="utf-8").splitlines()) == 2                 # in place: nothing fetched again


PGDG_INDEX = "https://apt-archive.postgresql.org/pub/repos/apt/dists/jammy-pgdg-archive/main/binary-amd64/Packages"


def test_psql_is_pgdgs_16_client_pinned_from_its_packages_index_checked_before_it_is_unpacked_and_installed_for_the_role_svc_only():
    """#559: the production estimate as pgdt_engine reaches the warehouse over DT_DSN, where dt/db/client.py runs the psql on PATH. The
    client is PostgreSQL 16's (the warehouse's major) and its libpq of the same build: the PostgreSQL project's .deb files for Ubuntu 22.04,
    from apt-archive (every version kept), each sha256 the archive's Packages index line for that file."""
    table = SCRIPT[SCRIPT.index("# ---- the pinned tools"):SCRIPT.index("\nBUDGET_GB=")]
    version = _setting("PSQL_VERSION")
    assert re.fullmatch(r"16\.\d+-\d+\.pgdg22\.04\+\d+", version), version
    assert _setting("PSQL_URL") == ("https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/postgresql-16/"
                                    "postgresql-client-16_${PSQL_VERSION}_amd64.deb")
    assert _setting("LIBPQ_URL") == "https://apt-archive.postgresql.org/pub/repos/apt/pool/16/p/postgresql-16/libpq5_${PSQL_VERSION}_amd64.deb"
    for name, file in (("PSQL_SHA256", f"postgresql-client-16_{version}_amd64.deb"), ("LIBPQ_SHA256", f"libpq5_{version}_amd64.deb")):
        m = re.search(rf"^{name}=([0-9a-f]{{64}})\s+# (.*)$", table, re.M)
        assert m and m.group(2) == f"{file} in {PGDG_INDEX}", name                # the file the URL names, and where its digest is published
    tool = SCRIPT.split("psql_tool() {", 1)[1].split("\n}\n", 1)[0]
    assert (tool.index('fetch "$PSQL_URL" "$work/psql.deb" sha256 "$PSQL_SHA256"') < tool.index('dpkg-deb -x "$work/psql.deb"')
            < tool.index('run mv "$work/psql" "$PSQL_DIR"'))
    assert tool.index('fetch "$LIBPQ_URL" "$work/libpq.deb" sha256 "$LIBPQ_SHA256"') < tool.index('dpkg-deb -x "$work/libpq.deb"')
    assert tool.index("command -v dpkg-deb") < tool.index("fetch ")                                  # no unpacker, no download
    assert '"$(cat "$PSQL_DIR/.pgdt-sha256" 2> /dev/null)" = "$PSQL_SHA256 $LIBPQ_SHA256"' in tool   # the same pins again: nothing fetched
    assert 'put_wrapper psql "$PSQL_BIN" "$wrapper"' in tool and 'export LD_LIBRARY_PATH' in tool
    assert 'PSQL_DIR="$HOME/.local/opt/psql-$PSQL_VERSION"' in SCRIPT and 'PSQL_BIN="$LOCAL_BIN/psql"' in SCRIPT
    tools = SCRIPT.split("install_tools() {", 1)[1].split("\n}\n", 1)[0]
    assert 'if [ "$role" = svc ]; then psql_tool; fi' in tools
    client = (REPO / "dt" / "db" / "client.py").read_text(encoding="utf-8")
    assert 'shutil.which("psql")' in client                                                         # the psql it runs is the one on PATH


@needs_bash
def test_psql_is_unpacked_once_with_its_pins_started_by_its_wrapper_with_its_libpq_and_a_second_run_changes_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    payloads = {"psql": tmp_path / "psql.deb", "libpq": tmp_path / "libpq.deb"}
    for name, path in payloads.items():
        path.write_bytes(f"a stand-in for the {name} .deb\n".encode())
    pins = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in payloads.items()}

    def psql_tool(psql_pin, libpq_pin, says="psql (PostgreSQL) 16.16 (Ubuntu 16.16-1.pgdg22.04+1)"):
        script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=svc\nwork="$(mktemp -d)"\nstamp=T\n'
                  f'PSQL_SHA256={psql_pin}\nLIBPQ_SHA256={libpq_pin}\n'
                  'curl() { while [ "$1" != -o ]; do shift; done; case "$3" in '
                  f'*postgresql-client-16_*) cp "{payloads["psql"].as_posix()}" "$2" ;; *libpq5_*) cp "{payloads["libpq"].as_posix()}" "$2" ;; esac; '
                  'echo "$2" >> "$HOME/fetched"; }\n'
                  'dpkg-deb() { case "$2" in '
                  '*psql.deb) mkdir -p "$3/usr/lib/postgresql/16/bin"; '
                  f'printf \'#!/bin/sh\\nif [ "$1" = --version ]; then echo "{says}"; else echo "LD=$LD_LIBRARY_PATH args=$*"; fi\\n\' '
                  '> "$3/usr/lib/postgresql/16/bin/psql"; chmod 755 "$3/usr/lib/postgresql/16/bin/psql" ;; '
                  '*libpq.deb) mkdir -p "$3/usr/lib/x86_64-linux-gnu"; echo libpq > "$3/usr/lib/x86_64-linux-gnu/libpq.so.5" ;; esac; }\n'
                  'psql_tool\nprintf "failed: %s\\n" "${failed[@]}"\n')
        return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)

    folder, wrapper = home / ".local" / "opt" / "psql-16.16-1.pgdg22.04+1", home / ".local" / "bin" / "psql"
    r = psql_tool(pins["psql"], "0" * 64)
    assert r.returncode == 1 and "libpq.deb: its sha256 is not the pinned one; nothing was installed" in r.stderr
    assert not folder.exists() and not wrapper.exists()
    r = psql_tool(pins["psql"], pins["libpq"])
    assert r.returncode == 0 and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert "ok: " in r.stdout and "says psql (PostgreSQL) 16.16 (Ubuntu" in r.stdout                  # it started, through the wrapper
    assert (folder / "usr" / "lib" / "x86_64-linux-gnu" / "libpq.so.5").is_file()
    assert (folder / ".pgdt-sha256").read_text(encoding="utf-8").strip() == f"{pins['psql']} {pins['libpq']}"
    text = wrapper.read_text(encoding="utf-8")
    assert "/.local/opt/psql-16.16-1.pgdg22.04+1/usr/lib/postgresql/16/bin/psql' \"$@\"" in text and "export LD_LIBRARY_PATH" in text
    ran = subprocess.run([BASH, wrapper.as_posix(), "-c", "select 1"], capture_output=True, text=True,
                         env=dict(os.environ, LD_LIBRARY_PATH="/elsewhere"), timeout=30)
    assert re.fullmatch(r"LD=\S+/\.local/opt/psql-16\.16-1\.pgdg22\.04\+1/usr/lib/x86_64-linux-gnu:/elsewhere args=-c select 1\n", ran.stdout), ran
    r = psql_tool(pins["psql"], pins["libpq"])
    assert r.returncode == 0 and "ok: psql 16.16-1.pgdg22.04+1" in r.stdout and "+ " not in r.stdout, r.stdout
    assert len((home / "fetched").read_text(encoding="utf-8").splitlines()) == 4                 # in place: nothing fetched again
    (folder / ".pgdt-sha256").unlink()                                                            # a build that does not start here is named
    r = psql_tool(pins["psql"], pins["libpq"], says="psql: error while loading shared libraries: libldap-2.5.so.0")
    assert r.returncode == 0 and "failed: psql: " in r.stdout and "does not start as psql 16.16" in r.stdout, r.stdout
    wrapper.write_text("#!/bin/sh\nexec /usr/bin/psql \"$@\"\n", encoding="utf-8")                # a psql this script did not write is left as it is
    r = psql_tool(pins["psql"], pins["libpq"])
    assert "failed: psql: " in r.stdout and "is not this script's" in r.stdout and "/usr/bin/psql" in wrapper.read_text(encoding="utf-8")


OBS_TOOLS = {"prometheus": ("PROMETHEUS", "https://github.com/prometheus/prometheus/releases/download/v$PROMETHEUS_VERSION/"
                                          "prometheus-$PROMETHEUS_VERSION.linux-amd64.tar.gz", "sha256sums.txt", "1"),
             "otelcol-contrib": ("OTELCOL", "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/"
                                            "v$OTELCOL_VERSION/otelcol-contrib_${OTELCOL_VERSION}_linux_amd64.tar.gz",
                                 "_linux_amd64.tar.gz.sha256", "0"),  # since 0.16x the release ships one .sha256 per asset
             "grafana": ("GRAFANA", "https://dl.grafana.com/grafana/release/$GRAFANA_VERSION/"
                                    "grafana_${GRAFANA_VERSION}_47910217634_linux_amd64.tar.gz", "_linux_amd64.tar.gz.sha256", "1")}
OBS_BINARY = {"prometheus": "prometheus", "otelcol-contrib": "otelcol-contrib", "grafana": "bin/grafana"}   # what each unit runs


def test_prometheus_otelcol_and_grafana_are_pinned_from_their_published_checksums_or_not_at_all_and_installed_for_the_role_svc_only():
    """Decision 0058's three binaries: the official release archives, each sha256 copied from that release's own checksums file. A
    row with no version or no sha256 installs nothing (the stop rule of #482: never a binary without a published checksum)."""
    table = SCRIPT[SCRIPT.index("# ---- the pinned tools"):SCRIPT.index("\nBUDGET_GB=")]
    for name, (prefix, url, source, strip) in OBS_TOOLS.items():
        assert _setting(f"{prefix}_URL") == url, name
        version = re.search(rf"^{prefix}_VERSION=(\S*)", table, re.M).group(1)
        m = re.search(rf"^{prefix}_SHA256=([0-9a-f]*)\s+# (.*)$", table, re.M)
        assert m and source in m.group(2), name
        assert (version, m.group(1)) == ("", "") or (re.fullmatch(r"\d+\.\d+\.\d+", version) and len(m.group(1)) == 64), name
        assert (f'unpack_tool {name} "${prefix}_VERSION" "${prefix}_URL" "${prefix}_SHA256" "$HOME/.local/lib/pgdt/{name}" {strip} '
                f'{OBS_BINARY[name]}') in SCRIPT, name
        assert f"%h/.local/lib/pgdt/{name}/{OBS_BINARY[name]} " in "".join(SVC_UNITS.values()), name   # where the units run them
    unpack = SCRIPT.split("unpack_tool() {", 1)[1].split("\n}\n", 1)[0]
    assert unpack.index('if [ -z "$version" ] || [ -z "$sha" ]; then') < unpack.index("fetch ")      # no pin, no download
    assert unpack.index('fetch "$url" "$work/$name.tar.gz" sha256 "$sha"') < unpack.index("tar -xzf") < unpack.index('run mv "$work/$name" "$dir"')
    tools = SCRIPT.split("install_tools() {", 1)[1].split("\n}\n", 1)[0]
    assert 'if [ "$role" = svc ]; then observability_tools; fi' in tools


@needs_bash
def test_an_observability_tool_is_unpacked_once_with_its_pin_and_an_unpinned_one_is_refused(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    payload = tmp_path / "prometheus.tar.gz"
    payload.write_bytes(b"a stand-in for Prometheus's archive\n")
    pin = hashlib.sha256(payload.read_bytes()).hexdigest()

    def unpack(version, sha):
        script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=svc\nwork="$(mktemp -d)"\nstamp=T\n'
                  f'curl() {{ while [ "$1" != -o ]; do shift; done; cp "{payload.as_posix()}" "$2"; echo "$2" >> "$HOME/fetched"; }}\n'
                  'tar() { printf \'#!/bin/sh\\necho prometheus\\n\' > "$4/prometheus"; chmod 755 "$4/prometheus"; }\n'
                  f'unpack_tool prometheus "{version}" "$PROMETHEUS_URL" "{sha}" "$HOME/.local/lib/pgdt/prometheus" 1 prometheus\n'
                  'printf "failed: %s\\n" "${failed[@]}"\n')
        return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)

    folder = home / ".local" / "lib" / "pgdt" / "prometheus"
    r = unpack("", "")
    assert r.returncode == 0 and "failed: prometheus: this script's table has no pinned version and sha256" in r.stdout
    assert "+ download" not in r.stdout and not folder.exists()
    r = unpack("3.0.0", "0" * 64)
    assert r.returncode == 1 and "prometheus.tar.gz: its sha256 is not the pinned one; nothing was installed" in r.stderr and not folder.exists()
    r = unpack("3.0.0", pin)
    assert r.returncode == 0 and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert (folder / "prometheus").is_file() and (folder / ".pgdt-sha256").read_text(encoding="utf-8").strip() == pin
    r = unpack("3.0.0", pin)
    assert r.returncode == 0 and "ok: prometheus 3.0.0" in r.stdout and "+ " not in r.stdout, r.stdout
    assert len((home / "fetched").read_text(encoding="utf-8").splitlines()) == 2                 # in place: nothing fetched again


def test_the_uv_pin_is_the_wsl_installers_and_the_sandboxs():
    wsl = (REPO / "orchestration" / "wsl" / "install_linux_env.sh").read_text(encoding="utf-8")
    dockerfile = (REPO / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    assert f"\nUV_VERSION={_setting('UV_VERSION')}\n" in wsl
    assert f"ghcr.io/astral-sh/uv:{_setting('UV_VERSION')}" in dockerfile


def test_the_modules_are_the_egress_allowlists():
    allowlist = (REPO / ".devcontainer" / "egress-allowlist.sh").read_text(encoding="utf-8")
    assert re.search(r'^MODULES="ip_set xt_set"', SCRIPT, re.M)
    assert "ip_set and xt_set modules" in allowlist and "ipset create" in allowlist


# ---- the units it installs: conf/deploy/systemd/common and conf/deploy/host_tasks.yaml user_host_services


def test_each_role_installs_its_declared_services_and_the_common_and_role_unit_files_and_enables_the_timers_with_install():
    for role in ht.HOST_ROLES:
        assert _role_list("ROLE_UNITS", role) == list(ht.user_host_units(DECLARED, role)), role
    assert sorted(COMMON_FILES) == ["pgdt-disk-budget.service", "pgdt-disk-budget.timer", "pgdt-docker-hygiene.service", "pgdt-docker-hygiene.timer"]
    assert not set(SVC_UNITS) & (SERVICE_UNITS | {"pgdt-runner-scaler.service"})          # the user account's services stay its own
    installer = SCRIPT.split("install_units() {", 1)[1].split("\n}\n", 1)[0]
    assert 'for unit in ${ROLE_UNITS[$role]}; do' in installer and 'for file in "$units"/{common,$role}/pgdt-*; do' in installer
    assert """for unit in $(grep -lx '\\[Install\\]' "$units"/{common,$role}/*.timer""" in installer   # each timer file with [Install] (decision 0079)
    assert "ROLE_TIMERS" not in SCRIPT                                                      # and no list beside the files


def test_the_script_installs_exactly_the_declared_units_and_each_parses():
    units = _role_list("ROLE_UNITS", "user")
    assert units == list(ht.user_host_units(DECLARED))
    for unit, text in {**HOST_UNITS, **STG_UNITS}.items():
        parsed = _sections(text)
        if unit.endswith(".timer"):
            assert unit[:-len(".timer")] + ".service" in HOST_UNITS, unit
            timer = dict(parsed["Timer"])
            assert timer["Persistent"] == "true" and re.fullmatch(r"\*-\*-\* \d\d:\d\d:00 Asia/Tokyo|hourly", timer["OnCalendar"]), unit
            assert parsed["Install"] == [("WantedBy", "timers.target")], unit
        elif unit in SERVICE_UNITS | STG_SERVICES:                                    # a long-running service: restarted on failure
            service = parsed["Service"]
            assert ("Type", "simple") in service and ("Restart", "on-failure") in service, unit
            assert len([v for k, v in service if k == "ExecStart"]) == 1, unit
            assert parsed["Install"] == [("WantedBy", "default.target")], unit
        else:
            service = parsed["Service"]
            assert ("Type", "oneshot") in service and [v for k, v in service if k == "ExecStart"], unit
            assert "Install" not in parsed, unit                        # a service runs from its timer alone
    assert "liveness_ping" not in "".join(COMMON_FILES.values())        # no Healthchecks check pings the housekeeping timers yet


def test_the_development_database_refresh_is_an_hourly_pull_of_the_role_user_that_needs_a_live_copy():
    """#1355: the development account picks up the restore drill's dump within the hour; the role stg (pgdt-stg) installs no refresh."""
    assert sorted(USER_FILES) == ["pgdt-dev-db-refresh.service", "pgdt-dev-db-refresh.timer"]
    service, timer = _sections(USER_FILES["pgdt-dev-db-refresh.service"]), _sections(USER_FILES["pgdt-dev-db-refresh.timer"])
    assert ("ConditionPathExists", "%h/.config/pgdt/dev-db/live") in service["Unit"]
    s = dict(service["Service"])
    assert s["ExecStart"] == "/usr/bin/python3 db/archive_warehouse.py devdb pull" and s["Type"] == "oneshot"
    assert s["WorkingDirectory"] == "%h/pgdt/repo" and s["Environment"] == "DOCKER_HOST=unix://%t/docker.sock"
    assert (s["Nice"], s["IOSchedulingClass"], s["TimeoutStartSec"]) == ("10", "idle", "10h")
    assert dict(timer["Timer"]) == {"OnCalendar": "hourly", "Persistent": "true"} and timer["Install"] == [("WantedBy", "timers.target")]


def test_the_svc_deploy_runner_is_a_service_of_svc_alone_and_no_timer_deploys_or_fetches():
    """Decision 0073: the runner is a long-running service of runsvc.sh with the account's rootless Docker, installed by svc alone. Its
    outbound long poll and GitHub's job queue are the polling half of the deploy, so no timer of any role deploys or fetches (the deploy
    job's own step fetches)."""
    svc = ht.user_host_units(DECLARED, "svc")
    runner = _sections(svc["pgdt-svc-runner.service"][1])["Service"]
    assert [v for k, v in runner if k == "ExecStart"] == ["%h/actions-runner/runsvc.sh"]
    assert ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in runner and ("Restart", "on-failure") in runner
    for role in ("user", "stg", "prd"):
        assert "pgdt-svc-runner.service" not in ht.user_host_units(DECLARED, role), role
    assert not [u for role in ht.HOST_ROLES for u in _role_list("ROLE_UNITS", role) if "fetch" in u or "reconcile" in u or "deploy" in u]


def test_the_origin_the_installer_accepts_is_the_one_checkout_clone_accepts():
    assert _setting("CLONE_ORIGIN") == ht.CLONE_ORIGIN_NAME


def test_docker_hygiene_is_dockers_own_prune_of_images_and_build_cache_never_a_volume_or_container():
    """The unit runs Docker's native prune commands with the account's rootless client, the same 24-hour age and 20 GB build cache budget as
    before (#879); no command names a volume, a container or `system prune`, and the image prune is never --all, so only dangling images are
    in reach and no tagged image, a recorded one among them (RUNBOOK, "Images are built once per merge"), is ever removed."""
    service = _sections(HOST_UNITS["pgdt-docker-hygiene.service"])["Service"]
    runs = [v for k, v in service if k == "ExecStart"]
    assert runs == ["%h/bin/docker image prune --force --filter until=24h --filter label!=org.opencontainers.image.revision",
                    "%h/bin/docker buildx prune --force --max-used-space 20gb"]
    assert not [r for r in runs if re.search(r"volume|\bcontainers?\b|system prune|--dry-run", r)]
    assert not [r for r in runs if {"--all", "-a"} & set(r.split())] and "orchestration" not in HOST_UNITS["pgdt-docker-hygiene.service"]
    assert ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in service
    row = next(line for line in (REPO / "RUNBOOK.md").read_text(encoding="utf-8").splitlines() if line.startswith("| `pgdt-docker-hygiene.timer` |"))
    for run in runs:                                                             # RUNBOOK's timer table names the very commands the unit runs
        assert run.replace("%h/bin/docker ", "docker ") in row, run


def test_the_disk_budget_unit_runs_this_script_with_its_default():
    service = _sections(HOST_UNITS["pgdt-disk-budget.service"])["Service"]
    assert ("Environment", f"PGDT_DISK_BUDGET_GB={_setting('BUDGET_GB')}") in service
    run = dict(service)["ExecStart"]
    assert run == "/bin/bash %h/pgdt/repo/orchestration/host/install_user_env.sh --disk-budget"
    assert (REPO / run.split("%h/pgdt/repo/", 1)[1].split()[0]).is_file()


# ---- the staging units (RUNBOOK, "Staging on ESI"): stg_host_services `staging`, installed by --role stg

STAGING = ("pgdt-stg-pubdb.service", "pgdt-stg-api.service", "pgdt-stg-web.service")
SECRETS = ("PUB_DB_PASSWORD", "PUB_API_RO_PASSWORD", "PUB_API_INTERNAL_PASSWORD", "PUB_LOG_W_PASSWORD", "PUB_SCENARIO_W_PASSWORD")


def _exec_start(unit):
    return next(v for k, v in _sections(STG_UNITS[unit])["Service"] if k == "ExecStart")


def test_the_staging_units_run_the_served_files_pins_and_publish_on_the_loopback_only():
    assert [u for u in STG_UNITS if u.startswith("pgdt-stg-")] == [*STAGING, "pgdt-stg-otelcol.service"]   # and its agent collector
    assert not [u for u in HOST_UNITS if u.startswith("pgdt-stg-")]                                     # the role user has none
    assert list(DECLARED[ht.STG_HOST_SERVICES]["staging"]["units"]) == list(STAGING)
    assert all(DECLARED[ht.STG_HOST_SERVICES]["staging"]["units"].get(u) for u in STAGING)
    for unit in STAGING:
        text, service = STG_UNITS[unit], _sections(STG_UNITS[unit])["Service"]
        assert ("EnvironmentFile", "%h/pgdt/staging/current.env") in service and ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in service
        run = _exec_start(unit)
        assert "%h/bin/docker run --pull never --rm --name " + unit[:-len(".service")] + " --network pgdt-stg " in run, unit
        assert text.count("docker run ") == text.count("docker run --pull never ") == 1, unit             # an image not in the store is an error
        assert "ExecStop=%h/bin/docker stop --time " in text and f" {unit[:-len('.service')]}\n" in text, unit
        assert not re.search(r"\bpgdt-(api|web|pubdb):", text) and "build" not in run, unit          # a pin from the served file, never a tag
        assert "0.0.0.0" not in text and "--network host" not in text and "--privileged" not in text, unit
        published = re.findall(r"(?:--publish|-p)[ =](\S+)", text)
        assert published == (["127.0.0.1:18443:8443"] if unit == "pgdt-stg-web.service" else []), unit
    assert _exec_start("pgdt-stg-web.service").endswith(' "$$PGDT_WEB_IMAGE"\'')
    web = STG_UNITS["pgdt-stg-web.service"]
    assert "ExecStartPre=%h/bin/docker volume inspect $PGDT_STG_BASEMAP_VOLUME\n" in web and '"$$PGDT_STG_BASEMAP_VOLUME":/srv/basemap:ro' in web
    assert _exec_start("pgdt-stg-api.service").endswith(' "$$PGDT_API_IMAGE"\'') and _exec_start("pgdt-stg-pubdb.service").endswith(' "$$PGDT_PUBDB_IMAGE"\'')
    pubdb = STG_UNITS["pgdt-stg-pubdb.service"]
    assert "ExecStartPre=%h/bin/docker volume inspect $PGDT_STG_PUB_VOLUME\n" in pubdb          # never an empty database on a volume docker would make
    assert '--volume "$$PGDT_STG_PUB_VOLUME":/var/lib/postgresql/data' in pubdb and "--network-alias pub-db" in pubdb


def test_no_secret_is_in_a_staging_units_text_and_each_reaches_docker_by_name_through_sops():
    for unit in STAGING:
        text = STG_UNITS[unit]
        for name in SECRETS:
            for m in re.finditer(name, text):
                before = text[max(0, m.start() - 2):m.start()]
                assert before == "$$", (unit, name)                                                  # a reference the shell expands, never a value
        assert not re.search(r"(?i)password\s*=\s*[^$\s\"]", text.replace("password=$$", "")), unit
        assert not re.search(r"(?m)^Environment=\w*(PASSWORD|DSN|SECRET|TOKEN)", text), unit
        assert "PGDT_PUB_DSN_RO=" not in text.replace('export PGDT_PUB_DSN_RO="', ""), unit
    for unit in ("pgdt-stg-pubdb.service", "pgdt-stg-api.service"):
        run = _exec_start(unit)
        assert run.startswith("%h/.local/bin/sops exec-env --same-process %h/.config/pgdt/staging.sops.env '"), unit
        assert ("Environment", "SOPS_AGE_KEY_FILE=%h/.config/sops/age/keys.txt") in _sections(STG_UNITS[unit])["Service"], unit
    assert "sops" not in STG_UNITS["pgdt-stg-web.service"]                                     # the proxy holds no secret
    api = _exec_start("pgdt-stg-api.service")
    for env, role in (("PGDT_PUB_DSN_RO", "pub_api_ro"), ("PGDT_PUB_DSN_INTERNAL", "pub_api_internal"), ("PGDT_PUB_DSN_LOG", "pub_log_w"),
                      ("PGDT_PUB_DSN_SCENARIO", "pub_scenario_w")):
        assert f" --env {env} " in api and f"user={role} password=$$" in api, env
    production = re.search(r"ExecStart=.*production\.sops\.env 'export PGDT_PUB_DSN_RO=.*", (REPO / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")).group(0)
    assert " --env PGDT_PUB_DSN_SCENARIO " in production and "user=pub_scenario_w password=$$PUB_SCENARIO_W_PASSWORD" in production   # and production's API
    assert "--env PGDT_AUDIT_PATH= --env PGDT_EXPORT_DIR=" in api                              # off, as on the Windows host's staging


@needs_bash
def test_the_staging_shells_hand_docker_names_and_keep_the_values_in_its_environment(tmp_path):
    """What sops exec-env (and, for the proxy, sh) runs, once systemd has made `$$` a `$` and `%h` the home: docker's arguments hold no value,
    its environment does, and the pins and volumes come from the served file's names."""
    _stub(tmp_path / "home" / "bin", "docker", 'printf "%s\\n" "$@" > "$HOME/argv"; env > "$HOME/env"\n')
    values = {name: f"value-{i}-{name.lower()}" for i, name in enumerate(SECRETS)}
    env = dict(os.environ, HOME=(tmp_path / "home").as_posix(), PGDT_STG_PUB_VOLUME="pgdt-stg-pub-grid-0.7.0",
               PGDT_STG_BASEMAP_VOLUME="pgdt-stg-basemap-grid-0.7.0", PGDT_WEB_IMAGE="pgdt-web@sha256:" + "c" * 64,
               PGDT_PUBDB_IMAGE="pgdt-pubdb@sha256:" + "a" * 64, PGDT_API_IMAGE="pgdt-api@sha256:" + "b" * 64, **values)
    command = shlex.split(_exec_start("pgdt-stg-web.service"))[-1].replace("$$", "$").replace("%h", (tmp_path / "home").as_posix())
    assert subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, timeout=30).returncode == 0
    argv = (tmp_path / "home" / "argv").read_text(encoding="utf-8").splitlines()
    assert argv[-1] == env["PGDT_WEB_IMAGE"] and "pgdt-stg-basemap-grid-0.7.0:/srv/basemap:ro" in argv and argv[1:3] == ["--pull", "never"]
    for unit in ("pgdt-stg-pubdb.service", "pgdt-stg-api.service"):
        command = shlex.split(_exec_start(unit))[-1].replace("$$", "$").replace("%h", (tmp_path / "home").as_posix())
        r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, timeout=30)
        assert r.returncode == 0, r.stderr
        argv = (tmp_path / "home" / "argv").read_text(encoding="utf-8").splitlines()
        seen = (tmp_path / "home" / "env").read_text(encoding="utf-8")
        assert not [v for v in values.values() if any(v in a for a in argv)], unit
        assert argv[-1] in (env["PGDT_PUBDB_IMAGE"], env["PGDT_API_IMAGE"]), unit
        if unit == "pgdt-stg-pubdb.service":
            assert f"POSTGRES_PASSWORD={values['PUB_DB_PASSWORD']}" in seen and "pgdt-stg-pub-grid-0.7.0:/var/lib/postgresql/data" in argv
        else:
            assert f"PGDT_PUB_DSN_LOG=host=pub-db port=5432 dbname=pgdt_pub user=pub_log_w password={values['PUB_LOG_W_PASSWORD']}" in seen
            assert f"PGDT_PUB_DSN_SCENARIO=host=pub-db port=5432 dbname=pgdt_pub user=pub_scenario_w password={values['PUB_SCENARIO_W_PASSWORD']}" in seen


def _sops_rule(home, key_mode=None):
    """sops_rule, sourced, in a temporary HOME whose age-keygen is a stand-in that prints a recipient."""
    _stub(home / ".local" / "bin", "age-keygen", '[ "$1" = -y ] && echo age1pq1standinrecipient\n')
    if key_mode is not None:
        key = home / ".config" / "sops" / "age" / "keys.txt"
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text("AGE-SECRET-KEY-PQ-1STANDIN\n", encoding="utf-8")
        key.chmod(key_mode)
    script = f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nsops_rule\nprintf "failed: %s\\n" "${{failed[@]}}"\n'
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)


@needs_bash
def test_with_no_age_key_the_installer_writes_no_sops_rule_and_makes_no_key(tmp_path):
    home = tmp_path / "home"
    r = _sops_rule(home)
    assert r.returncode == 0 and "note: no age key at " in r.stdout and "failed: \n" in r.stdout
    assert not (home / ".config" / "pgdt" / ".sops.yaml").exists() and not (home / ".config" / "sops").exists()


@pytest.mark.skipif(os.name != "posix" or BASH is None, reason="file modes are POSIX's")
def test_the_sops_rule_names_the_keys_public_recipient_and_a_key_others_may_read_is_refused(tmp_path):
    home = tmp_path / "home"
    r = _sops_rule(home, 0o644)
    assert "chmod 600" in r.stdout and not (home / ".config" / "pgdt" / ".sops.yaml").exists()
    r = _sops_rule(home, 0o600)
    assert r.returncode == 0 and "failed: \n" in r.stdout, r.stdout + r.stderr
    rule = yaml.safe_load((home / ".config" / "pgdt" / ".sops.yaml").read_text(encoding="utf-8"))
    assert rule == {"creation_rules": [{"path_regex": r"(^|/)[^/]+\.sops\.env$", "age": "age1pq1standinrecipient"}]}
    assert "AGE-SECRET-KEY" not in (home / ".config" / "pgdt" / ".sops.yaml").read_text(encoding="utf-8")
    assert re.search(r"(^|/)[^/]+\.sops\.env$", "/home/u/.config/pgdt/staging.sops.env")


# ---- --check against a stand-in host


def _stub(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("#!/usr/bin/env bash\n" + text, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)


def _tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def _stand_in(tmp_path, linger=True, ids=True, modules=("ip_set",)):
    """(env, user): a HOME with rootless Docker's binary and uv 0.12.13 in place and nvm's Node 24; stand-ins for id, uname, systemctl (no
    unit enabled or active; any other call fails the run) and curl (any call fails the run); and the host's files under PGDT_HOST_ROOT."""
    stubs, home, host = tmp_path / "stubs", tmp_path / "home", tmp_path / "host"
    _stub(stubs, "id", 'case "$1" in -u) echo 1000 ;; -un) echo dev ;; *) exit 1 ;; esac\n')   # Git Bash puts its own id first: see user
    _stub(stubs, "uname", 'echo x86_64\n')
    _stub(stubs, "systemctl", 'case "$2" in is-enabled|is-active) exit 3 ;; esac; echo "systemctl $* was called" >&2; exit 99\n')
    _stub(stubs, "curl", 'echo "curl $* was called" >&2; exit 99\n')
    _stub(home / "bin", "docker", 'case "$1" in info) echo \'["name=seccomp,profile=builtin","name=rootless","name=cgroupns"]\' ;; *) exit 1 ;; esac\n')
    _stub(home / ".local" / "bin", "uv", 'echo "uv 0.12.13"\n')
    _stub(home / ".nvm" / "versions" / "node" / "v24.11.0" / "bin", "node", "exit 0\n")
    env = dict(os.environ, HOME=home.as_posix(), PATH=stubs.as_posix() + os.pathsep + os.environ["PATH"], PGDT_HOST_ROOT=host.as_posix(),
               PGDT_PYTHON=pathlib.Path(sys.executable).as_posix(), XDG_RUNTIME_DIR=(tmp_path / "run").as_posix())
    env.pop("NVM_DIR", None)
    env.pop("PGDT_DISK_BUDGET_GB", None)
    user = subprocess.run([BASH, "-c", "id -un"], capture_output=True, text=True, env=env, timeout=30).stdout.strip()
    assert user
    (host / "etc").mkdir(parents=True)
    if ids:
        for f in ("subuid", "subgid"):
            (host / "etc" / f).write_text(f"other:100000:65536\n{user}:165536:65536\n", encoding="utf-8", newline="\n")
    if linger:
        (host / "var" / "lib" / "systemd" / "linger").mkdir(parents=True)
        (host / "var" / "lib" / "systemd" / "linger" / user).write_text("", encoding="utf-8")
    for m in modules:
        (host / "sys" / "module" / m).mkdir(parents=True)
    return env, user


def _run(env, *args):
    return subprocess.run([BASH, SCRIPT_PATH.as_posix(), *args], capture_output=True, text=True, env=env, timeout=180)


@needs_bash
def test_check_reports_every_change_and_makes_none(tmp_path):
    env, user = _stand_in(tmp_path)
    home = tmp_path / "home"
    before = _tree(home)
    r = _run(env, "--check")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "was called" not in r.stderr                                    # no download, no systemctl but is-enabled and is-active
    assert _tree(home) == before                                           # nothing written into the account
    out = r.stdout
    assert "+ download https://github.com/docker/buildx/releases/download/v0.39.1/buildx-v0.39.1.linux-amd64, then check its sha256" in out
    assert "+ download https://registry.npmjs.org/@devcontainers/cli/-/cli-0.91.0.tgz, then check its sha512" in out
    assert "+ download https://github.com/getsops/sops/releases/download/v3.13.3/sops-v3.13.3.linux.amd64, then check its sha256" in out
    assert "+ download https://github.com/FiloSottile/age/releases/download/v1.4.0/age-v1.4.0-linux-amd64.tar.gz, then check its sha256" in out
    assert "note: no age key at " in out and ".sops.yaml" not in out                          # no key, no rule: this script never makes a key
    assert "ok: uv 0.12.13" in out and "uv-x86_64-unknown-linux-gnu.tar.gz" not in out     # uv is there: never fetched
    assert "rclone" not in out and "7zz" not in out                                       # the backups' tools are the role svc's
    assert "prometheus" not in out and "otelcol-contrib" not in out                       # and so are the metrics store's binaries
    assert "summary (check, role user):" in out
    for unit in HOST_UNITS:
        assert re.search(rf"^\+ install -D -m 644 \S+ \S+/home/\.config/systemd/user/{re.escape(unit)}$", out, re.M), unit
    assert "pgdt-stg-" not in out                                          # staging's units are the role stg's (#497)
    assert "+ systemctl --user daemon-reload" in out
    for timer in ("pgdt-docker-hygiene.timer", "pgdt-disk-budget.timer", "systemd-tmpfiles-clean.timer"):
        assert f"+ systemctl --user enable --now {timer}" in out
    for service in SERVICE_UNITS:                                          # written, never enabled or started by the installer
        assert service not in "".join(ln for ln in out.splitlines(keepends=True) if "systemctl" in ln), service
    assert re.search(r"^\+ mkdir -p \S+/home/pgdt/setup$", out, re.M) and "is not a git clone" in out
    # the one item missing for an administrator, with its exact commands
    admin = out[out.index("an administrator must run, once"):].splitlines()[1:3]
    assert [a.strip() for a in admin] == [
        "sudo modprobe -a xt_set   # the agent sandbox's egress allowlist makes an ipset; then keep them across a restart:",
        "printf '%s\\n' xt_set | sudo tee /etc/modules-load.d/pgdt-egress-allowlist.conf"]
    assert f"ok: linger is on for {user}" in out and f"ok: /etc/subuid has a range for {user}" in out
    assert re.search(r"^--check: \d+ change\(s\) to make", out, re.M)


def _clone(home, origin, tag=None):
    """A git clone at ~/pgdt/repo with one commit, the given origin and, when `tag` is named, that tag at HEAD."""
    clone = home / "pgdt" / "repo"
    clone.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(clone)]
    for args in (["init", "-q"], ["remote", "add", "origin", origin], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    if tag:
        subprocess.run([*git, "tag", tag], check=True, capture_output=True)


@needs_bash
@pytest.mark.parametrize("origin,ok", [
    ("git@github.com:Zetrach-Solution/power-demand-digital-twin.git", True),
    ("https://github.com/Zetrach-Solution/power-demand-digital-twin", True),
    ("/srv/clones/power-demand-digital-twin", False),
    ("https://github.com/someone-else/power-demand-digital-twin.git", False)])
def test_step_4_prints_the_clones_origin_and_pinned_tag_and_fails_an_origin_that_is_not_githubs(tmp_path, origin, ok):
    env, _ = _stand_in(tmp_path)
    _clone(tmp_path / "home", origin, tag="data-platform-0.3.0")
    out = _run(env, "--check").stdout
    assert f"clone origin: {origin}; pinned tag: data-platform-0.3.0" in out
    fix = "git -C " + str(tmp_path / "home" / "pgdt" / "repo") + " remote set-url origin git@github.com:Zetrach-Solution/power-demand-digital-twin.git"
    assert (fix not in out) is ok, out
    assert ("pgdt/repo's origin is not GitHub's" in out) is not ok


@needs_bash
def test_a_clone_on_a_branch_has_no_pinned_tag(tmp_path):
    env, _ = _stand_in(tmp_path)
    _clone(tmp_path / "home", "git@github.com:Zetrach-Solution/power-demand-digital-twin.git")
    assert "pinned tag: none" in _run(env, "--check").stdout


@needs_bash
def test_check_names_every_administrator_command_when_nothing_is_there(tmp_path):
    env, user = _stand_in(tmp_path, linger=False, ids=False, modules=())
    r = _run(env, "--check")
    assert r.returncode == 1, r.stdout + r.stderr
    block = r.stdout[r.stdout.index("an administrator must run, once"):]
    assert f"sudo usermod --add-subuids <first>-<first+65535> --add-subgids <first>-<first+65535> {user}   # " in block
    assert f"sudo loginctl enable-linger {user}   # " in block
    assert "sudo modprobe -a ip_set xt_set" in block and "printf '%s\\n' ip_set xt_set | sudo tee /etc/modules-load.d/" in block


@needs_bash
def test_the_host_root_is_refused_by_a_run_that_changes_and_an_unknown_option_by_every_run(tmp_path):
    env, _ = _stand_in(tmp_path)
    home = tmp_path / "home"
    before = _tree(home)
    r = _run(env)
    assert r.returncode == 2 and "PGDT_HOST_ROOT is for --check only" in r.stderr and not r.stdout
    r = _run(env, "--all")
    assert r.returncode == 2 and r.stderr.startswith("usage:")
    assert _tree(home) == before


# ---- the tools step, sourced, with a stand-in download


def _install_buildx(home, payload, pin):
    """install_tools in a temporary HOME whose uv and age are in place and whose nvm has no Node; curl, a function here, copies `payload`
    wherever -o names, and BUILDX_SHA256 (and SOPS_SHA256, the next download of the same kind) is `pin`."""
    _stub(home / ".local" / "bin", "age", 'echo "v1.4.0"\n')
    _stub(home / ".local" / "bin", "age-keygen", "exit 0\n")
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nwork="$(mktemp -d)"\nBUILDX_SHA256={pin}\nSOPS_SHA256={pin}\n'
              f'curl() {{ while [ "$1" != -o ]; do shift; done; cp "{payload.as_posix()}" "$2"; }}\n'
              "install_tools\n")
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)
    return r


@needs_bash
def test_a_download_is_put_in_place_only_when_it_has_the_pinned_checksum_and_then_left_alone(tmp_path):
    home, payload = tmp_path / "home", tmp_path / "payload"
    _stub(home / ".local" / "bin", "uv", 'echo "uv 0.12.13"\n')
    payload.write_bytes(b"a stand-in for the buildx plugin\n")
    plugin = home / ".docker" / "cli-plugins" / "docker-buildx"
    r = _install_buildx(home, payload, "0" * 64)
    assert r.returncode == 1 and "its sha256 is not the pinned one; nothing was installed" in r.stderr and not plugin.exists()
    pin = hashlib.sha256(payload.read_bytes()).hexdigest()
    r = _install_buildx(home, payload, pin)
    assert r.returncode == 0, r.stdout + r.stderr
    assert plugin.read_bytes() == payload.read_bytes() and "+ install -D -m 755 " in r.stdout
    r = _install_buildx(home, payload, pin)
    assert r.returncode == 0 and "ok: buildx v0.39.1" in r.stdout and "+ download" not in r.stdout


# ---- the PATH step, sourced into a temporary HOME

UBUNTU_BASHRC = """\
# ~/.bashrc: executed by bash(1) for non-login shells.

# If not running interactively, don't do anything
case $- in
    *i*) ;;
      *) return;;
esac

alias ll='ls -alF'
"""


def _fix_path(home, times=1):
    env = dict(os.environ, HOME=home.as_posix())
    script = f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\n' + "fix_path\n" * times
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@needs_bash
def test_the_path_lines_go_above_the_interactive_return_once_and_a_second_run_changes_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text(UBUNTU_BASHRC, encoding="utf-8", newline="\n")
    first = _fix_path(home)
    text = (home / ".bashrc").read_text(encoding="utf-8")
    begin = next(line for line in text.splitlines() if line.startswith("# >>> pgdt PATH"))
    assert text.startswith(begin + "\n") and text.count(begin) == 1 and text.count("# <<< pgdt PATH") == 1
    assert text.index("# <<< pgdt PATH") < text.index("*) return;;") and text.endswith(UBUNTU_BASHRC)
    assert 'case ":$PATH:" in *":$HOME/bin:"*) ;; *) PATH="$HOME/bin:$PATH" ;; esac' in text
    assert list(home.glob(".bashrc.before_*")) and "+ cp -p " in first
    env_d = (home / ".config" / "environment.d" / "50-pgdt-path.conf").read_text(encoding="utf-8")
    assert re.fullmatch(r"PATH=(\S+/home)/bin:\1/\.local/bin:\$\{PATH\}", env_d.splitlines()[-1])     # the home as bash names it
    again = _fix_path(home, times=2)
    assert (home / ".bashrc").read_text(encoding="utf-8") == text and "+ " not in again
    assert again.count("ok: ") == 4


@needs_bash
def test_a_changed_block_is_replaced_where_it_stands_and_a_missing_bashrc_is_made(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    begin = re.search(r'^BEGIN="(.*)"$', SCRIPT, re.M).group(1).replace("$MARK", "orchestration/host/install_user_env.sh").replace("\\`", "`")
    old = f"# mine\n{begin}\nexport PATH=$HOME/old:$PATH\n# <<< pgdt PATH\n" + UBUNTU_BASHRC
    (home / ".bashrc").write_text(old, encoding="utf-8", newline="\n")
    _fix_path(home)
    text = (home / ".bashrc").read_text(encoding="utf-8")
    assert text.startswith("# mine\n" + begin + "\n") and "$HOME/old" not in text and text.count(begin) == 1 and text.endswith(UBUNTU_BASHRC)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _fix_path(fresh)
    assert (fresh / ".bashrc").read_text(encoding="utf-8").startswith(begin + "\n")


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a Linux bash")
def test_a_non_interactive_shell_gets_both_folders_once(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text(UBUNTU_BASHRC, encoding="utf-8", newline="\n")
    _fix_path(home)
    r = subprocess.run([shutil.which("bash"), "-c", '. "$HOME/.bashrc"; . "$HOME/.bashrc"; echo "$PATH"'], capture_output=True, text=True,
                       env={"HOME": home.as_posix(), "PATH": "/usr/bin:/bin"}, timeout=30)
    assert r.stdout.strip() == f"{home}/bin:{home}/.local/bin:/usr/bin:/bin"


# ---- --disk-budget


@needs_bash
def test_the_disk_budget_fails_over_the_budget_and_passes_under_it(tmp_path):
    home, root = tmp_path / "home", tmp_path / "docker-root"
    (home / "pgdt" / "setup").mkdir(parents=True)
    (home / "pgdt" / "setup" / "a").write_bytes(b"x" * 2000)
    root.mkdir()
    (root / "b").write_bytes(b"y" * 3000)
    _stub(home / "bin", "docker", f'[ "$1" = info ] && echo "{root.as_posix()}"\n')
    env = dict(os.environ, HOME=home.as_posix(), XDG_RUNTIME_DIR=(tmp_path / "run").as_posix())
    r = _run(dict(env, PGDT_DISK_BUDGET_GB="0"), "--disk-budget")
    assert r.returncode == 1 and r.stderr.startswith("OVER BUDGET: ") and f"Docker data root {root.as_posix()} " in r.stdout
    r = _run(dict(env, PGDT_DISK_BUDGET_GB="1"), "--disk-budget")
    assert r.returncode == 0 and re.search(r"total \d+\.\d GB of 1 GB$", r.stdout.strip()), r.stdout + r.stderr
    r = _run(dict(env, PGDT_DISK_BUDGET_GB="lots"), "--disk-budget")
    assert r.returncode == 2 and "not a whole number" in r.stderr


# ---- the data platform account pgdt-svc (to-do E13): conf/deploy/systemd/svc and svc_host_services, installed by --role svc

COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
BACKUPS = {"pgdt-warehouse-backup.service": [], "pgdt-offsite-backup.service": ["offsite"]}     # db/archive_warehouse.py's arguments


def _svc_exec(unit):
    return next(v for k, v in _sections(SVC_UNITS[unit])["Service"] if k == "ExecStart")


PITR = ("pgdt-warehouse-pitr-full", "pgdt-warehouse-pitr-diff", "pgdt-warehouse-pitr-incr", "pgdt-warehouse-pitr-check")
RESTIC = ("pgdt-airflow-db-restic", "pgdt-restic-check", "pgdt-lineage-restic")          # decision 0071: enabled, judged by pgdt-restic-fresh (#1992)
UNPINGED = (*RESTIC, "pgdt-airflow-restic-drill", "pgdt-offsite-check")                  # and the restic drill and #486's off-site copy check
WRITTEN_DISABLED = (*PITR, "pgdt-restore-drill", *UNPINGED[len(RESTIC):])
# No check of their own: the pgBackRest backups (warehouse-pitr-check-svc's freshness judge carries their outcome), the restic units
# (restic-svc's judge, pgdt-restic-fresh, carries theirs), the restic drill and the off-site copy check
PER_RUN = (*PITR[:3], *UNPINGED)


def test_the_svc_backups_are_enabled_and_the_pitr_timers_and_the_drill_are_written_disabled():
    # To-do E13's cut-over: the three backups of record run here; the pgBackRest timers (decision 0062) and the weekly restore drill, the
    # development database's source (#1355), are written disabled, for the Lead.
    for unit in SVC_TIMERS:
        stem = unit[:-len(".timer")]
        assert ("[Install]" in SVC_FILES[unit]) is (stem not in WRITTEN_DISABLED), unit                     # enabled by its [Install] (decision 0079)
        assert len(set(re.findall(r"liveness_ping\.py ([\w-]+)", SVC_FILES[stem + ".service"]))) == (0 if stem in PER_RUN else 1), unit
    calendar = {}
    for unit in sorted(SVC_TIMERS):
        parsed = _sections(SVC_UNITS[unit])
        timer = dict(parsed["Timer"])
        assert timer["Persistent"] == "true" and parsed.get("Install", [("WantedBy", "timers.target")]) == [("WantedBy", "timers.target")], unit
        calendar[unit] = [v for k, v in parsed["Timer"] if k == "OnCalendar"]
        service = _sections(SVC_UNITS[unit[:-len(".timer")] + ".service"])
        assert ("Type", "oneshot") in service["Service"] and "Install" not in service, unit
    assert calendar == {"pgdt-airflow-db-backup.timer": ["*-*-* 03:15:00 Asia/Tokyo"], "pgdt-offsite-backup.timer": ["*-*-* 04:00:00 Asia/Tokyo"],
                        "pgdt-restore-drill.timer": ["Sun *-*-* 06:00:00 Asia/Tokyo"], "pgdt-warehouse-backup.timer": ["*-*-* 02:00:00 Asia/Tokyo"],
                        "pgdt-warehouse-pitr-full.timer": ["Sat *-*-* 20:00:00 Asia/Tokyo"],
                        "pgdt-warehouse-pitr-diff.timer": ["Sun,Mon..Fri *-*-* 00:30:00 Asia/Tokyo"],
                        "pgdt-warehouse-pitr-incr.timer": ["*-*-* 08:30:00 Asia/Tokyo", "*-*-* 14:30:00 Asia/Tokyo", "Sun,Mon..Fri *-*-* 20:30:00 Asia/Tokyo"],
                        "pgdt-warehouse-pitr-check.timer": ["*-*-* *:20:00 Asia/Tokyo"],
                        "pgdt-airflow-db-restic.timer": ["*-*-* 03:45:00 Asia/Tokyo"], "pgdt-restic-check.timer": ["Sun *-*-* 05:00:00 Asia/Tokyo"],
                        "pgdt-airflow-restic-drill.timer": ["Sat *-*-01..07 06:00:00 Asia/Tokyo"],
                        "pgdt-lineage-restic.timer": ["*-*-* 04:15:00 Asia/Tokyo"], "pgdt-restic-fresh.timer": ["*-*-* 04:50:00 Asia/Tokyo"],
                        "pgdt-offsite-check.timer": ["Sat *-*-08..14 06:00:00 Asia/Tokyo"]}


OBSERVABILITY = ("pgdt-prometheus.service", "pgdt-otelcol.service", "pgdt-grafana.service")   # decision 0058's native binaries: no Docker


def test_every_svc_unit_reaches_the_accounts_rootless_docker_and_names_no_placeholder_or_setting():
    for unit, text in SVC_UNITS.items():
        assert not ht.PLACEHOLDER.search(text) and "0.0.0.0" not in text and "--network host" not in text, unit
        if unit in OBSERVABILITY:
            assert "docker" not in text.lower() and not ht.unit_environment(text), unit
        elif unit.endswith(".service") and unit not in HOST_UNITS:
            assert ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in _sections(text)["Service"], unit
            lineage = {"PGDT_LINEAGE"} if unit == "pgdt-airflow.service" else set()          # #1543: lineage on, whatever host.env says
            assert set(ht.unit_environment(text)) <= {"DOCKER_HOST", "PGDT_HOME", *lineage}, unit   # a host setting comes from the host env file


def test_the_svc_backups_run_archive_warehouse_from_the_clone_with_the_log_in_the_logs_folder():
    def args(run):
        words = run.split()
        out, skip = [], False
        for w in words:
            if skip:
                skip = False
            elif w in ("--log", "--healthcheck"):
                skip = True
            else:
                out.append(w)
        return out

    for svc, arguments in BACKUPS.items():
        run = _svc_exec(svc)
        assert args(run) == ["%h/pgdt/repo/.venv/bin/python", "db/archive_warehouse.py", *arguments], svc
        assert re.search(r"--log %h/pgdt/logs/archive_\w+\.log$", run) and "--healthcheck" not in run, svc
        assert ht.unit_scripts(SVC_UNITS[svc]) == ["orchestration/liveness_ping.py", "db/archive_warehouse.py"] and (REPO / "db" / "archive_warehouse.py").is_file()
    drill = SVC_UNITS["pgdt-restore-drill.service"]
    assert _svc_exec("pgdt-restore-drill.service") == ("%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db "
                                                       "--devdb-dump")
    assert ht.unit_scripts(drill) == ["orchestration/liveness_ping.py", "db/pub/restore_drill.py"] and "TimeoutStartSec=12h\n" in drill and "Nice=" not in drill   # the time measured is a recovery's
    restic_drill = SVC_UNITS["pgdt-airflow-restic-drill.service"]                             # resticprofile's dump into the short drill script
    assert _svc_exec("pgdt-airflow-restic-drill.service") == "/bin/bash conf/deploy/restic/drill.sh airflow"
    assert (REPO / "conf" / "deploy" / "restic" / "drill.sh").is_file() and "Nice=" not in restic_drill


# Issue #740: every backup unit, the pgBackRest check unit and the drill unit of pgdt-svc ping their own Healthchecks check for the whole run,
# as pgdt-prd's do (#809): one check per job class, so a success of one job never clears another's failure. The pgBackRest full, diff and incr
# backups ping nothing: the check unit's freshness judge fails on a newest backup over 26 h old or a newest full over 8 days (the outcome, not
# each run), within the free plan's check limit.
SVC_PINGS = {"pgdt-warehouse-backup.service": "warehouse-backup-svc", "pgdt-airflow-db-backup.service": "airflow-db-backup-svc",
             "pgdt-offsite-backup.service": "offsite-backup-svc", "pgdt-warehouse-pitr-check.service": "warehouse-pitr-check-svc",
             "pgdt-restore-drill.service": "restore-drill-svc", "pgdt-restic-fresh.service": "restic-svc"}


def test_each_svc_unit_pings_exactly_its_own_check_and_no_two_units_share_one():
    assert len(set(SVC_PINGS.values())) == len(SVC_PINGS)                                         # one check per unit
    ping = re.compile(r"orchestration/liveness_ping\.py\s+([\w-]+)")
    for unit, check in SVC_PINGS.items():
        assert set(ping.findall(SVC_UNITS[unit])) == {check}, unit                                # every ping line of the unit names its check
    for stem in (*PITR[:3], *UNPINGED):                                                           # the per-run backups, the restic units and the off-site check ping nothing
        text = SVC_UNITS[stem + ".service"]
        assert "liveness_ping" not in text and "ExecStartPre" not in text and "ExecStopPost" not in text, stem


def _run_check_step(tmp_path, full_state):
    """Runs the PITR check unit's first ExecStart= (its pgbackrest check step) with %h set to tmp_path, a fake `systemctl` that reports
    `full_state` for pgdt-warehouse-pitr-full.service, and a fake docker that records its arguments. (exit code, stdout, docker's arguments)."""
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("no POSIX shell")
    bin_dir, fake = tmp_path / "bin", tmp_path / "fakes"
    bin_dir.mkdir()
    fake.mkdir()
    called = tmp_path / "docker_args"
    (bin_dir / "docker").write_text(f'#!/bin/sh\necho "$@" > {called}\nexit 0\n', encoding="utf-8")
    (fake / "systemctl").write_text(
        f'#!/bin/sh\n[ "$*" = "--user is-active pgdt-warehouse-pitr-full.service" ] || exit 2\necho {full_state}\n'
        f'[ {full_state} = active ]\n', encoding="utf-8")
    for f in (bin_dir / "docker", fake / "systemctl"):
        f.chmod(0o755)
    line = [v for k, v in _sections(SVC_UNITS["pgdt-warehouse-pitr-check.service"])["Service"] if k == "ExecStart"][0]
    argv = shlex.split(line.replace("%h", str(tmp_path)))
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ.get('PATH', '')}"}
    r = subprocess.run(argv, capture_output=True, text=True, env=env, check=False)
    return r.returncode, r.stdout, called.read_text(encoding="utf-8").strip() if called.exists() else None


@pytest.mark.skipif(os.name == "nt", reason="the unit's shell line runs on a POSIX host")
@pytest.mark.parametrize("state", ["activating", "active"])
def test_the_pitr_check_unit_skips_pgbackrest_check_with_one_line_while_the_full_backup_runs(tmp_path, state):
    """A oneshot's state during its run is `activating`: either state means the full backup holds the lock, so the step exits 0 with one note
    and never calls pgbackrest; the check's own Healthchecks check stays green, and a full that fails shows once the newest full passes 8 days."""
    rc, out, docker = _run_check_step(tmp_path, state)
    assert rc == 0 and docker is None
    assert out.splitlines() == ["pgdt-warehouse-pitr-full.service is running and holds the backup lock: pgbackrest check skipped"]


@pytest.mark.skipif(os.name == "nt", reason="the unit's shell line runs on a POSIX host")
@pytest.mark.parametrize("state", ["inactive", "failed"])
def test_the_pitr_check_unit_runs_pgbackrest_check_when_the_full_backup_is_not_running(tmp_path, state):
    rc, out, docker = _run_check_step(tmp_path, state)
    assert rc == 0 and out == "" and docker == "exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse check"


def test_each_svc_backup_unit_pings_start_then_success_or_fail_by_its_result_and_never_fails_on_the_ping():
    per_run = {f"{stem}.service" for stem in (*PITR[:3], *UNPINGED)}
    assert set(SVC_PINGS) == {u for u in SVC_FILES if u.endswith(".service")} - per_run                # every other timer's service
    py, script = "%h/pgdt/repo/.venv/bin/python", "orchestration/liveness_ping.py"
    for unit, check in SVC_PINGS.items():
        service = _sections(SVC_UNITS[unit])["Service"]
        assert ("WorkingDirectory", "%h/pgdt/repo") in service, unit                               # the script's relative path resolves in the clone
        pre = [v for k, v in service if k == "ExecStartPre"]
        post = [v for k, v in service if k == "ExecStopPost"]
        assert pre == [f"-{py} {script} {check} start"], unit                                      # `-`: a failed start ping never stops the run
        assert post == [f"/bin/sh -c 'if [ \"$SERVICE_RESULT\" = success ]; then {py} {script} {check}; "
                        f"else {py} {script} {check} fail; fi; exit 0'"], unit                      # by the result; the ping never fails the unit
        keys = [k for k, _ in service]
        assert keys.index("ExecStartPre") < keys.index("ExecStart") < keys.index("ExecStopPost"), unit


def test_the_svc_pitr_units_exec_pgbackrest_in_the_warehouse_container_as_postgres_niced_and_check_then_judges_freshness():
    for stem, kind in zip(PITR[:3], ("full", "diff", "incr"), strict=True):
        text = SVC_UNITS[stem + ".service"]
        assert _svc_exec(stem + ".service") == f"%h/bin/docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse --type={kind} backup", stem
        assert "Nice=10\n" in text and "IOSchedulingClass=idle\n" in text and "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in text, stem
    limits = {stem: next(v for k, v in _sections(SVC_UNITS[stem + ".service"])["Service"] if k == "TimeoutStartSec") for stem in PITR}
    assert limits == {"pgdt-warehouse-pitr-full": "6h", "pgdt-warehouse-pitr-diff": "90min", "pgdt-warehouse-pitr-incr": "60min",
                      "pgdt-warehouse-pitr-check": "30min"}
    check = [v for k, v in _sections(SVC_UNITS["pgdt-warehouse-pitr-check.service"])["Service"] if k == "ExecStart"]
    assert check == ["/bin/sh -c 'if systemctl --user is-active pgdt-warehouse-pitr-full.service | grep -qx -e active -e activating; then "
                     "echo \"pgdt-warehouse-pitr-full.service is running and holds the backup lock: pgbackrest check skipped\"; "
                     "else exec %h/bin/docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse check; fi'",
                     "%h/pgdt/repo/.venv/bin/python governance/check_backup_fresh.py --pgbackrest pgdt-db"]
    assert (REPO / "governance" / "check_backup_fresh.py").is_file()
    for stem in PITR:
        assert "BACKUP_ENCRYPT" not in SVC_UNITS[stem + ".service"] and "PASSWORD" not in SVC_UNITS[stem + ".service"], "no secret in a unit"


def test_the_svc_databases_are_the_record_profiles_container_and_docker_composes_airflow_db_on_loopback():
    """pgdt-db.service starts and stops the container db/dev_database.py's profile record made (its one definition: port, network, volume,
    settings), and neither makes nor removes it; pgdt-airflow-db.service is docker-compose.yml's airflow_db in docker run's words."""
    sys.path.insert(0, str(REPO / "db"))
    try:
        import dev_database as devdb
    finally:
        sys.path.remove(str(REPO / "db"))
    db_unit, airflow_unit = SVC_UNITS["pgdt-db.service"], SVC_UNITS["pgdt-airflow-db.service"]
    for unit in SVC_SERVICES:
        service = _sections(SVC_UNITS[unit])["Service"]
        assert ("Type", "simple") in service and ("Restart", "on-failure") in service, unit
        assert len([v for k, v in service if k == "ExecStart"]) == 1 and _sections(SVC_UNITS[unit])["Install"] == [("WantedBy", "default.target")]
    record = devdb.RECORD
    assert record.unit == "pgdt-db.service" and record.container == "pgdt-db" and record.publish == ("127.0.0.1:15432:5432",)
    assert _svc_exec("pgdt-db.service") == f"%h/bin/docker start -a {record.container}"
    assert f"ExecStop=%h/bin/docker stop --time 900 {record.container}\n" in db_unit and "ExecStartPre" not in db_unit
    assert " run " not in db_unit and " rm " not in db_unit and "PASSWORD" not in db_unit          # the unit never makes or removes it
    assert record.publish[0].rsplit(":", 1)[0] in db_unit                                          # its description names the port
    warehouse = COMPOSE["services"]["db"]
    assert warehouse["stop_grace_period"] == "15m"                                                 # the stop's 900 s, the warehouse's own
    airflow = COMPOSE["services"]["airflow_db"]
    run = _svc_exec("pgdt-airflow-db.service")
    assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and ("WorkingDirectory", "%h/pgdt/repo") in _sections(airflow_unit)["Service"]
    for name, value in airflow["environment"].items():
        assert f'--env "{name}={value}"' in run if " " in value else f"--env {name}={value}" in run, name
    assert '--publish "127.0.0.1:$${port:-55434}:5432"' in run and airflow["ports"] == ["127.0.0.1:55434:5432"]
    assert '--volume "$$secret":/run/secrets/airflow_db_password:ro' in run and " pgdt-postgis-h3:16-3.4-h3.4.2.2'" in run
    volume = airflow["volumes"][0].split(":", 1)[0]
    assert f"ExecStartPre=%h/bin/docker volume inspect {volume}\n" in airflow_unit and f"--volume {volume}:/var/lib/postgresql/data" in run
    assert airflow["image"] == warehouse["image"] == "pgdt-postgis-h3:16-3.4-h3.4.2.2"


def test_the_svc_airflow_unit_runs_the_wsl_start_script_from_the_clone():
    airflow = _sections(SVC_UNITS["pgdt-airflow.service"])
    assert _svc_exec("pgdt-airflow.service") == "/bin/bash %h/pgdt/repo/orchestration/wsl/start_airflow.sh"
    assert ("After", "docker.service pgdt-airflow-db.service") in airflow["Unit"] and ("Wants", "pgdt-airflow-db.service") in airflow["Unit"]
    assert ("KillMode", "mixed") in airflow["Service"] and ("PrivateTmp", "true") in airflow["Service"]
    assert (REPO / "orchestration" / "wsl" / "start_airflow.sh").is_file()


MLFLOW_UNITS = ("pgdt-mlflow-db.service", "pgdt-mlflow.service", "pgdt-mlflow-proxy.service")
MLFLOW_SECRETS = {"pgdt-mlflow-db.service": ("db.password",), "pgdt-mlflow.service": ("db.password", "admin.password", "flask.secret"),
                  "pgdt-mlflow-proxy.service": ("client.secret", "cookie.secret", "proxy.password")}
MLFLOW_ENV = {"pgdt-mlflow.service": {"PGPASSWORD": "db.password", "MLFLOW_AUTH_ADMIN_PASSWORD": "admin.password",
                                      "MLFLOW_FLASK_SERVER_SECRET_KEY": "flask.secret"},
              "pgdt-mlflow-proxy.service": {"OAUTH2_PROXY_CLIENT_SECRET": "client.secret", "OAUTH2_PROXY_COOKIE_SECRET": "cookie.secret",
                                            "OAUTH2_PROXY_BASIC_AUTH_PASSWORD": "proxy.password"}}
MLFLOW_PUBLISH = {"pgdt-mlflow-db.service": [], "pgdt-mlflow.service": ["127.0.0.1:15501:5000"], "pgdt-mlflow-proxy.service": ["127.0.0.1:15500:4180"]}
PINNED = re.compile(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}")


def _lock_version(package):
    return re.search(rf"^{package}==(\S+)", (REPO / "requirements_lock.txt").read_text(encoding="utf-8"), re.M).group(1)


def test_the_mlflow_units_pin_their_images_publish_on_the_loopback_alone_and_hold_no_secret():
    """The platform's MLflow (RUNBOOK, "MLflow on ESI"): three containers after Airflow's, each image pinned name:tag@digest and never pulled
    by a start; the database's is the gateway's keycloak-db image and the server's minor is the client's of the lock, so a raise of either
    moves both. Only the server (service accounts) and the proxy (people) publish, on the loopback; every secret is a file of the folder
    PGDT_MLFLOW_SECRETS_DIR names, read into docker's environment and handed over by name."""
    svc = list(SVC_UNITS)
    assert svc[svc.index("pgdt-airflow.service") + 1:][:3] == list(MLFLOW_UNITS)
    images = {}
    for unit in MLFLOW_UNITS:
        text, run = SVC_UNITS[unit], _svc_exec(unit)
        service = _sections(text)["Service"]
        assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and ("WorkingDirectory", "%h/pgdt/repo") in service, unit
        assert text.count("docker run ") == text.count("docker run --pull never --rm --name ") == 1, unit
        assert "--network pgdt-mlflow " in run and re.findall(r"--publish (\S+)", run) == MLFLOW_PUBLISH[unit], unit
        assert any(k == "ExecStartPost" and "curl -fsS" in v for k, v in service) or unit == "pgdt-mlflow-db.service", unit   # a start ends healthy
        assert 'dir="$$(pgdt_setting PGDT_MLFLOW_SECRETS_DIR)"' in run and f"for f in {' '.join(MLFLOW_SECRETS[unit])}; do" in run, unit
        for name, secret in MLFLOW_ENV.get(unit, {}).items():
            assert f'{name}="$$(head -n 1 "$$dir/{secret}")"' in run and f" --env {name} " in run, (unit, name)
        found = PINNED.findall(run)
        assert len(found) == 1, (unit, found)
        images[unit] = found[0]
    assert images["pgdt-mlflow-db.service"] == GATEWAY_COMPOSE["keycloak-db"]["image"]
    server = re.fullmatch(r"ghcr\.io/mlflow/mlflow:v(\d+\.\d+)\.\d+-full@sha256:[0-9a-f]{64}", images["pgdt-mlflow.service"])
    assert server and _lock_version("mlflow").rsplit(".", 1)[0] == server.group(1)                         # no mixed minors (RUNBOOK, upgrade)
    assert images["pgdt-mlflow-proxy.service"].startswith("quay.io/oauth2-proxy/oauth2-proxy:v")
    mlflow = _svc_exec("pgdt-mlflow.service")
    assert " mlflow server --app-name basic-auth --host mlflow " in mlflow and " --serve-artifacts --artifacts-destination /mlflow/artifacts'" in mlflow
    assert "--backend-store-uri postgresql+psycopg2://mlflow@mlflow-db:5432/mlflow " in mlflow                    # the password is PGPASSWORD's
    for path in re.findall(r"%h/pgdt/repo/(conf/deploy/mlflow/[\w.]+)", SVC_UNITS["pgdt-mlflow-db.service"] + SVC_UNITS["pgdt-mlflow.service"]):
        assert (REPO / path).is_file(), path
    ini = (REPO / "conf" / "deploy" / "mlflow" / "basic_auth.ini").read_text(encoding="utf-8")
    assert "default_permission = READ\n" in ini and "database_uri = postgresql+psycopg2://mlflow@mlflow-db:5432/mlflow_auth\n" in ini
    assert "CREATE DATABASE mlflow_auth OWNER mlflow;" in (REPO / "conf" / "deploy" / "mlflow" / "initdb.sql").read_text(encoding="utf-8")
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert re.search(r"^PGDT_MLFLOW_SECRETS_DIR=\s+#", template, re.M) and re.search(r"^MLFLOW_TRACKING_URI=\s+# .*127\.0\.0\.1:15501", template, re.M)


LAKE_UNITS = ("pgdt-lake-db.service", "pgdt-lake-s3.service", "pgdt-polaris.service")
LAKE_SECRETS = {"pgdt-lake-db.service": ("db.password",), "pgdt-lake-s3.service": ("s3.json",), "pgdt-polaris.service": ("db.password", "polaris.env")}
LAKE_PUBLISH = {"pgdt-lake-db.service": [], "pgdt-lake-s3.service": ["127.0.0.1:18333:8333"],
                "pgdt-polaris.service": ["127.0.0.1:18181:8181", "127.0.0.1:18182:8182"]}
LAKE_IMAGES = {"pgdt-lake-s3.service": "PGDT_LAKE_SEAWEED_IMAGE", "pgdt-polaris.service": "PGDT_LAKE_POLARIS_IMAGE"}


def test_the_lake_units_keep_their_storage_in_the_data_folder_publish_on_the_loopback_alone_and_hold_no_secret():
    """The lake of decision 0060 on pgdt-svc (RUNBOOK, "The lake on ESI"; #1306): conf/lake/compose.yaml's services as a unit each, after
    MLflow's. Their files are in ~/pgdt/lake, never a Docker volume; only SeaweedFS and Polaris publish, on the loopback and on ports apart
    from the development account's; the two lake images are host settings a start refuses unless pinned by digest; every secret is a file
    of the folder PGDT_LAKE_SECRETS_DIR names, and Polaris's database is set by flags its env file cannot override."""
    svc = list(SVC_UNITS)
    assert svc[svc.index("pgdt-mlflow-proxy.service") + 1:][:3] == list(LAKE_UNITS)
    dev = set(re.findall(r'"127\.0\.0\.1:\$\{PGDT_LAKE_\w+_PORT:-(\d+)\}:\d+"', (REPO / "conf" / "lake" / "compose.yaml").read_text(encoding="utf-8")))
    assert dev == {"8333", "8181", "8182"}
    for unit in LAKE_UNITS:
        text, run = SVC_UNITS[unit], _svc_exec(unit)
        service = _sections(text)["Service"]
        assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and ("WorkingDirectory", "%h/pgdt/repo") in service, unit
        assert text.count("docker run ") == text.count("docker run --pull never --rm --name ") == 1, unit
        assert "--network pgdt-lake " in run and re.findall(r"--publish (\S+)", run) == LAKE_PUBLISH[unit], unit
        assert not {p.split(":")[1] for p in LAKE_PUBLISH[unit]} & dev, unit                            # not the development lake's ports
        mounts = re.findall(r"--volume (\S+):(/\S+?)(?::ro)?(?= )", run)
        assert all(src.startswith(("%h/pgdt/lake/", '"$$dir/')) for src, _ in mounts), (unit, mounts)       # no named volume
        assert 'dir="$$(pgdt_setting PGDT_LAKE_SECRETS_DIR)"' in run and f"for f in {' '.join(LAKE_SECRETS[unit])}; do" in run, unit
        if unit in LAKE_IMAGES:
            setting = LAKE_IMAGES[unit]
            assert f'image="$$(pgdt_setting {setting})"' in run and 'case "$$image" in ?*@sha256:?*) ;;' in run and ' "$$image"' in run, unit
            assert any(k == "ExecStartPost" and "curl " in v for k, v in service), unit                         # a start ends answering
    store = [src for src, _ in re.findall(r"--volume (%h/pgdt/lake/\w+):(/\S+)", "".join(SVC_UNITS[u] for u in LAKE_UNITS))]
    assert sorted(store) == ["%h/pgdt/lake/postgres", "%h/pgdt/lake/seaweed"]
    assert PINNED.findall(_svc_exec("pgdt-lake-db.service")) == PINNED.findall(_svc_exec("pgdt-mlflow-db.service"))   # one PostgreSQL image
    polaris = _svc_exec("pgdt-polaris.service")
    assert polaris.index('--env-file "$$dir/polaris.env"') < polaris.index("--env QUARKUS_DATASOURCE_JDBC_URL=jdbc:postgresql://lake-db:5432/polaris ")
    assert 'QUARKUS_DATASOURCE_PASSWORD="$$(head -n 1 "$$dir/db.password")"' in polaris and " --env QUARKUS_DATASOURCE_PASSWORD " in polaris
    assert "--network-alias seaweedfs " in _svc_exec("pgdt-lake-s3.service")                     # bootstrap.py's internal endpoint
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    for name in ("PGDT_LAKE_SECRETS_DIR", *LAKE_IMAGES.values(), "PGDT_LAKE_POLARIS_ADMIN_IMAGE"):
        assert re.search(rf"^{name}=\s+#", template, re.M), name


LINEAGE_UNITS = ("pgdt-marquez-db.service", "pgdt-marquez.service", "pgdt-marquez-web.service")
LINEAGE_PUBLISH = {"pgdt-marquez-db.service": [], "pgdt-marquez.service": ["127.0.0.1:15000:5000", "127.0.0.1:15001:5001"],
                   "pgdt-marquez-web.service": ["127.0.0.1:13000:3000"]}
LINEAGE_IMAGES = {   # the pins the project lead approved on 2026-11-06, which the Windows host's Compose file carried until #1319
    "pgdt-marquez-db.service": "postgres:16@sha256:f1c3376c26f2609ab9f29f71f824103fe2fcd8ee0346485cb6122a4f93df6f94",
    "pgdt-marquez.service": "marquezproject/marquez:0.51.1@sha256:0721c976cff17d8b14f7949d85d6dac9c7ea37cb9fe857caa19833730fcb1a50",
    "pgdt-marquez-web.service": "marquezproject/marquez-web:0.51.1@sha256:7312112ca0e611b0a37b00d3da6a677485ae4a97622b23d3ae24d849a927868b"}


def test_the_lineage_units_pin_their_images_publish_on_the_loopback_alone_and_hold_no_secret():
    """Marquez on pgdt-svc (RUNBOOK, "Lineage on ESI (Marquez)"; #1319): three containers after the lake's on the network pgdt-lineage. Marquez
    has no sign-in, so the API and the UI publish on the loopback alone and the database publishes nothing; every image is name:tag@digest, and
    (#1543) the units the deploy starts fetch exactly that image when it is missing (`--pull missing`, the one exception to `--pull never`,
    with a start timeout that covers a cold pull) and make their volume; the one secret, db.password of PGDT_LINEAGE_SECRETS_DIR, else
    ~/.config/pgdt/lineage, is a password file or read into docker's environment."""
    svc = list(SVC_UNITS)
    assert svc[svc.index("pgdt-polaris.service") + 1:][:3] == list(LINEAGE_UNITS)
    for unit in LINEAGE_UNITS:
        text, run = SVC_UNITS[unit], _svc_exec(unit)
        assert text.count("docker run ") == text.count("docker run --pull missing --rm --name ") == 1, unit   # the exception: enabled by the deploy
        assert "--pull never" not in text and int(dict(_sections(text)["Service"])["TimeoutStartSec"]) >= 240, unit
        assert "--network pgdt-lineage " in run and re.findall(r"--publish (\S+)", run) == LINEAGE_PUBLISH[unit], unit
        assert PINNED.findall(run) == [LINEAGE_IMAGES[unit]], unit
        # the one assignment is the shell's, from the file; no value, and no `--env NAME=value` of a password, is in the unit's text
        assigned = re.findall(r"MARQUEZ_DB_PASSWORD=\S*", text)
        assert assigned in ([], ['MARQUEZ_DB_PASSWORD="$$(head']) and "POSTGRES_PASSWORD=" not in text and "PGPASSWORD" not in text, unit
        assert "network create pgdt-lineage" in text, unit
    for unit in LINEAGE_UNITS[:2]:
        run = _svc_exec(unit)
        assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and 'dir="$$(pgdt_setting PGDT_LINEAGE_SECRETS_DIR)"' in run, unit
        assert 'dir="$${dir:-%h/.config/pgdt/lineage}"' in run, unit                     # the installer's default folder (lineage_secret)
        assert "for f in db.password; do" in run and f"{unit.removesuffix('.service')}: no $$f in the folder" in run, unit
    db, api, web = (_svc_exec(u) for u in LINEAGE_UNITS)
    assert "ExecStartPre=%h/bin/docker volume create pgdt_marquez_data\n" in SVC_UNITS["pgdt-marquez-db.service"]   # idempotent
    assert "volume inspect" not in SVC_UNITS["pgdt-marquez-db.service"]
    pulled = {u for u, t in {**SVC_UNITS, **HOST_UNITS, **STG_UNITS, **PRD_UNITS}.items() if "--pull missing" in t}
    assert pulled == set(LINEAGE_UNITS) == set(ENABLED["svc"])                         # no other unit pulls at a start
    assert '--volume "$$dir/db.password":/run/secrets/marquez_db_password:ro' in db and "--env POSTGRES_PASSWORD_FILE=/run/secrets/marquez_db_password " in db
    assert "--network-alias marquez-db " in db and '--health-cmd "pg_isready -U marquez -d marquez"' in db
    assert 'MARQUEZ_DB_PASSWORD="$$(head -n 1 "$$dir/db.password")"' in api and " --env MARQUEZ_DB_PASSWORD " in api
    assert "--network-alias marquez " in api and "--env POSTGRES_HOST=marquez-db " in api
    assert "--volume %h/pgdt/repo/orchestration/lineage/marquez.yml:/etc/marquez/marquez.yml:ro " in api
    assert "--env MARQUEZ_HOST=marquez --env MARQUEZ_PORT=5000 " in web
    for unit in LINEAGE_UNITS[1:]:
        assert "--cap-drop ALL --security-opt no-new-privileges " in _svc_exec(unit), unit
    assert any(k == "ExecStartPost" and "http://127.0.0.1:15001/healthcheck" in v for k, v in _sections(SVC_UNITS["pgdt-marquez.service"])["Service"])
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert re.search(r"^PGDT_LINEAGE_SECRETS_DIR=\s+#", template, re.M)


def test_marquez_deletes_no_lineage_and_no_password_is_in_its_configuration():
    """dbRetention deletes lineage for good, so it stays out until the project lead records approval of a retention period."""
    cfg = yaml.safe_load((REPO / "orchestration" / "lineage" / "marquez.yml").read_text(encoding="utf-8"))
    assert "dbRetention" not in cfg
    assert cfg["db"]["password"] == "${MARQUEZ_DB_PASSWORD}" and cfg["db"]["url"] == "jdbc:postgresql://${POSTGRES_HOST:-db}:5432/marquez"
    assert cfg["search"]["enabled"] is False


def test_the_mlflow_proxy_is_the_keycloak_client_its_partial_import_declares_and_no_stack_imports_it():
    """conf/gateway/realm-pgdt.mlflow.json is the client the proxy signs people in with: its id, its one redirect on the published loopback
    port, and the client role the proxy requires. It is posted once to production's Keycloak by the Lead; no compose file mounts it."""
    import json
    realm = json.loads((REPO / "conf" / "gateway" / "realm-pgdt.mlflow.json").read_text(encoding="utf-8"))
    (client,) = realm["clients"]
    proxy = _svc_exec("pgdt-mlflow-proxy.service")
    assert realm["ifResourceExists"] == "SKIP" and f" --client-id={client['clientId']} " in proxy
    assert not client["publicClient"] and client["standardFlowEnabled"] and not client["directAccessGrantsEnabled"] and "secret" not in client
    assert client["redirectUris"] == [re.search(r"--redirect-url=(\S+)", proxy).group(1)] == ["http://localhost:15500/oauth2/callback"]
    roles = [r["name"] for r in realm["roles"]["client"][client["clientId"]]]
    assert f" --allowed-role={client['clientId']}:{roles[0]} " in proxy and len(roles) == 1
    assert " --pass-basic-auth=true --prefer-email-to-user=true " in proxy and '--oidc-issuer-url="$$origin/auth/realms/pgdt"' in proxy
    for compose in (REPO / "conf" / "gateway").glob("compose*.yaml"):
        assert "realm-pgdt.mlflow.json" not in compose.read_text(encoding="utf-8"), compose.name


@needs_bash
def test_the_mlflow_shells_hand_docker_names_keep_the_values_in_its_environment_and_stop_without_a_secret(tmp_path):
    home = tmp_path / "home"
    _stub(home / "bin", "docker", 'printf "%s\\n" "$@" > "$HOME/argv"; env > "$HOME/env"\n')
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    values = {f: f"value-of-{f.replace('.', '-')}" for files in MLFLOW_SECRETS.values() for f in files}
    for f, v in values.items():
        (secrets / f).write_text(v + "\n", encoding="utf-8")
    host_env = tmp_path / "host.env"
    host_env.write_text(f"PGDT_MLFLOW_SECRETS_DIR={secrets.as_posix()}\nPGDT_MEMBERS_SITE_ORIGIN=https://members.example:8443\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PGDT_", "OAUTH2_", "MLFLOW_")) and k != "PGPASSWORD"}
    env.update(HOME=home.as_posix(), PGDT_HOST_ENV=host_env.as_posix())
    for unit in MLFLOW_UNITS:
        command = shlex.split(_svc_exec(unit))[-1].replace("$$", "$").replace("%h", home.as_posix())
        r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert r.returncode == 0, (unit, r.stderr)
        argv = (home / "argv").read_text(encoding="utf-8").splitlines()
        seen = (home / "env").read_text(encoding="utf-8")
        assert argv[:3] == ["run", "--pull", "never"] and not [a for a in argv if "value-of-" in a], unit
        for name, secret in MLFLOW_ENV.get(unit, {}).items():
            assert f"{name}={values[secret]}" in seen, (unit, name)
        if unit == "pgdt-mlflow-db.service":
            assert f"{secrets.as_posix()}/db.password:/run/secrets/mlflow_db_password:ro" in argv
        if unit == "pgdt-mlflow-proxy.service":
            assert "--oidc-issuer-url=https://members.example:8443/auth/realms/pgdt" in argv
        (home / "argv").unlink()
        (secrets / MLFLOW_SECRETS[unit][-1]).rename(secrets / "gone")
        r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert r.returncode == 1 and f"no {MLFLOW_SECRETS[unit][-1]} in the folder" in r.stderr and not (home / "argv").exists(), unit
        (secrets / "gone").rename(secrets / MLFLOW_SECRETS[unit][-1])


@needs_bash
def test_the_airflow_db_shell_reads_the_port_and_the_password_file_from_the_host_env_file(tmp_path):
    """What the unit's ExecStart runs once systemd has made `$$` a `$` and `%h` the home, in the clone (its WorkingDirectory): docker gets
    the port and the password file's path from the host env file, never the password, and a missing file stops it before docker runs."""
    home = tmp_path / "home"
    _stub(home / "bin", "docker", 'printf "%s\\n" "$@" > "$HOME/argv"\n')
    secret = tmp_path / "airflow_db_password"
    secret.write_text("not-printed\n", encoding="utf-8")
    host_env = tmp_path / "host.env"
    command = shlex.split(_svc_exec("pgdt-airflow-db.service"))[-1].replace("$$", "$").replace("%h", home.as_posix())
    env = {k: v for k, v in os.environ.items() if not k.startswith("PGDT_AIRFLOW_")}
    env.update(HOME=home.as_posix(), PGDT_HOST_ENV=host_env.as_posix())
    for line, port in (("PGDT_AIRFLOW_DB_PORT=55500   # a comment\n", "55500"), ("", "55434")):
        host_env.write_text(line + f"PGDT_AIRFLOW_DB_PASSWORD_FILE={secret.as_posix()}\n", encoding="utf-8")
        r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert r.returncode == 0, r.stderr
        argv = (home / "argv").read_text(encoding="utf-8").splitlines()
        assert f"127.0.0.1:{port}:5432" in argv and f"{secret.as_posix()}:/run/secrets/airflow_db_password:ro" in argv
        assert argv[-1] == "pgdt-postgis-h3:16-3.4-h3.4.2.2" and not [a for a in argv if "not-printed" in a]
    (home / "argv").unlink()
    host_env.write_text(f"PGDT_AIRFLOW_DB_PASSWORD_FILE={(tmp_path / 'missing').as_posix()}\n", encoding="utf-8")
    r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
    assert r.returncode == 1 and "PGDT_AIRFLOW_DB_PASSWORD_FILE names no file" in r.stderr and not (home / "argv").exists()


@needs_bash
def test_check_with_role_svc_reports_its_units_and_tools_and_enables_no_svc_timer(tmp_path):
    env, user = _stand_in(tmp_path, modules=())                       # the svc account needs no kernel module
    _stub(tmp_path / "stubs", "dpkg-deb", 'echo "dpkg-deb $* was called" >&2; exit 99\n')
    home = tmp_path / "home"
    before = _tree(home)
    r = _run(env, "--check", "--role", "svc")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "was called" not in r.stderr and _tree(home) == before    # no download, no unpacking, nothing written
    out = r.stdout
    assert "+ download https://downloads.rclone.org/v1.76.1/rclone-v1.76.1-linux-amd64.deb, then check its sha256" in out
    assert re.search(r"^\+ install -D -m 755 \S+/rclone/usr/bin/rclone \S+/home/\.local/bin/rclone$", out, re.M)
    assert ("+ download https://github.com/ip7z/7zip/releases/download/26.06/7z2606-linux-x64.tar.xz, then check its sha256" in out)
    assert re.search(r"^\+ install -D -m 755 \S+/7z/7zz \S+/home/\.local/bin/7zz$", out, re.M)
    assert ("+ download https://github.com/flyway/flyway/releases/download/flyway-13.13.0/flyway-commandline-13.13.0-linux-x64.tar.gz, "
            "then check its sha256" in out)
    assert re.search(r"^\+ mv \S+/flyway \S+/home/\.local/opt/flyway-13\.13\.0$", out, re.M)
    assert re.search(r"^\+ install -D -m 755 \S+ \S+/home/\.local/bin/flyway$", out, re.M)
    for url in ("https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/postgresql-16/postgresql-client-16_16.16-1.pgdg22.04+1_amd64.deb",
                "https://apt-archive.postgresql.org/pub/repos/apt/pool/16/p/postgresql-16/libpq5_16.16-1.pgdg22.04+1_amd64.deb"):
        assert f"+ download {url}, then check its sha256" in out, url
    assert re.search(r"^\+ mv \S+/psql \S+/home/\.local/opt/psql-16\.16-1\.pgdg22\.04\+1$", out, re.M)
    assert re.search(r"^\+ install -D -m 755 \S+ \S+/home/\.local/bin/psql$", out, re.M)
    not_done = out[out.index("not done:"):] if "not done:" in out else ""
    assert "7zz" not in not_done and "rclone" not in not_done                    # exit 1 only for what --check would change and the clone
    for name, (prefix, _, _, _) in OBS_TOOLS.items():                            # decision 0058's binaries: planned, or refused while unpinned
        if not re.search(rf"^{prefix}_SHA256=(\S*)", SCRIPT, re.M).group(1):
            assert f"- {name}: this script's table has no pinned version and sha256" in not_done, name
        else:
            assert re.search(rf"^\+ mv \S+/{name} \S+/home/\.local/lib/pgdt/{name}$", out, re.M), name
    assert "registry.npmjs.org" not in out and "devcontainer" not in out and "an administrator must run" not in out
    assert "cli/cli" not in out and "  gh: " not in out                          # gh is the deploying accounts' (stg, prd)
    for unit in SVC_UNITS:
        assert re.search(rf"^\+ install -D -m 644 \S+ \S+/home/\.config/systemd/user/{re.escape(unit)}$", out, re.M), unit
    for unit in set(HOST_UNITS) - set(SVC_UNITS):
        assert unit not in out, unit                                   # the user account's units are not the data platform account's
    enabled = re.findall(r"^\+ systemctl --user enable --now (\S+)$", out, re.M)
    assert sorted(enabled) == sorted(["pgdt-airflow-db-backup.timer", "pgdt-disk-budget.timer", "pgdt-docker-hygiene.timer", "pgdt-offsite-backup.timer",
                                      "pgdt-warehouse-backup.timer", "systemd-tmpfiles-clean.timer", *ENABLED["svc"],
                                      *(f"{stem}.timer" for stem in RESTIC), "pgdt-restic-fresh.timer"])
    assert ENABLED["svc"] == ["pgdt-marquez-db.service", "pgdt-marquez.service", "pgdt-marquez-web.service"]   # declared enabled: started
    assert not set(enabled) & (SVC_SERVICES - set(ENABLED["svc"]))     # every other service, pgdt-airflow among them, is only written
    assert re.search(r"^\+ sh -c .*openssl rand -hex 24 > \"\$1/db\.password\" lineage_secret \S+/home/\.config/pgdt/lineage$", out, re.M)
    assert "pgdt-restore-drill.timer" not in enabled and not [t for t in enabled if "pitr" in t]
    assert "pgdt-dev-db-refresh.timer" not in enabled                  # the refresh is the development account's
    assert "summary (check, role svc):" in out and "pgdt-restore-drill written, disabled until the Lead enables them" in out
    again = _run(env, "--role", "svc", "--check")                     # the options in either order
    assert again.returncode == 1 and "summary (check, role svc):" in again.stdout and _tree(home) == before
    for bad in (["--role"], ["--role", "dev"], ["--check", "--disk-budget"]):
        r = _run(env, *bad)
        assert r.returncode == 2 and r.stderr.startswith("usage:"), bad


@needs_bash
@pytest.mark.parametrize("role, files, units, timers", [
    ("user", USER_FILES, HOST_UNITS, ["pgdt-dev-db-refresh.timer"]),
    ("stg", {}, STG_UNITS, []),
    ("svc", SVC_FILES, SVC_UNITS, ["pgdt-airflow-db-backup.timer", "pgdt-airflow-db-restic.timer", "pgdt-lineage-restic.timer",
                                   "pgdt-offsite-backup.timer", "pgdt-restic-check.timer", "pgdt-restic-fresh.timer", "pgdt-warehouse-backup.timer"]),
    ("prd", PRD_FILES, PRD_UNITS, ["pgdt-prd-check-results.timer", "pgdt-prd-keycloak-backup.timer", "pgdt-prd-keycloak-restic.timer",
                                   "pgdt-prd-offsite-backup.timer", "pgdt-prd-pub-backup.timer", "pgdt-prd-pub-restic.timer",
                                   "pgdt-prd-restic-check.timer", "pgdt-prd-restic-fresh.timer"]),
])
def test_step_5_writes_the_roles_unit_files_byte_for_byte_enables_those_with_install_and_a_second_run_changes_nothing(tmp_path, role, files, units,
                                                                                                                      timers):
    """Decision 0079, slices 1 to 3: install_units, sourced with the role, in a temporary HOME; systemctl, a function, remembers what it
    enabled. Each file of conf/deploy/systemd/common and <role> lands in ~/.config/systemd/user as it is; the timers enabled are those whose
    file has [Install], the housekeeping two among them, and then the services declared `enabled: true` (#1543), each with --now; any other
    service is only written; a second run prints `ok:` for every file and changes nothing (the --check of the host steps)."""
    home = tmp_path / "home"
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole={role}\nstamp=T\n'
              'systemctl() { case "$2" in is-enabled|is-active) [ -e "$HOME/enabled-$4" ] ;; enable) : > "$HOME/enabled-$4" ;; esac; }\n'
              "install_units\n")
    env = dict(os.environ, HOME=home.as_posix(), PGDT_PYTHON=pathlib.Path(sys.executable).as_posix())
    first = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=600)
    assert first.returncode == 0, first.stdout + first.stderr
    folder = home / ".config" / "systemd" / "user"
    for unit, text in {**COMMON_FILES, **files}.items():
        assert (folder / unit).read_bytes() == text.encode("ascii"), unit
    enabled = re.findall(r"^\+ systemctl --user enable --now (\S+)$", first.stdout, re.M)
    assert sorted(enabled) == sorted(["pgdt-disk-budget.timer", "pgdt-docker-hygiene.timer", *timers, *ENABLED[role]])
    assert enabled[-len(ENABLED[role]) or len(enabled):] == ENABLED[role]           # after the timers, in the file's order
    assert "+ systemctl --user daemon-reload" in first.stdout
    second = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=600)
    assert second.returncode == 0 and "+ " not in second.stdout, second.stdout + second.stderr
    for unit in units:
        assert re.search(rf"^ok: \S+/home/\.config/systemd/user/{re.escape(unit)}$", second.stdout, re.M), unit   # the home as bash names it


@needs_bash
def test_step_5_reloads_each_active_unit_with_exec_reload_and_a_check_reloads_and_counts_none(tmp_path):
    """#1616: install_units of the role svc, sourced, with the systemctl function of the test above, which also says pgdt-prometheus and
    pgdt-db are active and records each reload. pgdt-prometheus (active, ExecReload=) is reloaded on every run that is not --check, so a
    merged rule runs with no hand step; pgdt-db (active, no ExecReload=) and pgdt-alertmanager (ExecReload=, inactive) are not, and nothing
    is started for it. --check prints no reload and counts none, so the daily host_drift run stays green. #1991: the units are written
    first, so no text changes here and nothing is try-restarted."""
    home = tmp_path / "home"
    assert "ExecReload=" in SVC_UNITS["pgdt-prometheus.service"] and "ExecReload=" in SVC_UNITS["pgdt-alertmanager.service"]
    assert "ExecReload=" not in SVC_UNITS["pgdt-db.service"]
    run = _step_5_runner(home, tmp_path)
    run("install")                                                               # the first install: every unit is written
    for unit in ("pgdt-prometheus.service", "pgdt-db.service"):
        (home / f"active-{unit}").write_text("", encoding="utf-8")
    for _ in range(2):                                                           # a deploy after each release: the reload every time
        out = run("install")
        assert re.findall(r"^\+ systemctl --user reload (\S+)$", out, re.M) == ["pgdt-prometheus.service"] and "try-restart" not in out
    assert (home / "reloads").read_text(encoding="utf-8").split() == ["pgdt-prometheus.service"] * 2
    assert not (home / "enabled-pgdt-alertmanager.service").exists() and not (home / "enabled-pgdt-prometheus.service").exists()
    check = run("check")
    assert "reload" not in "".join(ln for ln in check.splitlines(keepends=True) if ln.startswith("+ ")) and "\npending=0\n" in check
    assert (home / "reloads").read_text(encoding="utf-8").split() == ["pgdt-prometheus.service"] * 2


def _step_5_runner(home, tmp_path):
    """install_units of the role svc, sourced in a temporary HOME, with a systemctl function: a unit is active when enabled or when
    $HOME/active-<unit> exists; each reload and try-restart is recorded, and a try-restart fails when $HOME/fail-<unit> exists. The
    cgroup file names pgdt-svc-runner.service, the unit a deploy runs the installer in."""
    stub = ('systemctl() { case "$2" in is-enabled) [ -e "$HOME/enabled-$4" ] ;; is-active) [ -e "$HOME/enabled-$4" ] || [ -e "$HOME/active-$4" ] ;;'
            ' enable) : > "$HOME/enabled-$4" ;; reload) echo "$3" >> "$HOME/reloads" ;;'
            ' try-restart) echo "$3" >> "$HOME/restarts"; [ ! -e "$HOME/fail-$3" ] ;; esac; }\n')
    cgroup = tmp_path / "cgroup"
    cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/pgdt-svc-runner.service\n", encoding="utf-8")
    env = dict(os.environ, HOME=home.as_posix(), PGDT_PYTHON=pathlib.Path(sys.executable).as_posix(), PGDT_CGROUP=cgroup.as_posix())
    home.mkdir(exist_ok=True)

    def run(mode):
        script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode={mode}\nrole=svc\nstamp=T\n{stub}install_units\necho "pending=$pending"\n'
                  'printf "summary: %s\\n" "${summary[@]}"\nprintf "failed: %s\\n" "${failed[@]}"\n')
        r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout
    return run


@needs_bash
def test_step_5_try_restarts_each_active_service_whose_text_changed_but_a_oneshot_and_the_unit_it_runs_in(tmp_path):
    """#1991: a changed unit text takes effect at the deploy. Of the changed services, the active ones are try-restarted, and one so
    restarted is not reloaded as well; an unchanged, an inactive and a Type=oneshot one are not, nor pgdt-svc-runner.service, the unit the
    cgroup file names, which the summary names instead. --check restarts nothing and counts only the files; a failed try-restart is `not done`."""
    home = tmp_path / "home"
    folder = home / ".config" / "systemd" / "user"
    run = _step_5_runner(home, tmp_path)
    run("install")                                                               # the first install: nothing is active yet
    assert not (home / "restarts").exists()
    oneshot = "pgdt-warehouse-backup.service"
    assert "Type=oneshot" in (REPO / "conf/deploy/systemd/svc" / oneshot).read_text(encoding="utf-8")
    for unit in ("pgdt-prometheus.service", "pgdt-db.service", "pgdt-alertmanager.service", "pgdt-svc-runner.service", oneshot):
        (home / f"active-{unit}").write_text("", encoding="utf-8")
    for unit in ("pgdt-alertmanager.service", "pgdt-svc-runner.service", oneshot, "pgdt-airflow.service"):   # a merged change of their text
        (folder / unit).write_text("[Unit]\nDescription=the text before the merge\n", encoding="utf-8")
    out = run("install")
    assert re.findall(r"^\+ systemctl --user try-restart (\S+)$", out, re.M) == ["pgdt-alertmanager.service"]
    assert re.findall(r"^\+ systemctl --user reload (\S+)$", out, re.M) == ["pgdt-prometheus.service"]   # alertmanager is not reloaded too
    assert "summary: restarts: pgdt-svc-runner.service changed; takes effect at its next restart" in out
    assert "summary: reloads:  pgdt-alertmanager.service try-restarted; pgdt-prometheus.service reloaded; " in out
    assert not (home / "enabled-pgdt-airflow.service").exists() and "failed: \n" in out
    (folder / "pgdt-alertmanager.service").write_text("[Unit]\n", encoding="utf-8")
    check = run("check")
    plus = [ln for ln in check.splitlines() if ln.startswith("+ ")]
    assert len(plus) == 3 and "try-restart" not in "".join(plus) and "\npending=3\n" in check    # the copy, the install, the daemon-reload
    assert (home / "restarts").read_text(encoding="utf-8").split() == ["pgdt-alertmanager.service"]
    (home / "fail-pgdt-alertmanager.service").write_text("", encoding="utf-8")
    failed = run("install")
    assert "+ systemctl --user try-restart pgdt-alertmanager.service" in failed
    assert ("failed: pgdt-alertmanager.service did not restart and runs its old text: journalctl --user -u pgdt-alertmanager.service says why"
            in failed)


@needs_bash
def test_the_marquez_password_is_made_once_while_its_volume_is_absent_and_never_over_an_existing_volume(tmp_path):
    """#1543: lineage_secret, sourced with the role svc in a temporary HOME, with no PGDT_LINEAGE_SECRETS_DIR, so ~/.config/pgdt/lineage (the
    units' default too). With no volume pgdt_marquez_data it writes db.password once (folder 0700, file 0600, never printed); a second run
    leaves it byte-identical; a volume without the file is `not done` and nothing is written, since a new password would lock Marquez out."""
    home, volume = tmp_path / "home", tmp_path / "volume"
    _stub(home / "bin", "docker", f'case "$1 $2" in "volume inspect") [ -e "{volume.as_posix()}" ] ;; *) exit 99 ;; esac\n')
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=svc\nstamp=T\nlineage_secret\n'
              'printf "failed: %s\\n" "${failed[@]}"\n')
    env = {k: v for k, v in os.environ.items() if k != "PGDT_LINEAGE_SECRETS_DIR"}
    env.update(HOME=home.as_posix(), PGDT_HOST_ENV=(tmp_path / "missing.env").as_posix())

    def run():
        r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    folder = home / ".config" / "pgdt" / "lineage"
    first = run()
    secret = (folder / "db.password").read_bytes()
    assert re.fullmatch(rb"[0-9a-f]{48}\n", secret) and secret.strip().decode() not in first      # openssl rand -hex 24, never printed
    assert (folder.stat().st_mode & 0o777, (folder / "db.password").stat().st_mode & 0o777) == (0o700, 0o600)
    volume.touch()                                                       # the database's first start has made its volume
    second = run()
    assert (folder / "db.password").read_bytes() == secret and "ok: " in second and "+ " not in second
    (folder / "db.password").unlink()
    third = run()
    assert not (folder / "db.password").exists() and "+ " not in third
    assert "failed: lineage: the volume pgdt_marquez_data exists and " in third


def _layout(home, role, mode="install"):
    """fix_layout, sourced, in a temporary HOME with the given role; systemctl, a function, says the tmpfiles timer is enabled and active."""
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nrole={role}\nmode={mode}\nstamp=T\nsystemctl() {{ return 0; }}\n'
              'fix_layout\nprintf "pending: %s\\n" "$pending"\n')
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)


@needs_bash
def test_airflow_task_logs_have_an_age_retention_for_the_role_svc_only_and_a_second_run_changes_nothing(tmp_path):
    line = "e %h/airflow-pgdt/logs - - - 30d"
    landing = "e %h/pgdt/landing/check_results - - - 35d"                 # #494: the landing folder keeps 35 days of check-result rows
    for role in ("user", "stg", "svc", "prd"):
        home = tmp_path / role
        r = _layout(home, role)
        assert r.returncode == 0, r.stdout + r.stderr
        lines = (home / ".config" / "user-tmpfiles.d" / "pgdt.conf").read_text(encoding="utf-8").splitlines()
        assert ("d %h/pgdt/setup - - - 14d" in lines and "d %h/pgdt/logs - - - 30d" in lines), role
        assert (line in lines) == (role == "svc") and (landing in lines) == (role == "svc"), role
        assert not (home / "pgdt" / "landing").exists(), role                 # `e` only ages files: the folder and its ACLs are the operator's
        again = _layout(home, role, "check")                              # the same file: nothing to change
        assert again.returncode == 0 and "pending: 0" in again.stdout, again.stdout + again.stderr
        assert "pgdt.conf" in again.stdout and "ok: " + (home / ".config" / "user-tmpfiles.d" / "pgdt.conf").as_posix() in again.stdout
    assert line.split()[-1] == "30d" and "AIRFLOW_LOGS_AGE=30d" in SCRIPT_PATH.read_text(encoding="utf-8")


# ---- the development database's handoff folder (the role svc, #1380)

needs_acl = pytest.mark.skipif(BASH is None or os.name != "posix" or not (shutil.which("getfacl") and shutil.which("setfacl")),
                               reason="POSIX ACLs need getfacl and setfacl")


def _me():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


def _handoff(tmp_path, mode="install", reader=None, stubs=None, folder=None):
    """devdb_handoff, sourced with the role svc, in the HOME tmp_path/home, its default folder tmp_path/srv/pgdt-devdb-handoff; the host env
    file names `reader` and `folder` (PGDT_DEVDB_HANDOFF_DIR), if given; `stubs` go first on PATH. The output ends with the run's pending
    count, its `not done` lines and its summary."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (tmp_path / "srv").mkdir(exist_ok=True)
    lines = ([f"PGDT_DEVDB_READER={reader}"] if reader else []) + ([f"PGDT_DEVDB_HANDOFF_DIR={folder.as_posix()}"] if folder else [])
    (home / "host.env").write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
    env = dict(os.environ, HOME=home.as_posix(), PGDT_HOST_ENV=(home / "host.env").as_posix())
    for name in ("PGDT_DEVDB_HANDOFF_DIR", "PGDT_DEVDB_READER"):
        env.pop(name, None)
    if stubs:
        env["PATH"] = stubs.as_posix() + os.pathsep + env["PATH"]
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode={mode}\nrole=svc\nstamp=T\nHANDOFF_DIR="{(tmp_path / "srv" / "pgdt-devdb-handoff").as_posix()}"\n'
              'devdb_handoff\nprintf "pending: %s\\n" "$pending"\nprintf "failed: %s\\n" "${failed[@]}"\nprintf "summary: %s\\n" "${summary[@]}"\n')
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60), home


def test_the_handoff_folders_default_is_the_development_databases_and_outside_every_home():
    code = (REPO / "db" / "dev_database.py").read_text(encoding="utf-8")
    assert f'HANDOFF_DIR = "{_setting("HANDOFF_DIR")}"' in code and _setting("HANDOFF_DIR") == "/srv/pgdt-devdb-handoff"
    assert 'if [ "$role" = svc ]; then devdb_handoff; lineage_secret; fi' in SCRIPT                 # the role svc's alone: the reader's account needs no step
    assert '"$HOME" "user:' not in SCRIPT                                            # no ACL entry is ever given on the account's home


@needs_acl
def test_the_handoff_folder_and_its_acls_are_made_once_and_a_second_run_changes_nothing(tmp_path):
    reader = _me()                                                     # setfacl needs an account the host knows
    checked, home = _handoff(tmp_path, "check", reader)
    folder = tmp_path / "srv" / "pgdt-devdb-handoff"
    assert checked.returncode == 0 and not folder.exists(), checked.stdout + checked.stderr
    assert "pending: 3\n" in checked.stdout and f"+ install -d -m 0750 {folder.as_posix()}" in checked.stdout   # --check names each change
    home_acl = subprocess.run(["getfacl", "-cE", str(home)], capture_output=True, text=True, timeout=30).stdout
    first, _ = _handoff(tmp_path, "install", reader)
    assert first.returncode == 0 and "failed: \n" in first.stdout, first.stdout + first.stderr
    for entry in (f"user:{reader}:r-x", f"default:user:{reader}:r--"):
        assert f"+ setfacl -m {entry} {folder.as_posix()}" in first.stdout, entry
        acl = subprocess.run(["getfacl", "-cE", str(folder)], capture_output=True, text=True, timeout=30).stdout.splitlines()
        assert entry in acl, (entry, acl)
    assert folder.stat().st_mode & 0o777 == 0o750
    assert subprocess.run(["getfacl", "-cE", str(home)], capture_output=True, text=True, timeout=30).stdout == home_acl   # the home untouched
    for mode in ("install", "check"):
        again, _ = _handoff(tmp_path, mode, reader)
        assert again.returncode == 0 and "+ " not in again.stdout and "pending: 0\n" in again.stdout, again.stdout + again.stderr
    folder.chmod(0o755)                                                # a mode that differs is put back, and --check names it
    checked, _ = _handoff(tmp_path, "check", reader)
    assert f"+ chmod 0750 {folder.as_posix()}" in checked.stdout and "pending: 1\n" in checked.stdout


@needs_bash
def test_without_a_reader_the_folder_is_made_with_one_warning_and_no_acl(tmp_path):
    stubs = tmp_path / "stubs"
    _stub(stubs, "setfacl", 'echo "setfacl $* was called" >&2; exit 99\n')
    r, home = _handoff(tmp_path, "install", stubs=stubs)
    folder = tmp_path / "srv" / "pgdt-devdb-handoff"
    assert r.returncode == 0 and "was called" not in r.stderr and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("warning:")] == [
        f"warning: PGDT_DEVDB_READER is unset in {(home / 'host.env').as_posix()}, so no ACL lets the development account read "
        f"{folder.as_posix()}"]
    assert folder.is_dir() and "read by no one yet" in r.stdout


@needs_bash
def test_a_folder_with_no_acl_support_gets_no_acl_and_keeps_its_mode(tmp_path):
    stubs = tmp_path / "stubs"
    _stub(stubs, "getfacl", "echo 'getfacl: Operation not supported' >&2; exit 1\n")
    _stub(stubs, "setfacl", 'echo "setfacl $* was called" >&2; exit 99\n')
    r, _home = _handoff(tmp_path, "install", "pgdt-dev", stubs)
    assert r.returncode == 0 and "was called" not in r.stderr and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert "warning: getfacl cannot read the ACL of " in r.stdout and "no mode is widened" in r.stdout
    assert (tmp_path / "srv" / "pgdt-devdb-handoff").stat().st_mode & 0o777 == 0o750


@needs_bash
def test_a_handoff_folder_inside_the_home_gets_no_acl_so_the_home_is_never_searchable(tmp_path):
    stubs = tmp_path / "stubs"
    _stub(stubs, "setfacl", 'echo "setfacl $* was called" >&2; exit 99\n')
    (tmp_path / "home").mkdir()
    (tmp_path / "home").chmod(0o700)
    folder = tmp_path / "home" / "handoff"
    r, home = _handoff(tmp_path, "install", "pgdt-dev", stubs, folder)
    assert r.returncode == 0 and "was called" not in r.stderr and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert f"warning: {folder.as_posix()} is in {home.as_posix()}, so no ACL is set" in r.stdout
    assert folder.is_dir() and home.stat().st_mode & 0o777 == 0o700


@needs_bash
def test_a_default_folder_the_account_cannot_make_is_a_warning_with_the_administrators_command(tmp_path):
    if os.getuid() == 0:
        pytest.skip("root may write any folder")
    stubs = tmp_path / "stubs"
    _stub(stubs, "setfacl", 'echo "setfacl $* was called" >&2; exit 99\n')
    (tmp_path / "srv").mkdir()
    (tmp_path / "srv").chmod(0o555)                                    # root's /srv
    try:
        r, _home = _handoff(tmp_path, "install", "pgdt-dev", stubs)
    finally:
        (tmp_path / "srv").chmod(0o755)
    folder = tmp_path / "srv" / "pgdt-devdb-handoff"
    assert r.returncode == 0 and "+ " not in r.stdout and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert f"an administrator makes it once: sudo install -d -o {_me()} -m 0750 {folder.as_posix()}" in r.stdout and not folder.exists()


@needs_bash
def test_a_handoff_path_that_is_not_a_folder_is_not_done_and_left_alone(tmp_path):
    (tmp_path / "srv").mkdir()
    (tmp_path / "srv" / "pgdt-devdb-handoff").write_text("a file\n", encoding="utf-8")
    r, _home = _handoff(tmp_path, "install")
    assert "+ " not in r.stdout and "is not a folder of this account's" in r.stdout
    assert (tmp_path / "srv" / "pgdt-devdb-handoff").read_text(encoding="utf-8") == "a file\n"


@needs_bash
@pytest.mark.parametrize("role, gh", [("user", False), ("stg", True), ("svc", False), ("prd", True)])
def test_gh_tool_runs_for_the_accounts_that_deploy_alone(tmp_path, role, gh):
    """#2004: gh, the verifier of staging_deploy.py images, is installed for pgdt-stg and pgdt-prd only. install_tools, sourced, with fetch, run,
    gh_tool and backup_tools as functions that do nothing or say they ran."""
    home = tmp_path / "home"
    home.mkdir()
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=check\nrole={role}\nwork="$(mktemp -d)"\n'
              'fetch() { :; }\nrun() { :; }\nnvm_node() { :; }\ngh_tool() { echo "gh_tool ran"; }\nbackup_tools() { :; }\n'
              'flyway_tool() { :; }\npsql_tool() { :; }\nobservability_tools() { :; }\ninstall_tools\n')
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("gh_tool ran" in r.stdout) is gh


def _gh_tool(home, payload, pin):
    """gh_tool, sourced, in a temporary HOME: curl, a function, copies the payload; tar, a function, unpacks a stand-in gh that prints the pin's version."""
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=prd\nstamp=T\nwork="$(mktemp -d)"\nGH_SHA256={pin}\n'
              f'curl() {{ while [ "$1" != -o ]; do shift; done; cp "{payload.as_posix()}" "$2"; echo "$2" >> "$HOME/fetched"; }}\n'
              'tar() { mkdir -p "$4/gh_${GH_VERSION}_linux_amd64/bin"; printf \'#!/bin/sh\\necho "gh version %s (2026-12-01)"\\necho "https://x"\\n\' '
              '"$GH_VERSION" > "$4/gh_${GH_VERSION}_linux_amd64/bin/gh"; }\n'
              'gh_tool\nprintf "%s\\n" "${summary[@]}"\n')
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)


@needs_bash
def test_gh_is_put_in_place_only_with_its_pinned_checksum_the_old_file_kept_and_then_left_alone(tmp_path):
    home, payload = tmp_path / "home", tmp_path / "gh.tar.gz"
    gh = home / ".local" / "bin" / "gh"
    payload.write_bytes(b"a stand-in for the GitHub CLI's archive\n")
    pin = hashlib.sha256(payload.read_bytes()).hexdigest()
    gh.parent.mkdir(parents=True)
    gh.write_text("#!/bin/sh\necho 'gh version 2.0.0 (2021-08-23)'\n", encoding="utf-8")
    gh.chmod(0o755)
    r = _gh_tool(home, payload, "0" * 64)
    assert r.returncode == 1 and "gh.tar.gz: its sha256 is not the pinned one; nothing was installed" in r.stderr and "2.0.0" in gh.read_text(encoding="utf-8")
    r = _gh_tool(home, payload, pin)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "gh version 2.108.0" in gh.read_text(encoding="utf-8") and stat_mode(gh) == 0o755
    assert "2.0.0" in (home / ".local" / "bin" / "gh.before_T").read_text(encoding="utf-8")       # the file it replaced, kept beside it
    assert f"gh:       2.108.0, sha256 of the release asset, {home.as_posix()}/.local/bin/gh" in r.stdout
    r = _gh_tool(home, payload, pin)
    assert r.returncode == 0 and "ok: gh 2.108.0" in r.stdout and "+ " not in r.stdout
    assert len((home / "fetched").read_text(encoding="utf-8").splitlines()) == 2                 # in place: nothing fetched again


def stat_mode(path):
    return path.stat().st_mode & 0o777


RESTIC_TEST_VERSION = "0.17.3"     # a version for the stand-in only; the script's own pin is the Lead's


def _backup_tools(home, payloads, seven_pin, rclone_pin, restic_pin="", restic_version=RESTIC_TEST_VERSION):
    """backup_tools, sourced with the role svc, in a temporary HOME. curl, a function, copies the payload of the file -o names (7z.tar.xz,
    rclone.deb, restic.bz2) there and records it; tar, dpkg-deb and bzip2, functions, unpack a stand-in 7zz, rclone and restic that print the
    pinned versions (the host's xz and bzip2 are not needed). SEVEN_ZIP_SHA256, RCLONE_SHA256 and RESTIC_SHA256 are the pins given, and
    RESTIC_VERSION the version given (an empty pin: restic is not installed); the URLs are the script's."""
    script = (f'source "{SCRIPT_PATH.as_posix()}"\nmode=install\nrole=svc\nwork="$(mktemp -d)"\n'
              f'SEVEN_ZIP_SHA256={seven_pin}\nRCLONE_SHA256={rclone_pin}\nRESTIC_SHA256={restic_pin}\n'
              f'RESTIC_VERSION={restic_version}\nRESTIC_URL={_setting("RESTIC_URL")}\n'
              f'curl() {{ while [ "$1" != -o ]; do shift; done; case "$2" in *7z.tar.xz) cp "{payloads["7z"].as_posix()}" "$2" ;; '
              f'*restic.bz2) cp "{payloads["restic"].as_posix()}" "$2" ;; '
              f'*) cp "{payloads["rclone"].as_posix()}" "$2" ;; esac; echo "$2" >> "$HOME/fetched"; }}\n'
              'tar() { mkdir -p "$4"; printf \'#!/bin/sh\\necho "7-Zip (z) 26.06 (x64) : Copyright (c) 1999-2026 Igor Pavlov"\\n\' > "$4/7zz"; }\n'
              'dpkg-deb() { mkdir -p "$3/usr/bin"; printf \'#!/bin/sh\\necho "rclone v1.76.1"\\n\' > "$3/usr/bin/rclone"; }\n'
              f'bzip2() {{ printf \'#!/bin/sh\\necho "restic {restic_version} compiled with go1.23.3 on linux/amd64"\\n\'; }}\n'
              'backup_tools\nprintf "failed: %s\\n" "${failed[@]}"\n')
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=dict(os.environ, HOME=home.as_posix()), timeout=60)


@needs_bash
def test_7zz_and_rclone_are_put_in_place_only_with_their_pinned_checksums_and_then_left_alone(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    payloads = {"7z": tmp_path / "7z.tar.xz", "rclone": tmp_path / "rclone.deb", "restic": tmp_path / "restic.bz2"}
    payloads["7z"].write_bytes(b"a stand-in for 7-Zip's archive\n")
    payloads["rclone"].write_bytes(b"a stand-in for the rclone package\n")
    payloads["restic"].write_bytes(b"a stand-in for restic's compressed binary\n")
    pins = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in payloads.items()}
    seven, rclone = home / ".local" / "bin" / "7zz", home / ".local" / "bin" / "rclone"
    r = _backup_tools(home, payloads, "0" * 64, pins["rclone"], pins["restic"])
    assert r.returncode == 1 and "7z.tar.xz: its sha256 is not the pinned one; nothing was installed" in r.stderr
    assert not seven.exists() and not rclone.exists()
    r = _backup_tools(home, payloads, pins["7z"], "0" * 64, pins["restic"])
    assert r.returncode == 1 and "rclone.deb: its sha256 is not the pinned one" in r.stderr and seven.is_file() and not rclone.exists()
    r = _backup_tools(home, payloads, pins["7z"], pins["rclone"], pins["restic"])
    assert r.returncode == 0 and "failed: \n" in r.stdout, r.stdout + r.stderr
    assert seven.is_file() and rclone.is_file() and "ok: 7zz 26.06" in r.stdout and "+ install -D -m 755 " in r.stdout
    fetched = [pathlib.PurePosixPath(f).name for f in (home / "fetched").read_text(encoding="utf-8").splitlines()]
    assert fetched == ["7z.tar.xz", "7z.tar.xz", "rclone.deb", "rclone.deb", "restic.bz2"]
    r = _backup_tools(home, payloads, pins["7z"], pins["rclone"], pins["restic"])
    assert r.returncode == 0 and "ok: 7zz 26.06" in r.stdout and "ok: rclone 1.76.1" in r.stdout and "+ download" not in r.stdout
    assert f"ok: restic {RESTIC_TEST_VERSION}" in r.stdout
    assert len((home / "fetched").read_text(encoding="utf-8").splitlines()) == 5                 # in place: nothing fetched again


@needs_bash
def test_restic_is_installed_only_with_a_whole_pin_and_its_pinned_checksum(tmp_path):
    """Decision 0071: with no pin, nothing of restic is fetched or installed and `not done` names it; with a wrong checksum the download is
    refused; with the pin it is decompressed into ~/.local/bin/restic, the binary db/restic_store.py runs."""
    home = tmp_path / "home"
    home.mkdir()
    payloads = {"7z": tmp_path / "7z.tar.xz", "rclone": tmp_path / "rclone.deb", "restic": tmp_path / "restic.bz2"}
    for p in payloads.values():
        p.write_bytes(b"a stand-in for " + p.name.encode() + b"\n")
    pins = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in payloads.items()}
    restic = home / ".local" / "bin" / "restic"
    for version, pin in (("", ""), (RESTIC_TEST_VERSION, ""), ("", pins["restic"])):           # open or half-filled: nothing of restic
        r = _backup_tools(home, payloads, pins["7z"], pins["rclone"], pin, version)
        assert r.returncode == 0 and "failed: restic: no pin" in r.stdout and not restic.exists(), (version, pin)
        assert "restic.bz2" not in (home / "fetched").read_text(encoding="utf-8")
    r = _backup_tools(home, payloads, pins["7z"], pins["rclone"], "0" * 64)
    assert r.returncode == 1 and "restic.bz2: its sha256 is not the pinned one; nothing was installed" in r.stderr and not restic.exists()
    r = _backup_tools(home, payloads, pins["7z"], pins["rclone"], pins["restic"])
    assert r.returncode == 0 and "failed: \n" in r.stdout and restic.is_file(), r.stdout + r.stderr
    assert f"/v{RESTIC_TEST_VERSION}/restic_{RESTIC_TEST_VERSION}_linux_amd64.bz2, then check its sha256" in r.stdout
    assert re.search(r"^\+ install -D -m 755 \S+/restic \S+/home/\.local/bin/restic$", r.stdout, re.M)


# ---- the production account pgdt-prd (to-do E21b, RUNBOOK "Production on ESI"): conf/deploy/systemd/prd and prd_host_services, installed by --role prd

PRODUCTION = ("pgdt-prd-pubdb.service", "pgdt-prd-api.service", "pgdt-prd-web.service")
KEYCLOAK_UNITS = ("pgdt-prd-kcdb.service", "pgdt-prd-keycloak.service")
GATEWAY_COMPOSE = yaml.safe_load((REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8"))["services"]
PRD_ORIGIN = "https://members.example.test:8443"      # a made-up host: the real origin is a host setting, never in the tree
KEYCLOAK_SECRETS = ("KEYCLOAK_DB_PASSWORD", "KEYCLOAK_ADMIN", "KEYCLOAK_ADMIN_PASSWORD")


def _prd_exec(unit):
    return next(v for k, v in _sections(PRD_UNITS[unit])["Service"] if k == "ExecStart")


PRD_RESTIC = {"pgdt-prd-keycloak-restic": ("*-*-* 02:05:00 Asia/Tokyo", "15min"), "pgdt-prd-pub-restic": ("*-*-* 02:30:00 Asia/Tokyo", "2h"),
              "pgdt-prd-restic-check": ("Sun *-*-* 05:00:00 Asia/Tokyo", "50min")}


def test_the_prd_restic_units_are_enabled_ping_nothing_and_never_hold_the_repository_at_once():
    """Decision 0071, slice 2: pgdt-prd's two stores and its repository's check, as pgdt-svc's: enabled by the deploy (#1992), no Healthchecks
    ping of their own (pgdt-prd-restic-fresh judges them for restic-prd), the account's own Docker. Keycloak's run (02:05, 15 min) ends before
    pub's starts (02:30, 2 h), which ends before the judge (04:40), and Sunday's check (05:00, 50 min) ends before the monthly drill (06:00)."""
    for stem, (when, limit) in PRD_RESTIC.items():
        service, timer = _sections(PRD_UNITS[stem + ".service"])["Service"], _sections(PRD_UNITS[stem + ".timer"])
        assert [v for k, v in timer["Timer"] if k == "OnCalendar"] == [when] and timer["Install"] == [("WantedBy", "timers.target")], stem
        assert dict(timer["Timer"])["Persistent"] == "true", stem
        assert ("Type", "oneshot") in service and ("TimeoutStartSec", limit) in service and "liveness_ping" not in PRD_UNITS[stem + ".service"], stem
        assert ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in service and ht.unit_scripts(PRD_UNITS[stem + ".service"]) == []
        assert _prd_exec(stem + ".service").startswith("%h/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml --log %h/pgdt/logs/restic_"), stem
    assert _prd_exec("pgdt-prd-restic-check.service").endswith("--name repository check")


@pytest.mark.parametrize(("units", "stem", "at"), [("svc", "pgdt-restic-fresh", "04:50"), ("prd", "pgdt-prd-restic-fresh", "04:40")])
def test_each_restic_fresh_timer_parses_daily_persistent_and_enabled(units, stem, at):
    """#1992: each account's restic judge runs daily after its last restic backup's time limit, and the deploy enables it."""
    files = SVC_UNITS if units == "svc" else PRD_UNITS
    timer, service = _sections(files[stem + ".timer"]), _sections(files[stem + ".service"])
    assert [v for k, v in timer["Timer"] if k == "OnCalendar"] == [f"*-*-* {at}:00 Asia/Tokyo"], stem
    assert dict(timer["Timer"])["Persistent"] == "true" and timer["Install"] == [("WantedBy", "timers.target")], stem
    assert ("Type", "oneshot") in service["Service"] and ("TimeoutStartSec", "15min") in service["Service"] and "Install" not in service, stem


def test_the_production_units_are_stagings_under_the_production_profile_and_publish_on_the_site_address_only():
    assert list(DECLARED[ht.PRD_HOST_SERVICES]["production"]["units"]) == list(PRODUCTION)
    assert list(DECLARED[ht.PRD_HOST_SERVICES]["Keycloak"]["units"]) == list(KEYCLOAK_UNITS)
    for unit, twin in zip(PRODUCTION, STAGING, strict=True):
        text, service = PRD_UNITS[unit], _sections(PRD_UNITS[unit])["Service"]
        assert ("EnvironmentFile", "%h/pgdt/production/current.env") in service and ("Environment", "DOCKER_HOST=unix://%t/docker.sock") in service
        assert text.count("docker run ") == text.count("docker run --pull never ") == 1, unit
        assert " --network pgdt-prd " in _prd_exec(unit) and "pgdt-stg" not in text and "staging" not in text, unit
        assert _prd_exec(unit).split()[-1] == _exec_start(twin).split()[-1], unit                         # the same pin of the served file
        assert not re.search(r"\bpgdt-(api|web|pubdb):", text), unit
        assert "0.0.0.0" not in text and "127.0.0.1" not in text and "--network host" not in text and "--privileged" not in text, unit
        published = re.findall(r"(?:--publish|-p)[ =](\S+)", text)
        assert published == (['"$$PGDT_PRD_BIND":8443:8443'] if unit == "pgdt-prd-web.service" else []), unit
    for unit in KEYCLOAK_UNITS:
        assert not re.findall(r"(?:--publish|-p)[ =](\S+)", PRD_UNITS[unit]) and "127.0.0.1" not in PRD_UNITS[unit], unit   # administration by docker exec
    pubdb, web = PRD_UNITS["pgdt-prd-pubdb.service"], PRD_UNITS["pgdt-prd-web.service"]
    assert " --name pgdt_pub_prd " in pubdb and "ExecStop=%h/bin/docker stop --time 90 pgdt_pub_prd\n" in pubdb      # the pgdt_pub* name the backup admits
    assert "ExecStartPre=%h/bin/docker volume inspect $PGDT_PRD_PUB_VOLUME\n" in pubdb and "ExecStartPre=%h/bin/docker volume inspect $PGDT_PRD_BASEMAP_VOLUME\n" in web
    assert 'type=bind,source="$$PGDT_PRD_TLS_CERT",target=/certs/site.crt,readonly' in web
    assert 'type=bind,source="$$PGDT_PRD_TLS_KEY",target=/certs/site.key,readonly' in web and '"GATEWAY_TLS=/certs/site.crt /certs/site.key"' in web
    assert '--env GATEWAY_HOST="$$PGDT_PRD_HOST" ' in web and "sops" not in web                          # the served file's, from the host setting
    api = _prd_exec("pgdt-prd-api.service")
    assert '--env PGDT_ISSUER="$$PGDT_PRD_ORIGIN"/auth/realms/pgdt ' in api
    for unit in (*PRODUCTION, *KEYCLOAK_UNITS):
        assert not re.search(r"https?://[A-Za-z0-9]", PRD_UNITS[unit].replace("http://keycloak:8080", "").replace("http://otelcol:4318", "")), unit   # no origin of a host in a unit's text
    assert "--env PGDT_JWKS_URL=http://keycloak:8080/auth/realms/pgdt/protocol/openid-connect/certs " in api
    compose_api = GATEWAY_COMPOSE["api"]["environment"]
    assert compose_api["PGDT_EXPORT_DIR"] == "/exports" and f"--env PGDT_EXPORT_DIR={compose_api['PGDT_EXPORT_DIR']} " in api
    assert "--env PGDT_AUDIT_PATH=/audit/series_export.jsonl " in api and "/audit/series_export.jsonl" in compose_api["PGDT_AUDIT_PATH"]


def test_a_deploy_restarts_no_keycloak_unit_and_no_production_unit_pulls_one_in():
    for unit in PRODUCTION:
        unit_section = dict(_sections(PRD_UNITS[unit])["Unit"])
        for key in ("Wants", "Requires", "BindsTo", "PartOf", "Requisite"):
            assert "keycloak" not in unit_section.get(key, "") and "kcdb" not in unit_section.get(key, ""), (unit, key)
    for unit in KEYCLOAK_UNITS:
        assert "current.env" not in PRD_UNITS[unit], unit                                          # a release never changes what Keycloak runs


def test_the_keycloak_units_are_compose_yamls_services_with_its_digests_and_settings():
    kc, db = GATEWAY_COMPOSE["keycloak"], GATEWAY_COMPOSE["keycloak-db"]
    kc_run, db_run = _prd_exec("pgdt-prd-keycloak.service"), _prd_exec("pgdt-prd-kcdb.service")
    assert f" {kc['image']} start --import-realm'" in kc_run and kc["command"] == ["start", "--import-realm"]
    assert db_run.endswith(f" {db['image']}'")
    ident = dict(line.split("=", 1) for line in (REPO / "conf" / "gateway" / "env" / "prd.env").read_text(encoding="utf-8").splitlines()
                 if line and not line.startswith("#"))
    origin = {"GATEWAY_ORIGIN": '"$$PGDT_PRD_ORIGIN"', "KC_HOSTNAME": '"$$PGDT_PRD_ORIGIN"/auth'}          # the host setting, through %t
    for name, value in kc["environment"].items():
        if name in ("KC_HOSTNAME_ADMIN",):
            assert name not in kc_run                                                             # no console port: administration by docker exec
        elif "${" in str(value) and name not in origin:
            assert f" --env {name} " in kc_run, name                                              # a secret: by name, from sops
        else:
            assert f" --env {name}={origin.get(name, value)} " in kc_run, name
    assert f"--network-alias {kc['environment']['KC_DB_URL_HOST']} " in db_run and "--network-alias keycloak " in kc_run
    for name, value in db["environment"].items():
        assert (f" --env {name} " if "${" in str(value) else f" --env {name}={value} ") in db_run, name
    project = ident["GATEWAY_PROJECT"]
    assert f"--label com.docker.compose.project={project} --label com.docker.compose.service=keycloak " in kc_run
    assert f"--label com.docker.compose.project={project} --label com.docker.compose.service={kc['environment']['KC_DB_URL_HOST']} " in db_run
    assert f"--volume {ident['KEYCLOAK_VOLUME']}:/var/lib/postgresql/data " in db_run
    assert f"ExecStartPre=%h/bin/docker volume inspect {ident['KEYCLOAK_VOLUME']}\n" in PRD_UNITS["pgdt-prd-kcdb.service"]
    assert "source=%h/pgdt/repo/conf/gateway/realm-pgdt.json,target=/opt/keycloak/data/import/realm-pgdt.json,readonly" in kc_run
    for unit in ("pgdt-prd-pubdb.service", "pgdt-prd-api.service", *KEYCLOAK_UNITS):
        assert _prd_exec(unit).startswith("%h/.local/bin/sops exec-env --same-process %h/.config/pgdt/production.sops.env '"), unit
        text = PRD_UNITS[unit]
        for name in (*SECRETS, *KEYCLOAK_SECRETS):
            for m in re.finditer(rf"\b{name}\b", text):
                assert text[max(0, m.start() - 2):m.start()] == "$$", (unit, name)                 # a reference the shell expands, never a value
        assert not re.search(r"(?m)^Environment=\w*(PASSWORD|DSN|SECRET|TOKEN)", text), unit


@needs_bash
def test_the_keycloak_shell_hands_docker_names_and_keeps_the_values_in_its_environment(tmp_path):
    _stub(tmp_path / "home" / "bin", "docker", 'printf "%s\\n" "$@" > "$HOME/argv"; env > "$HOME/env"\n')
    values = {name: f"value-{i}-{name.lower()}" for i, name in enumerate(KEYCLOAK_SECRETS)}
    env = dict(os.environ, HOME=(tmp_path / "home").as_posix(), PGDT_PRD_ORIGIN=PRD_ORIGIN, **values)
    for unit in KEYCLOAK_UNITS:
        command = shlex.split(_prd_exec(unit))[-1].replace("$$", "$").replace("%h", (tmp_path / "home").as_posix())
        r = subprocess.run([BASH, "-c", command], capture_output=True, text=True, env=env, timeout=30)
        assert r.returncode == 0, r.stderr
        argv = (tmp_path / "home" / "argv").read_text(encoding="utf-8").splitlines()
        seen = (tmp_path / "home" / "env").read_text(encoding="utf-8")
        assert not [v for v in values.values() if any(v in a for a in argv)], unit
        assert argv[1:3] == ["--pull", "never"], unit
        if unit == "pgdt-prd-kcdb.service":
            assert f"POSTGRES_PASSWORD={values['KEYCLOAK_DB_PASSWORD']}" in seen
        else:
            assert f"KC_BOOTSTRAP_ADMIN_PASSWORD={values['KEYCLOAK_ADMIN_PASSWORD']}" in seen and f"KC_DB_PASSWORD={values['KEYCLOAK_DB_PASSWORD']}" in seen
            assert argv[-2:] == ["start", "--import-realm"] and f"KC_HOSTNAME={PRD_ORIGIN}/auth" in argv


@needs_bash
def test_check_of_the_role_prd_plans_its_units_and_the_backup_tools_and_enables_only_the_backup_timers(tmp_path):
    env, _ = _stand_in(tmp_path, modules=())
    home = tmp_path / "home"
    before = _tree(home)
    r = _run(env, "--role", "prd", "--check")
    out = r.stdout
    assert r.returncode == 1 and "was called" not in r.stderr and _tree(home) == before, out + r.stderr
    assert "summary (check, role prd):" in out
    assert "/7z2606-linux-x64.tar.xz, then check its sha256" in out and "/rclone-v1.76.1-linux-amd64.deb, then check its sha256" in out   # backup_tools
    assert "+ download https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_linux_amd64.tar.gz, then check its sha256" in out   # gh_tool
    assert re.search(r"^\+ install -D -m 755 \S+/gh_2\.108\.0_linux_amd64/bin/gh \S+/home/\.local/bin/gh$", out, re.M)
    assert re.search(r"^  gh:       2\.108\.0, sha256 of the release asset, \S+/home/\.local/bin/gh$", out, re.M)
    assert "devcontainers/cli" not in out and "modprobe" not in out                                  # the role user's alone
    assert "prometheus" not in out and "otelcol-contrib" not in out                                  # the role svc's binaries alone
    for unit in PRD_UNITS:
        assert re.search(rf"^\+ install -D -m 644 \S+ \S+/home/\.config/systemd/user/{re.escape(unit)}$", out, re.M), unit
    enabled = set(re.findall(r"^\+ systemctl --user enable --now (\S+)$", out, re.M))
    assert enabled == {"pgdt-docker-hygiene.timer", "pgdt-disk-budget.timer", "pgdt-prd-keycloak-backup.timer", "pgdt-prd-pub-backup.timer",
                       "pgdt-prd-offsite-backup.timer", "pgdt-prd-check-results.timer", *(f"{stem}.timer" for stem in PRD_RESTIC),
                       "pgdt-prd-restic-fresh.timer", "systemd-tmpfiles-clean.timer"}                                                   # the ping and every service: written only


@needs_bash
def test_keycloak_takes_its_origin_from_the_host_env_file_and_refuses_to_start_without_one(tmp_path):
    pre = [v for k, v in _sections(PRD_UNITS["pgdt-prd-keycloak.service"])["Service"] if k == "ExecStartPre" and "host_env.sh" in v]
    assert len(pre) == 1 and ("EnvironmentFile", "-%t/pgdt-prd-keycloak.env") in _sections(PRD_UNITS["pgdt-prd-keycloak.service"])["Service"]
    home, run = tmp_path / "home", tmp_path / "run"
    (home / "pgdt").mkdir(parents=True)
    run.mkdir()
    script = shlex.split(pre[0][len("/bin/bash -c "):])[0].replace("$$", "$").replace("%t", run.as_posix())
    script = script.replace("%h/pgdt/repo", REPO.as_posix())
    host_env = tmp_path / "host.env"
    env = {k: v for k, v in os.environ.items() if k != "PGDT_MEMBERS_SITE_ORIGIN"}
    env.update(HOME=home.as_posix(), PGDT_HOST_ENV=host_env.as_posix())
    host_env.write_text("PGDT_MEMBERS_SITE_ORIGIN=\n", encoding="utf-8", newline="\n")
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 1 and "PGDT_MEMBERS_SITE_ORIGIN" in r.stderr and not (run / "pgdt-prd-keycloak.env").exists()
    host_env.write_text(f"PGDT_MEMBERS_SITE_ORIGIN={PRD_ORIGIN}   # the made-up host\n", encoding="utf-8", newline="\n")
    r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (run / "pgdt-prd-keycloak.env").read_text(encoding="utf-8") == f"PGDT_PRD_ORIGIN={PRD_ORIGIN}\n"
