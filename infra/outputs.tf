output "region" {
  value = var.region
}

output "bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "ecr_repository_url" {
  value = aws_ecr_repository.serve.repository_url
}

output "github_role_arn" {
  value = aws_iam_role.github_publish.arn
}

output "github_read_role_arn" {
  value = aws_iam_role.github_read.arn
}
