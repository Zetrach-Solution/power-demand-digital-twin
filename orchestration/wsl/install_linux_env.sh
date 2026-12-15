#!/usr/bin/env bash
# A Linux-native PGDT checkout and environment inside Ubuntu, for Airflow's tasks (IWA-120).
#
#   first:  wsl -d Ubuntu-24.04 --cd ~ -- bash <the Windows checkout, as WSL sees it>/orchestration/wsl/install_linux_env.sh
#   again:  wsl -d Ubuntu-24.04 --cd ~ -- bash ~/pgdt/repo/orchestration/wsl/install_linux_env.sh
#   --env:  the environments alone (.venv and dbt/.venv), in the checkout this script is in. The deploy's move of
#           an ESI account's clone runs it (governance/host_tasks.py checkout --target clone), so a lock change in a
#           release needs no person. It makes no clone and changes
#           no git state. It uses the uv already on PATH when that is the pinned version (on the data platform account
#           pgdt-svc, the one install_user_env.sh put in ~/.local/bin), and then needs neither python3's venv module nor
#           a python3 of 3.12: uv makes the environments, on a Python 3.12 it finds or fetches itself when python3 is
#           another version (the ESI server's is 3.10). Otherwise it installs the pinned uv (from PyPI) if missing.
#   --dev:  the personal account's development checkout, where agent sessions work (RUNBOOK, "Development environment
#           (WSL)"): dev/ below, its environments, web/'s packages, `python` and `uv` commands and a scratch root. It never
#           touches repo/, the user timers or Airflow, and nothing scheduled runs from dev/. install_dev_prereqs_root.sh
#           (the project lead's, with sudo) runs once before it.
#
# What it makes, all under $PGDT_HOME (default ~/pgdt) but the last three (--dev only), nothing else:
#   tools/   a small venv holding uv (pinned below), installed from PyPI with pip
#   repo/    a clone of the Windows checkout's main branch (its path is the clone's
#            origin). Nothing is fetched from GitHub, so no credential is stored in
#            Linux. To update it, pull main in the Windows checkout first, then
#            `git pull` here.
#   repo/.venv   the project environment, built by uv from requirements_lock.txt, the
#            only source of dependency truth (CLAUDE.md). It is Linux's twin of the
#            Windows .venv, from the same lock file.
#   repo/dbt/.venv   dbt's own locked environment (CLAUDE.md), `uv sync --frozen` of
#            dbt/uv.lock; dbt's tests of the contracts run with it.
#   dev/     a clone of GitHub's main, made through governance/as_app.py as the agents App when PGDT_APP_KEY names
#            its key (a Windows path is translated; openssl opens the key by path inside as_app.py, and nothing here
#            reads or prints it), else a clone of SOURCE whose origin is then set to GitHub. core.autocrlf=false and
#            core.eol=lf. No credential is stored: fetch and push go through as_app.py. Its .venv and dbt/.venv are
#            built as repo/'s, and web/node_modules by `npm ci` when a Linux node 24.16 or later (within
#            24) is on PATH; without one that step is skipped, and said.
#   ~/.local/bin/python   when Linux has no `python`: a link to python3. The hook of .claude/settings.json starts
#            governance/gh_write_guard.py as `python`, and a hook that cannot start lets the tool call through. A `python`
#            inside a virtual environment (Airflow's, for one) or under /mnt/ is not Linux's: the caller's PATH can hold it.
#   ~/.local/bin/uv       when there is none yet: a link to tools/bin/uv, so a session runs CLAUDE.md's `uv` commands.
#   ~/pgdt_scratch        the root for scratch clones, on ext4 (PGDT_SCRATCH overrides).
#
# SOURCE, the checkout to clone, is the one this script is in, so the first run is made
# from the Windows checkout. Set PGDT_SOURCE to clone another.
#
# Needs python3.12 with venv support (Ubuntu's python3.12-venv package); installing that
# needs sudo, so it is the project lead's. No sudo here. Safe to run again: an existing
# clone is left as it is, and uv makes the environment match the lock file exactly
# (`uv pip sync`).
set -euo pipefail

mode=all
case "${1:-}" in
  "") ;;
  --env) mode=env ;;
  --dev) mode=dev ;;
  *) echo "usage: install_linux_env.sh [--env | --dev]" >&2; exit 2 ;;
esac
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PGDT_HOME="${PGDT_HOME:-$HOME/pgdt}"
SOURCE="${PGDT_SOURCE:-$(cd "$here/../.." && pwd)}"
PYTHON_VERSION=3.12
UV_VERSION=0.12.13
NODE_MAJOR=24          # web/package.json engines: node >=24.16.0 <25
NODE_MINOR=16

if [ "$(id -u)" = 0 ]; then echo "run this as the Linux user, not as root" >&2; exit 1; fi
case "$PGDT_HOME" in /mnt/*) echo "PGDT_HOME=$PGDT_HOME is on a Windows drive; keep it in the Linux home" >&2; exit 1 ;; esac
# --env with the uv on PATH at the pinned version (never a Windows one under /mnt/): uv makes every environment, so python3 needs
# no venv module, and when python3 is not 3.12, uv finds or fetches a 3.12 (VENV_PYTHON is then the version, not a path).
UV=""
if [ "$mode" = env ]; then
  path_uv="$(command -v uv || true)"
  case "$path_uv" in /mnt/*) path_uv="" ;; esac
  if [ -n "$path_uv" ] && [ "$("$path_uv" --version | cut -d' ' -f2)" = "$UV_VERSION" ]; then UV="$path_uv"; fi
fi
have="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
VENV_PYTHON="$(command -v python3)"
if [ "$have" != "$PYTHON_VERSION" ]; then
  [ -n "$UV" ] || { echo "python3 is $have, the lock file is built for $PYTHON_VERSION" >&2; exit 1; }
  VENV_PYTHON="$PYTHON_VERSION"
  echo "python3 is $have; uv ($UV) makes the environments on a Python $PYTHON_VERSION it finds or fetches"
fi
if [ -z "$UV" ]; then
  python3 -c 'import ensurepip' 2>/dev/null || {
    echo "python3 cannot make a venv: Ubuntu's python${PYTHON_VERSION}-venv package is missing." >&2
    echo "Installing it needs sudo; ask the project lead, or put uv $UV_VERSION on PATH and run --env." >&2
    exit 1
  }
fi

mkdir -p "$PGDT_HOME"
# Start from the Linux home. `wsl` keeps the Windows working directory, and if that is
# a git worktree its .git file names a Windows path Linux git cannot follow; git then
# stops even on `git config --global` (seen on 2026-09-13).
cd "$HOME"

# uv, in its own small venv, at the pinned version, unless --env found it on PATH
if [ -z "$UV" ]; then
  UV="$PGDT_HOME/tools/bin/uv"
  if [ ! -x "$UV" ] || [ "$("$UV" --version | cut -d' ' -f2)" != "$UV_VERSION" ]; then
    [ -x "$PGDT_HOME/tools/bin/pip" ] || python3 -m venv "$PGDT_HOME/tools"
    "$PGDT_HOME/tools/bin/pip" install --upgrade pip
    "$PGDT_HOME/tools/bin/pip" install "uv==$UV_VERSION"
  fi
fi
"$UV" --version

# The environments of the checkout $1, each from its lock file and nothing else: .venv from requirements_lock.txt, and
# dbt's own dbt/.venv from dbt/uv.lock. Each keeps a record of the lock it was built from, .lock_sha256. Under set -e a
# failed step stops the script before the records are written, so only a full, successful rebuild vouches for itself.
# repo/'s versions record stays $PGDT_HOME/installed-versions.txt (docs/runbook/airflow_wsl.md); another checkout keeps
# its own in .venv.
build_env() {
  local versions="$PGDT_HOME/installed-versions.txt"
  [ "$1" = "$PGDT_HOME/repo" ] || versions="$1/.venv/installed-versions.txt"
  cd "$1"
  if [ ! -x .venv/bin/python ]; then
    "$UV" venv .venv --python "$VENV_PYTHON"
  fi
  rm -f .venv/.lock_sha256 dbt/.venv/.lock_sha256   # a failed rebuild must not leave an old record vouching for a half-built environment
  "$UV" pip sync -p .venv/bin/python requirements_lock.txt
  # the repository itself, after the sync (which would remove it): `import dt` then works from any folder. No dependency is added.
  "$UV" pip install -p .venv/bin/python -e . --no-deps --no-build-isolation
  # the scenario engine's package, so that the DAG scenario_run's tasks import pddt_scenarios.job; its extras (lake, tracking, jobs: PyIceberg,
  # PyArrow, MLflow, psycopg) are in the lock and already synced, so --no-deps adds nothing but the package and its entry points
  "$UV" pip install -p .venv/bin/python -e packages/scenario-engine --no-deps --no-build-isolation
  .venv/bin/python -c "import sys, numpy, pandas, scipy, geopandas, pddt_scenarios.job; print('project environment:', sys.version.split()[0], 'numpy', numpy.__version__, 'pandas', pandas.__version__)"
  "$UV" pip freeze -p .venv/bin/python > "$versions"
  # dbt's own locked environment, on the system python3 when it is 3.12, so uv downloads no interpreter; then its record
  "$UV" sync --frozen --project dbt --python "$VENV_PYTHON"
  sha256sum dbt/uv.lock | cut -d' ' -f1 > dbt/.venv/.lock_sha256
  # The environment's record of what it was built from, written last, so a build that stopped part way vouches for nothing.
  sha256sum requirements_lock.txt | cut -d' ' -f1 > .venv/.lock_sha256
  echo "done: $1 with .venv from lock $(cut -c1-12 .venv/.lock_sha256), dbt/.venv from $(cut -c1-12 dbt/.venv/.lock_sha256); versions in $versions"
}

if [ "$mode" = env ]; then
  target="$(cd "$here/../.." && pwd)"
  # never the Windows checkout: its .venv is the Windows one, and uv would replace it
  case "$target" in /mnt/*) echo "--env builds the Linux clone's environment; $target is on a Windows drive" >&2; exit 1 ;; esac
  build_env "$target"
  exit 0
fi

# the clone. Seen from Linux, the Windows checkout is owned by root, so git refuses it
# as "dubious ownership". For a local clone git honours the exception only from the
# user's own config: `-c safe.directory=...`, GIT_CONFIG_* variables and --upload-pack
# were all tried on 2026-09-13 and all refused. So one entry, for exactly the checkout
# cloned from, goes into the Linux user's ~/.gitconfig. It is added once, and it also
# lets a later `git pull` in the clone reach the Windows checkout. To remove it:
#   git config --global --unset safe.directory "<SOURCE>/.git"
trust_source() {
  case "$SOURCE" in
    /mnt/*)
      if ! git config --global --get-all safe.directory 2>/dev/null | grep -qxF "$SOURCE/.git"; then
        git config --global --add safe.directory "$SOURCE/.git"
      fi ;;
  esac
}

if [ "$mode" = dev ]; then
  DEV="$PGDT_HOME/dev"
  GITHUB_URL=https://github.com/Zetrach-Solution/power-demand-digital-twin.git   # --dev alone reaches GitHub; the rebuild never does
  # The agents App's key as a path Linux can open. PGDT_APP_KEY may hold a Windows path, with a CR or a BOM when it
  # was read from a Windows file. Only the path is handled here.
  key="${PGDT_APP_KEY:-}"
  key="${key%$'\r'}"
  key="${key#$'\xef\xbb\xbf'}"
  case "$key" in [A-Za-z]:\\*|[A-Za-z]:/*) key="$(wslpath -u "$key" 2>/dev/null || true)" ;; esac
  if [ ! -d "$DEV/.git" ]; then
    if [ -n "$key" ] && [ -f "$key" ] && command -v openssl > /dev/null; then
      echo "dev: cloning $GITHUB_URL through as_app.py as the agents App"
      PGDT_APP_KEY="$key" python3 -I "$here/../../governance/as_app.py" -- \
        git clone --branch main -c core.autocrlf=false -c core.eol=lf "$GITHUB_URL" "$DEV"
    else
      echo "dev: PGDT_APP_KEY names no key file, or openssl is missing; cloning $SOURCE, then origin is set to GitHub"
      trust_source
      git clone --branch main -c core.autocrlf=false -c core.eol=lf "$SOURCE" "$DEV"
    fi
  fi
  git -C "$DEV" config core.autocrlf false
  git -C "$DEV" config core.eol lf
  git -C "$DEV" remote set-url origin "$GITHUB_URL"
  echo "dev: $(git -C "$DEV" rev-parse --abbrev-ref HEAD) at $(git -C "$DEV" log -1 --oneline); origin $GITHUB_URL"

  build_env "$DEV"

  # web/, with a Linux node only: while the Windows PATH is appended, `node` and `npm` can be Windows programs under /mnt/
  node="$(command -v node || true)"
  case "$node" in /mnt/*) node="" ;; esac
  if [ -z "$node" ]; then
    echo "web: SKIPPED, no Linux node on PATH; after install_dev_prereqs_root.sh, run --dev again"
  else
    IFS=. read -r nmaj nmin _ <<< "$("$node" -p 'process.versions.node')"
    if [ "$nmaj" = "$NODE_MAJOR" ] && [ "$nmin" -ge "$NODE_MINOR" ]; then
      (cd "$DEV/web" && PATH="$(dirname "$node"):$PATH" "$(dirname "$node")/npm" ci)
    else
      echo "web: SKIPPED, $node is $nmaj.$nmin; web/package.json asks for $NODE_MAJOR.$NODE_MINOR or later within $NODE_MAJOR"
    fi
  fi

  mkdir -p "$HOME/.local/bin"
  # `uv` for a session's own commands (CLAUDE.md): the pinned one above, when ~/.local/bin has no `uv` yet
  [ -e "$HOME/.local/bin/uv" ] || [ -L "$HOME/.local/bin/uv" ] || ln -s "$UV" "$HOME/.local/bin/uv"
  echo "uv: $HOME/.local/bin/uv -> $(readlink -f "$HOME/.local/bin/uv")"

  # `python` for the hook of .claude/settings.json, when Linux has none. Decided from the system, not from `command -v`:
  # the caller's PATH can lead with a virtual environment (Airflow's venv), whose `python` would win and is not Linux's.
  # system_command NAME: the first NAME on PATH that is neither in a venv (pyvenv.cfg one level above its bin) nor under /mnt/.
  system_command() {
    local dir
    local -a dirs
    IFS=: read -r -a dirs <<< "$PATH"
    for dir in "${dirs[@]}"; do
      [ -n "$dir" ] && [ -x "$dir/$1" ] || continue
      case "$dir" in /mnt/*) continue ;; esac
      [ -f "${dir%/*}/pyvenv.cfg" ] && continue
      echo "$dir/$1"
      return 0
    done
    return 0                      # none: an empty answer, never a failure that set -e would stop on
  }
  py="$(system_command python)"
  if [ -z "$py" ]; then
    py3="$(system_command python3)"
    [ -e "$HOME/.local/bin/python" ] || ln -s "${py3:-$(command -v python3)}" "$HOME/.local/bin/python"
    echo "python: $HOME/.local/bin/python -> $(readlink "$HOME/.local/bin/python")"
  else
    echo "python: $py"
  fi
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) echo "python, uv: $HOME/.local/bin is not on this shell's PATH; Ubuntu's ~/.profile adds it at the next login" ;;
  esac

  scratch="${PGDT_SCRATCH:-$HOME/pgdt_scratch}"
  case "$scratch" in /mnt/*) echo "PGDT_SCRATCH=$scratch is on a Windows drive; keep it in the Linux home" >&2; exit 1 ;; esac
  mkdir -p "$scratch"
  echo "done: development checkout $DEV, scratch root $scratch"
  exit 0
fi

if [ ! -d "$PGDT_HOME/repo/.git" ]; then
  trust_source
  git clone --branch main "$SOURCE" "$PGDT_HOME/repo"
fi
echo "clone: $(git -C "$PGDT_HOME/repo" rev-parse --abbrev-ref HEAD) at $(git -C "$PGDT_HOME/repo" log -1 --oneline)"

build_env "$PGDT_HOME/repo"
