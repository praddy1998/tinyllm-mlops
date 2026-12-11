variable "region" {
  type    = string
  default = "us-east-1"
}

variable "github_sub_prefix" {
  description = "OIDC sub prefix of the repo allowed to publish: gh api repos/OWNER/REPO/actions/oidc/customization/sub"
  type        = string
  default     = "repo:praddy1998@47966159/tinyllm-mlops@1492446910"
}

variable "budget_email" {
  description = "Email that receives budget alerts"
  type        = string
}

variable "budget_limit_usd" {
  type    = number
  default = 5
}

variable "create_github_oidc_provider" {
  description = "Set false if the account already has the GitHub OIDC provider"
  type        = bool
  default     = true
}
