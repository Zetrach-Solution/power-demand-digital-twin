terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    github = {
      source  = "integrations/github"
      version = "= 6.6.0"
    }
  }

  # The state lives in the database terraform_state on pgdt-db of pgdt-svc, the warehouse of record's server, which
  # pgBackRest backs up (decision 0085), in a schema of its own; never on the development database pgdt-dev-db. The connection string is never in the repository: the
  # pg backend reads PG_CONN_STR from the environment (RUNBOOK.md, "GitHub settings as code (Terraform)").
  backend "pg" {
    schema_name = "terraform_github"
  }
}

provider "github" {
  owner = var.owner
  # The token comes from GITHUB_TOKEN in the environment.
}
