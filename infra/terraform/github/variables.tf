variable "owner" {
  description = "The GitHub organisation that owns the repository."
  type        = string
  default     = "Zetrach-Solution"
}

variable "repository" {
  description = "The repository name."
  type        = string
  default     = "power-demand-digital-twin"
}

# The required reviewers of the environment `production`, by numeric GitHub user id. No default, and never written into the repository:
# the operator sets it in the shell that runs `terraform plan` and `terraform apply` (RUNBOOK, "GitHub settings as code (Terraform)"):
#   export TF_VAR_production_reviewer_ids='[<id>]'      # the `id` field of the REST API's users/<login>
variable "production_reviewer_ids" {
  description = "The numeric GitHub user ids of the required reviewers of the environment production (one to six; one approval suffices)."
  type        = list(number)

  validation {
    condition     = length(var.production_reviewer_ids) >= 1 && length(var.production_reviewer_ids) <= 6
    error_message = "The environment production needs one to six required reviewers."
  }
}
