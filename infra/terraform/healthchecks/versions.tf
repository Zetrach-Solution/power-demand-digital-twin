terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    healthchecksio = {
      source  = "kristofferahl/healthchecksio"
      version = "= 2.0.0"
    }
  }

  # The state lives on the ESI development Postgres, as infra/terraform/github's does, in a schema of its own so the two
  # configurations never share a state. It holds the ping URLs: the connection string is never in the repository, export
  # PG_CONN_STR (the pg backend reads it) before `init`.
  backend "pg" {
    schema_name = "terraform_healthchecks"
  }
}

provider "healthchecksio" {
  api_key = var.healthchecks_api_key
}
