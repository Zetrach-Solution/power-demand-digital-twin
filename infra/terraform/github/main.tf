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

    # No merge queue (the project lead, 2026-12-09): a pull request merges once its required checks pass. The required check is not
    # strict, so a pull request based on an older main merges as it is (claude_publish.yml pushes an agent's commits without a rebase),
    # the database job runs on request only (#656), and main is checked after the merge by full_suite.yml, so a queue would only run
    # the unit jobs a second time.
  }
}

locals {
  labels = {
    "agent:ready" = { color = "c2e0c6", description = "Queued for an agent job: agent_dispatch.yml adds agent:work once a slot is free and blockers close" }
    "agent:work"  = { color = "0e8a16", description = "Starts an agent job (claude.yml); the dispatcher adds it, or a person to skip the queue" }
    "agent:db"    = { color = "1d76db", description = "With agent:work: the agent job reads the development database (claude_db.yml)" }
    "reserved"    = { color = "d93f0b", description = "The reviewer's doubt: the pull request waits for the project lead" }
  }

  # The environments adopted from the live repository by imports.tf, as live_snapshot.json recorded them.
  environments = ["agent-job", "production", "staging"]

  # The environments this code creates, which imports.tf therefore does not adopt. `production-deploy` holds promote.yml's deploy-svc job
  # (#981): deploy-svc needs the record job, whose environment `production` holds the promotion's one approval, so this one has no reviewer.
  created_environments = ["production-deploy"]

  # The environments only main may deploy to (a deployment branch policy of one custom pattern, `main`). `agent-job` holds the agents App's key
  # (claude_publish.yml); `production` gates promote.yml's record job and `production-deploy` holds its deploy job. The live ids of the first
  # two policies are in imports.tf; the third is created.
  main_only_environments = ["agent-job", "production", "production-deploy"]
}

resource "github_issue_label" "this" {
  for_each    = local.labels
  repository  = github_repository.this.name
  name        = each.key
  color       = each.value.color
  description = each.value.description
}

resource "github_repository_environment" "this" {
  for_each    = toset(concat(local.environments, local.created_environments))
  repository  = github_repository.this.name
  environment = each.key

  # production: a promotion waits for one of its reviewers, who may approve a run they dispatched themselves (one person promotes and approves).
  # Only production has reviewers; production-deploy runs after production's approval because its one job needs the job that waited for it.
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
