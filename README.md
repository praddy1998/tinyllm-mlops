# tinyllm-mlops

[![ci](https://github.com/praddy1998/tinyllm-mlops/actions/workflows/ci.yaml/badge.svg)](https://github.com/praddy1998/tinyllm-mlops/actions/workflows/ci.yaml)

End-to-end MLOps pipeline for a small character-level GPT: train, track, gate, package, deploy to Kubernetes with autoscaling, load-test, and publish versioned artifacts to AWS. Everything runs on a laptop CPU, a free GitHub Actions runner, and AWS free-tier services.

```mermaid
flowchart LR
  A[Train<br/>PyTorch] --> B[MLflow<br/>params, loss, artifacts]
  B --> C{Eval gate<br/>val_loss < 2.0}
  C --> D[Docker image]
  D --> E[KServe on kind<br/>KEDA 1-3 replicas]
  E --> F{Smoke + load gate<br/>p95 < 1500 ms}
  F -->|main only, GitHub OIDC| G[(S3<br/>model per commit)]
  F -->|main only, GitHub OIDC| H[(ECR<br/>image per commit)]
  T[Terraform] -.provisions.-> G & H
  T -.-> I[IAM OIDC role<br/>+ $5 budget alert]
```

## What it shows

| Area | How |
|---|---|
| Training | 0.8M-parameter decoder-only transformer on Tiny Shakespeare, CPU, MPS or CUDA |
| Experiment tracking | MLflow params, loss curves and model artifacts per run; CI keeps each run's MLflow store as the `mlflow` artifact for 30 days |
| Quality gates | `tinyllm/evaluate.py` fails if val_loss is over 2.0 or worse than the published model by more than 0.05; an in-cluster load test (`scripts/loadtest.py`) fails on any error, p95 over 1500 ms, or if KEDA never scales past one replica |
| API guardrails | `tinyllm/request.py` validates every request and returns 400 with a reason; prompts capped at 4096 characters |
| Serving | Custom KServe predictor (`serve/predictor.py`), non-root container |
| Kubernetes | KServe Standard mode on kind; KEDA scales 1-3 replicas on requests in progress (about 2 per replica), read from Prometheus |
| Monitoring | Prometheus PodMonitor on KServe metrics, Grafana dashboard for traffic, latency, replicas, CPU and throttling |
| CI/CD | GitHub Actions: tests, train, eval gate, kind e2e with load test, publish |
| Cloud | Terraform: S3 (versioned, private), ECR (immutable tags, scan on push), IAM role for GitHub OIDC, AWS Budget alert |
| Security | No long-lived AWS keys; the publish role can only be assumed from `main` of this repo |
| Supply chain | The image that passed the kind load test is the one pushed to ECR (never rebuilt), after a Trivy gate on fixable CRITICAL vulnerabilities; it is signed keylessly with cosign and carries a signed CycloneDX SBOM; dataset pinned by SHA-256; Dependabot for actions, uv, Docker and Terraform |

## Results

Validation loss of the 1500-step CPU run (4 min on an M3 Pro), logged to MLflow:

```mermaid
xychart-beta
  title "Validation loss"
  x-axis "step" [250, 500, 750, 1000, 1250, 1500]
  y-axis "loss" 1.6 --> 2.2
  line [2.131, 1.913, 1.824, 1.755, 1.719, 1.713]
```

Sample from `POST /v1/models/tinyllm:predict` with `{"prompt": "ROMEO:"}`:

```
So thou dence heast with the return.

BRUTUS:
Gentlementle me do drumbler's for
```

Load test, 1 replica with a 1-CPU limit, 4 concurrent clients, 50 new tokens per request:

| | model time per request (server `predict_ms`) | p95 end to end | throughput |
|---|---|---|---|
| Default PyTorch threads | ~7,500 ms | requests time out | under 0.2 req/s |
| `OMP_NUM_THREADS=1` | 112 ms (p95 138 ms) | 520 ms | 8.6 req/s |

Generation now uses a key/value cache (`TinyGPT.generate`), so each new token runs one position through the model instead of the whole context. On one CPU thread, at the production model size, 50 tokens dropped from 92 ms to 36 ms and 200 tokens from 604 ms to 135 ms. The table above predates the cache and has not been re-measured in kind yet.

PyTorch starts one thread per node core, and the kernel throttles them all to the pod's 1-CPU limit. Matching the thread count to the limit made each request about 65x faster ([k8s/inferenceservice.yaml](k8s/inferenceservice.yaml)). End-to-end p95 is higher than model time because the single replica handles requests one at a time.

## Autoscaling

KEDA scales the predictor on `tinyllm_inflight_requests`, a gauge the predictor exports at `/metrics`: requests inside predict, waiting or generating. KServe turns `spec.predictor.autoScaling` in [k8s/inferenceservice.yaml](k8s/inferenceservice.yaml) into a KEDA ScaledObject, which targets about 2 in progress per replica. CPU was the earlier signal, but with one thread per pod it sits near 100% under any load, so it cannot tell 1 waiting request from 20.

The load-test gate runs inside the cluster as a Job ([k8s/loadtest-job.yaml](k8s/loadtest-job.yaml)): 4 clients for 150 s against the predictor Service, the same load as the earlier gate. At about 2 requests per replica, that holds 2 replicas, and the gate fails unless the predictor reached at least 2 ready replicas during the run.

With 8 clients, KEDA scaled to all 3 replicas and throughput rose from 8.6 to 12.2 req/s with no errors, but p95 was 2,011 ms. One pod carried all 8 clients for the first minute or so, while Prometheus scraped the gauge and KEDA polled it. Bursts larger than one pod can absorb need a higher `minReplicas`, or a faster KEDA polling interval. An earlier gate went through `kubectl port-forward`, which connects to one pod, so it kept hitting the same replica after a scale-out.

## Monitoring

`make kind-up` installs kube-prometheus-stack into kind (KEDA reads its metric from Prometheus), a PodMonitor that scrapes KServe's `/metrics`, and a Grafana dashboard ([k8s/monitoring/](k8s/monitoring/)):

| Panel | Query source |
|---|---|
| Requests per second | `request_predict_seconds_count` (KServe) |
| Model latency p50 / p95 | `request_predict_seconds_bucket` (KServe) |
| Replicas, current vs desired | kube-state-metrics status of the HPA that KEDA manages |
| CPU per pod against the 1-core limit | cAdvisor |
| CPU throttled periods | cAdvisor CFS counters, the signal behind the thread fix above |

Alert rules ([k8s/monitoring/alerts.yaml](k8s/monitoring/alerts.yaml)) fire on p95 over 1.5 s (the load-test budget), 10 minutes at the replica ceiling, sustained CPU throttling, and no predictor pod being scraped. Alertmanager is off in kind, so they show under Alerts in Prometheus.

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80   # http://localhost:3000, dashboard "tinyllm serving"
```

## Eval and guardrails

**Regression gate.** Every main build publishes its model to `s3://<bucket>/models/latest/`. The next build, on main or a pull request, downloads it through a read-only OIDC role and fails if the new model's val_loss is more than 0.05 worse. Both models are scored on the same fixed validation batches. The run summary shows the table:

| check | value | limit | result |
|---|---|---|---|
| val_loss | 1.713 | 2.0 | pass |
| vs baseline (1.713) | +0.000 | +0.05 | pass |

A deliberately undertrained model (100 steps) fails it with +0.785.

**Request validation.** Bad input gets a 400 with the reason instead of a 500 stack trace:

| Request body | Response |
|---|---|
| `{"max_new_tokens": "abc"}` | 400 `max_new_tokens must be an integer from 1 to 1000` |
| `{"temperature": 0}` | 400 `temperature must be a number from 0.05 to 5` |
| `[1]` | 400 `body must be a JSON object` |
| 5000-character prompt | 400 `prompt is longer than 4096 characters` |

Only the last 128 characters of a prompt reach the model, its context size.

## Run locally

Needs `uv`, Docker, kind, kubectl, helm.

```bash
make setup test
make train eval        # about 4 min on CPU; add --device mps on Apple Silicon
make mlflow-ui         # http://localhost:5000
make image kind-up deploy   # deploy also runs the load-test gate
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

The publish job runs only on `main` and only after `AWS_ROLE_ARN` is set. To check a published image:

```bash
cosign verify <ecr-repo>@sha256:<digest> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/praddy1998/tinyllm-mlops/.github/workflows/ci.yaml@refs/heads/main
``` Tear down with `make infra-destroy`.

Terraform state is local (`infra/terraform.tfstate`, gitignored). Set `create_github_oidc_provider = false` if the account already has the GitHub OIDC provider.

## Layout

```
tinyllm/     model, data, training, eval gate
serve/       KServe predictor and Dockerfile
k8s/         InferenceService with KEDA autoscaling, in-cluster load-test Job, PodMonitor, alerts and Grafana dashboard
scripts/     kind + KServe install, deploy and smoke test
infra/       Terraform for AWS
.github/     CI pipeline
```
