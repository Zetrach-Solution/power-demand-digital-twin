terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    healthchecksio = {
      source  = "kristofferahl/healthchecksio"
      version = "= 2.0.0"
    }
  }

  # The state lives in the HCP Terraform workspace pgdt-healthchecks, execution mode Local, its own workspace so the two
  # configurations never share a state (decision 0088). It holds the ping URLs. The organization is not in the repository:
  # Terraform reads TF_CLOUD_ORGANIZATION, and the token TF_TOKEN_app_terraform_io or `terraform login`.
  cloud {
    workspaces {
      name = "pgdt-healthchecks"
    }
  }
}

provider "healthchecksio" {
  api_key = var.healthchecks_api_key
}
