# The live state, adopted once; `terraform plan` on the live repository shows no change.

import {
  to = github_repository.this
  id = var.repository
}

import {
  to = github_repository_ruleset.main
  id = "${var.repository}:28723514"
}

import {
  for_each = local.labels
  to       = github_issue_label.this[each.key]
  id       = each.key
}

import {
  for_each = toset(local.environments)
  to       = github_repository_environment.this[each.key]
  id       = "${var.repository}:${each.key}"
}

# The deployment branch policy `main` of each environment in local.main_only_environments, by its live id (read 2026-12-14 from
# repos/{owner}/{repo}/environments/{environment}/deployment-branch-policies).
import {
  for_each = {
    "agent-job"  = "69496854"
    "production" = "70587265"
  }
  to = github_repository_environment_deployment_policy.main[each.key]
  id = "${var.repository}:${each.key}:${each.value}"
}

# The organisation's runner group pgdt-deploy, made by hand on 2026-12-12 (orgs/{org}/actions/runner-groups lists it with id 4).
import {
  to = github_actions_runner_group.deploy
  id = "4"
}
