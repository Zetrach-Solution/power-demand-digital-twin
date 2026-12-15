terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    github = {
      source  = "integrations/github"
      version = "= 6.6.0"
    }
  }

  # The state lives in its own database on the ESI development Postgres. The connection string is
  # never in the repository: export PG_CONN_STR (the pg backend reads it) before `init`.
  backend "pg" {}
}

provider "github" {
  owner = var.owner
  # The token comes from GITHUB_TOKEN in the environment.
}
