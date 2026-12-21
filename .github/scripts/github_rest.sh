# GitHub's REST API for a workflow step on the runner pool on ESI, whose image has curl and jq but not the gh CLI (RUNBOOK,
# "Runner pool on ESI"). Sourced, never run:  . .github/scripts/github_rest.sh; rest_init "$TOKEN"
#
# The token reaches curl in a header file readable by this job's user alone (printf is a builtin, so the token is on no process's argv). The file is
# removed when the step ends, so a later step, the model's included, never finds it.

rest_init() {   # rest_init <token>: the header file for the calls below, and the repository's API root
  local old
  old="$(umask)"
  umask 077
  REST_HDR="$(mktemp "${RUNNER_TEMP:?}/rest.XXXXXX")"
  umask "$old"
  trap 'rm -f "$REST_HDR"' EXIT
  printf 'Authorization: Bearer %s\nAccept: application/vnd.github+json\nX-GitHub-Api-Version: 2022-11-28\n' "$1" > "$REST_HDR"
  REST_API="${GITHUB_API_URL:?}/repos/${GITHUB_REPOSITORY:?}"
}

rest_get() {    # rest_get <path under the repository>: the response body
  curl -fsS --retry 3 -H @"$REST_HDR" "$REST_API/$1"
}

rest_raw() {    # rest_raw <contents/PATH?ref=SHA>: a file's bytes (Accept: application/vnd.github.raw; the contents API serves up to 100 MB this way)
  local h rc
  h="$(mktemp "${RUNNER_TEMP:?}/restraw.XXXXXX")"
  sed 's#^Accept:.*#Accept: application/vnd.github.raw#' "$REST_HDR" > "$h"
  rc=0
  curl -fsS --retry 3 -H @"$h" "$REST_API/$1" || rc=$?
  rm -f "$h"
  return "$rc"
}

rest_list() {   # rest_list <path with per_page=100> <jq path to the page's array>: the items of every page as one JSON array (at most 30 pages)
  local page=1 out
  while [ "$page" -le 30 ]; do
    out="$(rest_get "$1&page=$page")" || return 1
    jq -c "$2 | .[]" <<<"$out"
    if [ "$(jq "$2 | length" <<<"$out")" -lt 100 ]; then break; fi
    page=$((page + 1))
  done | jq -s .
}

rest_post() {   # rest_post <path under the repository> <JSON file>: one POST, never retried (a retry could post twice)
  curl -fsS -X POST -H @"$REST_HDR" --data-binary @"$2" "$REST_API/$1" > /dev/null
}

rest_patch() {  # rest_patch <path under the repository> <JSON file>: one PATCH (an issue's state, say)
  curl -fsS -X PATCH -H @"$REST_HDR" --data-binary @"$2" "$REST_API/$1" > /dev/null
}
