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
# it is the variable TF_VAR_production_reviewer_ids of the environment terraform-apply, which the apply job reads (RUNBOOK, "GitHub settings
# as code (Terraform)"), for example '[<id>]' with the `id` field of the REST API's users/<login>.
variable "production_reviewer_ids" {
  description = "The numeric GitHub user ids of the required reviewers of the environment production (one to six; one approval suffices)."
  type        = list(number)

  validation {
    condition     = length(var.production_reviewer_ids) >= 1 && length(var.production_reviewer_ids) <= 6
    error_message = "The environment production needs one to six required reviewers."
  }
}
