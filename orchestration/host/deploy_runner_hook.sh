#!/usr/bin/env bash
# The job-started hook of an ESI account's deploy runner (decision 0073; RUNBOOK, "Deploying to an ESI account"): any exit but 0 fails the job before a step runs.
# An accepted job's checkouts, its workspace and this clone (its working directory), lose a .git/config.lock or .git/index.lock that a cancelled job left
# (#355; actions/checkout has no option for it): one older than 10 minutes that no git process (pgrep) names is moved to .git/archive/, never deleted.
REPOSITORY=Zetrach-Solution/power-demand-digital-twin
refuse() { echo "deploy_runner_hook: refused: $1; this runner takes promote.yml and agent_telemetry.yml (#582) on main of $REPOSITORY only (decision 0073)" >&2; exit 1; }
[ "${GITHUB_REPOSITORY:-}" = "$REPOSITORY" ] || refuse "the repository is '${GITHUB_REPOSITORY:-}'"
[[ "${GITHUB_EVENT_NAME:-}" =~ ^(workflow_dispatch|workflow_run)$ ]] || refuse "the event is '${GITHUB_EVENT_NAME:-}'"
[ "${GITHUB_REF:-}" = refs/heads/main ] || refuse "the ref is '${GITHUB_REF:-}'"
[[ "${GITHUB_WORKFLOW_REF:-}" =~ ^$REPOSITORY/\.github/workflows/(promote|agent_telemetry)\.yml@refs/heads/main$ ]] && wf="${BASH_REMATCH[1]}.yml" || refuse "the workflow is '${GITHUB_WORKFLOW_REF:-}'"
for repo in ${GITHUB_WORKSPACE:+"$GITHUB_WORKSPACE"} "$(cd "$(dirname "$0")/../.." && pwd -P)"; do
  for lock in "$repo/.git/config.lock" "$repo/.git/index.lock"; do
    [ -n "$(find "$lock" -maxdepth 0 -type f -mmin +10 2> /dev/null)" ] || continue
    pids=$(pgrep git) || [ $? = 1 ] || { echo "deploy_runner_hook: kept $lock: pgrep failed" >&2; continue; }
    for pid in $pids; do { readlink "/proc/$pid/cwd"; tr '\0' ' ' < "/proc/$pid/cmdline"; } 2> /dev/null | grep -qF "$repo" && continue 2; done
    mkdir -p "$repo/.git/archive" && mv "$lock" "$repo/.git/archive/${lock##*/}.$(date -u +%Y%m%dT%H%M%SZ)" && echo "deploy_runner_hook: moved $lock (older than 10 minutes, no git process) to $repo/.git/archive/"
  done
done
echo "deploy_runner_hook: accepted $wf on main ($GITHUB_EVENT_NAME)"
