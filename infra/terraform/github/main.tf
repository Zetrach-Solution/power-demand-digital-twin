resource "github_repository" "this" {
  name       = var.repository
  visibility = "public" # decisions 0056 and 0057

  has_issues   = true
  has_projects = true # the tracker lives in an org project
  has_wiki     = false

  # The ruleset below alone limits main to merge commits; the repository allows squash as live.
  allow_merge_commit     = true
  allow_squash_merge     = true
  allow_rebase_merge     = false
  allow_auto_merge       = true # claude_publish.yml enables auto-merge on every agent pull request (decision 0066)

  delete_branch_on_merge = true

  vulnerability_alerts = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "github_repository_ruleset" "main" {
  repository  = github_repository.this.name
  name        = "main"
  target      = "branch"
  enforcement = "active"

  conditions {
    ref_name {
      include = ["~DEFAULT_BRANCH"]
      exclude = []
    }
  }

  # The admin bypass applies in pull-request mode only: an administrator merges through a pull request, never pushes.
  bypass_actors {
    actor_id    = 5 # the repository admin role
    actor_type  = "RepositoryRole"
    bypass_mode = "pull_request"
  }

  rules {
    deletion         = true
    non_fast_forward = true

    pull_request {
      required_approving_review_count   = 1
      require_code_owner_review         = true
      dismiss_stale_reviews_on_push     = true
      require_last_push_approval        = false
      required_review_thread_resolution = false
      allowed_merge_methods             = ["merge"]
    }

    required_status_checks {
      strict_required_status_checks_policy = false

      required_check {
        context        = "unit tests (no database)"
        integration_id = 15368 # GitHub Actions
      }
      # The only required check (issue #678): the database job runs on request only.
      # The end-to-end specs are not a required check: e2e.yml runs on request only.
    }

    # main merges through GitHub's merge queue (epic #1392): the required check runs again on the queued merge result (gates.yml,
    # `merge_group`), so a pull request that passes alone but breaks main with the ones queued ahead of it never lands. The required
    # check stays non-strict: the queue tests the merge result, so a pull request needs no update with main before it queues.
    # `gh pr merge --auto` (claude_publish.yml, dependabot_auto_merge.yml) enqueues once the pull request's own rules pass.
    # Provider 6.6.0: every argument has a default; all are stated here.
    merge_queue {
      merge_method                      = "MERGE" # the ruleset's only merge method (allowed_merge_methods above)
      grouping_strategy                 = "ALLGREEN"
      min_entries_to_merge              = 1
      min_entries_to_merge_wait_minutes = 0 # a group of one never waits for company
      max_entries_to_merge              = 5
      max_entries_to_build              = 5
      check_response_timeout_minutes    = 15
    }
  }
}

locals {
  labels = {
    "agent:ready" = { color = "c2e0c6", description = "Queued for an agent job: agent_dispatch.yml adds agent:work once a slot is free and blockers close" }
    "agent:work"  = { color = "0e8a16", description = "Starts an agent job (claude.yml); the dispatcher adds it, or a person to skip the queue" }
    "agent:db"    = { color = "1d76db", description = "With agent:work: the agent job reads the development database (claude_db.yml)" }
    "reserved"    = { color = "d93f0b", description = "The reviewer's doubt: the pull request waits for the project lead" }
    "infra/drift" = { color = "fbca04", description = "Configuration drift found by a read-only Terraform plan" }
  }

  # `terraform-apply` and `terraform-drift` hold the secrets of terraform.yml's two jobs and nothing else (decision 0088; RUNBOOK.md,
  # "Applying (pipeline)" and "Drift detection (Terraform)"): the agents App's key, the state database's write role or its SELECT-only role,
  # and the production reviewer ids.
  environments = ["agent-job", "production", "staging", "terraform-apply", "terraform-drift"]

  # The environments only main may deploy to (a deployment branch policy of one custom pattern, `main`). `agent-job` holds the agents App's key
  # (claude_publish.yml); `production` gates promote.yml's record and deploy jobs; `terraform-apply` and `terraform-drift` hold terraform.yml's
  # credentials. The live ids of the first two policies are in imports.tf; the last two are created by the first apply.
  main_only_environments = ["agent-job", "production", "terraform-apply", "terraform-drift"]
}

resource "github_issue_label" "this" {
  for_each    = local.labels
  repository  = github_repository.this.name
  name        = each.key
  color       = each.value.color
  description = each.value.description
}

resource "github_repository_environment" "this" {
  for_each    = toset(local.environments)
  repository  = github_repository.this.name
  environment = each.key

  # production: a promotion waits for one of its reviewers, who may approve a run they dispatched themselves (one person promotes and approves).
  prevent_self_review = false

  dynamic "reviewers" {
    for_each = each.key == "production" ? [var.production_reviewer_ids] : []
    content {
      users = reviewers.value
    }
  }

  dynamic "deployment_branch_policy" {
    for_each = contains(local.main_only_environments, each.key) ? [true] : []
    content {
      protected_branches     = false
      custom_branch_policies = true
    }
  }
}

resource "github_repository_environment_deployment_policy" "main" {
  for_each       = toset(local.main_only_environments)
  repository     = github_repository.this.name
  environment    = github_repository_environment.this[each.key].environment
  branch_pattern = "main"
}

# The organisation's runner group of the deploy runner pgdt-svc (decision 0073): this repository alone, and only promote.yml as main holds it.
# The repository is public (decisions 0056 and 0057), so the group must allow public repositories to admit it; the workflow restriction keeps
# every other workflow, and every other ref of promote.yml, off the runner. The runner's job-started hook (orchestration/host/deploy_runner_hook.sh)
# refuses the same jobs on the host, as defence in depth.
# Not here: the repository's approval of workflow runs from fork pull requests ("Require approval for all external contributors"). Provider
# 6.6.0 has no resource for it, nor has any release up to 6.13.0 (integrations/terraform-provider-github#2108): it stays a repository setting
# (RUNBOOK, "GitHub settings as code (Terraform)").
resource "github_actions_runner_group" "deploy" {
  name                       = "pgdt-deploy"
  visibility                 = "selected"
  selected_repository_ids    = [github_repository.this.repo_id]
  allows_public_repositories = true
  restricted_to_workflows    = true
  selected_workflows         = ["${var.owner}/${var.repository}/.github/workflows/promote.yml@refs/heads/main"]
}
