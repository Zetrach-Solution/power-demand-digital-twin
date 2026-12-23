#!/usr/bin/env bash
# The two jobs of terraform.yml for infra/terraform/github (decision 0088; RUNBOOK.md, "Applying (pipeline)" and "Drift detection
# (Terraform)"), run from the repository root:
#
#   bash .github/scripts/terraform_github.sh apply   init with the committed lock, plan -out, the destroy guard, apply of that saved plan
#   bash .github/scripts/terraform_github.sh drift   a plan that never applies (-lock=false -detailed-exitcode): 2 opens or updates the one
#                                                    open issue labelled infra/drift, 0 closes it, anything else fails the run
#
# The state is in HCP Terraform (versions.tf's cloud block, execution mode Local): TF_CLOUD_ORGANIZATION names the organization and
# TF_TOKEN_app_terraform_io carries the token; Terraform runs on this runner.
#
# The logs are public. Terraform's output goes to files of this job's user alone; the log and the job summary get resource addresses, action
# counts and Terraform's own error lines, never an attribute value. A missing secret, a missing binary or any failed step fails the run by
# name: nothing is skipped quietly.
set -euo pipefail

mode="${1:?apply or drift}"
dir="${TF_DIR:?}"
out="$(mktemp -d "${RUNNER_TEMP:?}/terraform.XXXXXX")"

for v in TF_CLOUD_ORGANIZATION TF_TOKEN_app_terraform_io GITHUB_TOKEN TF_VAR_production_reviewer_ids; do
  [ -n "${!v:-}" ] || { echo "::error::$v is empty: the repository variable or the environment's secret is missing (RUNBOOK.md, \"Applying (pipeline)\")"; exit 1; }
done
command -v terraform > /dev/null || { echo "::error::no terraform on this runner: the hashicorp/setup-terraform step did not run"; exit 1; }

tf() {   # tf <subcommand> <args...>: Terraform's output to a file; on an error (exit 1), its error lines alone
  local sub="$1" rc=0
  shift
  terraform -chdir="$dir" "$sub" -no-color "$@" > "$out/$sub.log" 2>&1 || rc=$?
  if [ "$rc" -eq 1 ]; then
    echo "::error::terraform $sub failed"
    grep -E '^(│ )?Error' "$out/$sub.log" | head -n 20 || true
  fi
  return "$rc"
}

plan_json() { terraform -chdir="$dir" show -json "$out/tfplan"; }

# "<actions> <address>" for each resource the plan changes or imports: addresses only, never a value.
changes() {
  plan_json | jq -r '.resource_changes[]? | select(.change.actions != ["no-op"] or .change.importing != null)
    | "\(.change.actions | join("+"))\(if .change.importing then " (import)" else "" end) \(.address)"'
}

counts() {
  plan_json | jq -r '[.resource_changes[]? | .change.actions | join("+")] | group_by(.) | map("\(.[0]): \(length)") | join(", ")'
}

case "$mode" in
apply)
  [ "${GITHUB_REF:-}" = refs/heads/main ] || { echo "::error::the apply runs from main only, not ${GITHUB_REF:-?}"; exit 1; }
  tf init -input=false -lockfile=readonly
  tf plan -input=false -out="$out/tfplan"
  changes > "$out/changes.txt"
  {
    echo "### terraform apply, infra/terraform/github at ${GITHUB_SHA:-?}"
    echo "Actions: $(counts)"
    echo '```'
    cat "$out/changes.txt"
    echo '```'
  } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  cat "$out/changes.txt"
  # The destroy guard: a delete or a replace is applied only when the dispatch input allow_destroy names its exact address.
  refused="$(plan_json | jq -r --arg allow "${ALLOW_DESTROY:-}" '($allow | split(" ") | map(select(length > 0))) as $ok
    | .resource_changes[]? | select(.change.actions | index("delete")) | .address | select(. as $a | $ok | index($a) | not)')"
  if [ -n "$refused" ]; then
    echo "::error::the plan deletes or replaces what allow_destroy does not name; nothing was applied:"
    echo "$refused"
    exit 1
  fi
  if [ ! -s "$out/changes.txt" ]; then
    echo "No changes. The live settings are what main declares."
    exit 0
  fi
  tf apply -input=false "$out/tfplan"
  grep -E '^Apply complete!' "$out/apply.log" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  ;;
drift)
  [ "${GITHUB_REF:-}" = refs/heads/main ] || { echo "::error::the drift plan runs from main only, not ${GITHUB_REF:-?}"; exit 1; }
  tf init -input=false -lockfile=readonly
  rc=0
  tf plan -input=false -lock=false -detailed-exitcode -out="$out/tfplan" || rc=$?
  [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ] || { echo "::error::the drift plan could not be made (exit $rc)"; exit 1; }
  . .github/scripts/github_rest.sh
  rest_init "${ISSUE_TOKEN:?}"
  open="$(rest_list "issues?labels=infra%2Fdrift&state=open&per_page=100" '.' | jq -r '[.[] | select(.pull_request == null) | .number] | min // empty')"
  run="${GITHUB_SERVER_URL:?}/${GITHUB_REPOSITORY:?}/actions/runs/${GITHUB_RUN_ID:?}"
  if [ "$rc" -eq 0 ]; then
    echo "No drift: the live settings are what main declares."
    if [ -n "$open" ]; then
      jq -n --arg b "No drift at \`${GITHUB_SHA:-?}\` ($run): closed by terraform.yml." '{body: $b}' > "$out/comment.json"
      rest_post "issues/$open/comments" "$out/comment.json"
      jq -n '{state: "closed", state_reason: "completed"}' > "$out/close.json"
      rest_patch "issues/$open" "$out/close.json"
      echo "closed #$open"
    fi
    exit 0
  fi
  changes > "$out/changes.txt"
  cat "$out/changes.txt"
  body="$(printf 'The daily drift plan of `infra/terraform/github` at `%s` differs from the live GitHub settings (%s).\n\nActions: %s\n\n```\n%s\n```\n\nDecide which side is right (RUNBOOK.md, "Drift detection (Terraform)"): make the code say what is wanted in a pull request, or dispatch `terraform.yml` with `run: apply`.' \
    "${GITHUB_SHA:-?}" "$run" "$(counts)" "$(cat "$out/changes.txt")")"
  if [ -n "$open" ]; then
    jq -n --arg b "$body" '{body: $b}' > "$out/comment.json"
    rest_post "issues/$open/comments" "$out/comment.json"
    echo "updated #$open"
  else
    jq -n --arg b "$body" '{title: "Drift: infra/terraform/github differs from the live GitHub settings", body: $b, labels: ["infra/drift"]}' > "$out/issue.json"
    rest_post "issues" "$out/issue.json"
    echo "opened an issue labelled infra/drift"
  fi
  echo "::warning::drift found; see the issue labelled infra/drift"
  ;;
*)
  echo "::error::unknown mode $mode: apply or drift"
  exit 1
  ;;
esac
