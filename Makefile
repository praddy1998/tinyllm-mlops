IMAGE ?= tinyllm:local
REPO ?= praddy1998/tinyllm-mlops

.PHONY: setup test train eval eval-llm eval-live registry-status registry-rollback canary image kind-up argocd-up deploy deploy-gitops monitoring-up mlflow-ui infra-apply infra-destroy gh-vars kind-down

setup:
	uv sync --extra train

test:
	uv run pytest -q

train:
	uv run python -m tinyllm.train

eval:
	uv run python -m tinyllm.evaluate

eval-llm:
	uv run python -m tinyllm.llm_eval

# Needs `make deploy` first and Node 22+.
eval-live:
	scripts/eval-live.sh

# Model registry in s3://<bucket>/registry/; needs AWS credentials with write access to the bucket.
registry-status:
	MODEL_BUCKET="$$(terraform -chdir=infra output -raw bucket)" scripts/registry.sh status

# Points champion back at the version it replaced and copies it to models/latest/.
registry-rollback:
	MODEL_BUCKET="$$(terraform -chdir=infra output -raw bucket)" scripts/registry.sh rollback "$(REASON)"

image:
	docker build -t $(IMAGE) -f serve/Dockerfile .

kind-up:
	scripts/kind-up.sh

deploy:
	IMAGE=$(IMAGE) LOADTEST=1 scripts/deploy.sh

argocd-up:
	scripts/argocd-up.sh

# Deploys through Argo CD from git (REVISION: a branch or commit that is pushed; default main).
deploy-gitops:
	IMAGE=$(IMAGE) GITOPS=1 GITOPS_REVISION=$(or $(REVISION),main) LOADTEST=1 scripts/deploy.sh

# Canary rollout of $(IMAGE) against the deployed stable model; promotes or rolls back on its own.
canary:
	scripts/canary.sh $(IMAGE)

monitoring-up:
	scripts/monitoring-up.sh

kind-down:
	kind delete cluster --name tinyllm

mlflow-ui:
	uv run mlflow ui --port 5000

infra-apply:
	terraform -chdir=infra init -input=false
	terraform -chdir=infra apply

infra-destroy:
	terraform -chdir=infra destroy

# Copies Terraform outputs into GitHub repository variables used by the publish job.
gh-vars:
	gh variable set AWS_REGION -R $(REPO) -b "$$(terraform -chdir=infra output -raw region)"
	gh variable set AWS_ROLE_ARN -R $(REPO) -b "$$(terraform -chdir=infra output -raw github_role_arn)"
	gh variable set AWS_READ_ROLE_ARN -R $(REPO) -b "$$(terraform -chdir=infra output -raw github_read_role_arn)"
	gh variable set MODEL_BUCKET -R $(REPO) -b "$$(terraform -chdir=infra output -raw bucket)"
	gh variable set ECR_REPOSITORY_URL -R $(REPO) -b "$$(terraform -chdir=infra output -raw ecr_repository_url)"
