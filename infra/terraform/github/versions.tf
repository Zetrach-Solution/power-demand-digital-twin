terraform {
  required_version = ">= 1.7.0, < 2.0.0" # Terraform 1.7: import blocks with for_each (imports.tf); 2.0 may break the HCL

  required_providers {
    github = {
      source  = "integrations/github"
      version = "= 6.6.0"
    }
  }

  # The state lives in the HCP Terraform workspace pgdt-github-settings, execution mode Local: plans and applies run where the
  # credentials are, and HCP Terraform keeps the state, its versions and its lock (decision 0088). The organization is not in the
  # repository: Terraform reads TF_CLOUD_ORGANIZATION, and the token TF_TOKEN_app_terraform_io (RUNBOOK.md, "GitHub settings as code
  # (Terraform)").
  cloud {
    workspaces {
      name = "pgdt-github-settings"
    }
  }
}

provider "github" {
  owner = var.owner
  # The token comes from GITHUB_TOKEN in the environment.
}
