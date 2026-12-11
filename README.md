# tinyllm-mlops

End-to-end MLOps pipeline for a small character-level GPT: train, track, gate, package, deploy to Kubernetes with autoscaling, and publish versioned artifacts to AWS. Everything runs on a laptop CPU, a free GitHub Actions runner, and AWS free-tier services.

```
 train (PyTorch) ──► MLflow run ──► eval gate ──► Docker image ──► KServe on kind ──► smoke test
   tinyllm/train.py   mlruns/      val_loss<2.0    serve/         HPA on CPU           scripts/deploy.sh
                                                     │
                                  main branch only   ▼
                              GitHub OIDC ──► S3 (model per commit) + ECR (image per commit)
                                               provisioned by Terraform, with a budget alarm
```

## What it shows

| Area | How |
|---|---|
| Training | 0.8M-parameter decoder-only transformer on Tiny Shakespeare, CPU, MPS or CUDA |
| Experiment tracking | MLflow params, loss curves and model artifacts per run |
| Quality gate | `tinyllm/evaluate.py` fails the pipeline if validation loss regresses |
| Serving | Custom KServe predictor (`serve/predictor.py`), non-root container |
| Kubernetes | KServe Standard mode on kind, HPA scaling 1-3 replicas at 60% CPU |
| CI/CD | GitHub Actions: tests → train → eval gate → kind e2e → publish |
| Cloud | Terraform: S3 (versioned, private), ECR (immutable tags, scan on push), IAM role for GitHub OIDC, AWS Budget alert |
| Security | No long-lived AWS keys; the publish role can only be assumed from `main` of this repo |

## Run locally

Needs `uv`, Docker, kind, kubectl, helm.

```bash
make setup test
make train eval        # about 4 min on CPU; add --device mps on Apple Silicon
make mlflow-ui         # http://localhost:5000
make image kind-up deploy
```

`make deploy` prints a generated sample:

```bash
curl localhost:8080/v1/models/tinyllm:predict \
  -d '{"prompt": "ROMEO:", "max_new_tokens": 200, "temperature": 0.8}'
```

## AWS

```bash
aws login                      # or aws configure sso; never commit access keys
echo 'budget_email = "you@example.com"' > infra/terraform.tfvars
make infra-apply               # S3, ECR, IAM OIDC role, $5 budget alert
make gh-vars                   # writes the outputs into GitHub repository variables
```

The publish job runs only on `main` and only after `AWS_ROLE_ARN` is set. Tear down with `make infra-destroy`.

Terraform state is local (`infra/terraform.tfstate`, gitignored). Set `create_github_oidc_provider = false` if the account already has the GitHub OIDC provider.

## Layout

```
tinyllm/     model, data, training, eval gate
serve/       KServe predictor and Dockerfile
k8s/         InferenceService with HPA
scripts/     kind + KServe install, deploy and smoke test
infra/       Terraform for AWS
.github/     CI pipeline
```
