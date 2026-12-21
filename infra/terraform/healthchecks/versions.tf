terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    healthchecksio = {
      source  = "kristofferahl/healthchecksio"
      version = "= 2.0.0"
    }
  }

  # The state lives in the database terraform_state on pgdt-db of pgdt-svc, the warehouse of record's server, which
  # pgBackRest backs up (decision 0085; never on pgdt-dev-db), in a schema of its own so the two configurations never share a state. It holds the
  # ping URLs, so the read-only role terraform_ro cannot read it. The connection string is never in the repository:
  # the pg backend reads PG_CONN_STR from the environment.
  backend "pg" {
    schema_name = "terraform_healthchecks"
  }
}

provider "healthchecksio" {
  api_key = var.healthchecks_api_key
}
