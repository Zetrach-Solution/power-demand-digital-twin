variable "healthchecks_api_key" {
  description = "The Healthchecks.io project's read-write API key. Given as TF_VAR_healthchecks_api_key from the project lead's secret store; never in a file."
  type        = string
  sensitive   = true
  nullable    = false
}

variable "existing_check_ids" {
  description = "For the first apply only: the UUID of each check that already exists on the account, by the key of local.checks, so the apply adopts it rather than creating a second one. Given as TF_VAR_existing_check_ids from the secret store (a ping URL holds its UUID); empty once the state holds the checks."
  type        = map(string)
  default     = {}
}

variable "deferred_checks" {
  description = "Keys of local.checks to leave out of this apply, while the free plan's limit has no slot for them (RUNBOOK, \"The free plan's limit\"). Empty once every check fits. A key that is already in the state must not be deferred: prevent_destroy refuses the plan."
  type        = set(string)
  default     = []
  nullable    = false
}
