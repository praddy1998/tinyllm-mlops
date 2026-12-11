variable "region" {
  type    = string
  default = "us-east-1"
}

variable "github_repo" {
  description = "owner/name of the GitHub repository allowed to publish"
  type        = string
  default     = "praddy1998/tinyllm-mlops"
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
