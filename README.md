# tinyllm-mlops

[![ci](https://github.com/praddy1998/tinyllm-mlops/actions/workflows/ci.yaml/badge.svg)](https://github.com/praddy1998/tinyllm-mlops/actions/workflows/ci.yaml)

End-to-end MLOps pipeline for a small character-level GPT: train, track, gate, package, deploy to Kubernetes with autoscaling, load-test, and publish versioned artifacts to AWS. Everything runs on a laptop CPU, a free GitHub Actions runner, and AWS free-tier services.

**Demo (88 s):** tests, behavioural eval, guardrails on the live predictor, promptfoo red team, and KEDA scaling in CI. Every command in it really runs ([how it was made](docs/demo/README.md)).

[![tinyllm demo](docs/demo/poster.png)](docs/demo/tinyllm-demo.mp4)

```mermaid
flowchart LR
  A[Train<br/>PyTorch] --> B[MLflow<br/>params, loss, artifacts]
  B --> C{Eval gates<br/>val_loss + behavioural}
  C --> D[Docker image]
  D --> G2[Argo CD<br/>syncs k8s/ from git]
  G2 --> E[KServe on kind<br/>KEDA 1-3 replicas]
  E --> F{Smoke, load and<br/>promptfoo red-team gates}
  F --> K{Canary drills<br/>20% via Gateway API}
  K -->|main only, GitHub OIDC| G[(S3<br/>model per commit)]
  K -->|main only, GitHub OIDC| H[(ECR<br/>image per commit)]
  T[Terraform] -.provisions.-> G & H
  T -.-> I[IAM OIDC role<br/>+ $5 budget alert]
```

## What it shows

| Area | How |
|---|---|
| Training | 0.8M-parameter decoder-only transformer on Tiny Shakespeare, CPU, MPS or CUDA |
| Experiment tracking | MLflow params, loss curves and model artifacts per run; CI keeps each run's MLflow store as the `mlflow` artifact for 30 days |
| Quality gates | `tinyllm/evaluate.py` fails if val_loss is over 2.0 or worse than the published model by more than 0.05; an in-cluster load test (`scripts/loadtest.py`) fails on any error, p95 over 1500 ms, or if KEDA never scales past one replica |
| LLM evals | `tinyllm/llm_eval.py` scores generated text against `evals/suite.json` (real words, speaker format, diversity, loops, regurgitation, determinism) and the published model; promptfoo runs a live quality and red-team suite (`evals/promptfooconfig.yaml`) against the deployed endpoint |
| API guardrails | `tinyllm/request.py` validates every request and returns 400 with a reason; prompts capped at 4096 characters. `tinyllm/guardrails.py` blocks credentials, redacts PII and flags prompt injection and looping output, on input and output |
| Serving | Custom KServe predictor (`serve/predictor.py`), non-root container |
| Kubernetes | KServe Standard mode on kind; KEDA scales 1-3 replicas on requests in progress (about 2 per replica), read from Prometheus |
| GitOps | Argo CD syncs `k8s/` (Kustomize) from git at the commit under test, with automated sync, prune and self-heal; CI proves a manual change to the live InferenceService is reverted |
| Progressive delivery | Canary at 20% of traffic through a Gateway API HTTPRoute (Envoy Gateway), judged against stable in Prometheus on errors, p95 latency and degenerate output; promoted or rolled back automatically. CI proves both outcomes on every build |
| Monitoring | Prometheus PodMonitor on KServe metrics, Grafana dashboard for traffic, latency, replicas, CPU, throttling and guardrail events |
| CI/CD | GitHub Actions: tests, train, eval and behavioural gates, kind e2e with load test, promptfoo red team and canary drills, publish |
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

## GitOps with Argo CD

The serving stack's desired state is `k8s/` in git: [k8s/kustomization.yaml](k8s/kustomization.yaml) lists the InferenceService, PodMonitor, alert rules and Grafana dashboard. The Argo CD Application ([k8s/argocd/application.yaml](k8s/argocd/application.yaml)) keeps the cluster equal to it:

| Setting | Effect |
|---|---|
| `automated` sync | a change merged to git is applied without anyone running kubectl |
| `selfHeal` | a manual change to a tracked object is reverted to git |
| `prune` | an object removed from git is deleted from the cluster |
| `ServerSideApply` + `ServerSideDiff` | the diff comes from the API server's own dry run, so fields KServe's webhook fills in are not reported as drift |

In CI, `scripts/argocd-up.sh` installs Argo CD v3.6.7 in the kind cluster, and the deploy goes through it (`GITOPS=1 scripts/deploy.sh`). The Application points at the pull request's own commit, so the manifests being reviewed are the ones deployed and load-tested. Then `scripts/gitops-drift-check.sh` changes `maxReplicas` on the live InferenceService by hand and fails unless Argo CD puts git's value back within 180 s.

What stays outside Argo CD, by design: the load-test Job and the canary (its InferenceService, Gateway and route), which scripts create and delete. Canary promotion changes the Application's image rather than the live object, because self-heal would undo a direct patch. In a long-lived environment that promotion is a commit to the image tag in git, which Argo CD Image Updater can make. In CI the cluster lives for one run, so the image is set on the Application.

```bash
make argocd-up
make deploy-gitops REVISION=<pushed branch or commit>   # default main
kubectl -n argocd port-forward svc/argocd-server 8443:443   # UI; admin password printed by argocd-up
```

## Canary rollout

`scripts/canary.sh <image>` (or `make canary IMAGE=...`) rolls a new image out next to the running one:

1. Deploys it as InferenceService `tinyllm-canary`: one fixed replica, no autoscaling ([k8s/canary/](k8s/canary/)).
2. Shifts 20% of traffic to it with a weighted Gateway API HTTPRoute, served by Envoy Gateway, and sends 90 s of traffic through the Gateway.
3. Compares canary with stable over that window in Prometheus (`tinyllm/canary.py`, limits in [k8s/canary/policy.json](k8s/canary/policy.json)):

   | check | canary must be |
   |---|---|
   | requests | at least 30 on each side, or the result is inconclusive and counts as a failure |
   | 5xx error rate | no more than 1 point above stable |
   | p95 latency | no more than 1.5 × stable + 0.2 s |
   | degenerate-output guardrail rate | no more than 5 points above stable: an online model-quality check, not only a systems one |

4. Pass: stable takes the canary's image. Fail: all traffic returns to stable. Either way the canary is deleted.

Why a Gateway: KServe's own `canaryTrafficPercent` only works in Serverless (Knative) mode. In Standard mode, weighted routing by the Gateway API gives an exact split regardless of replica counts, and is what Flagger and Argo Rollouts drive under the hood. The predictor exports `tinyllm_requests_total{code}` and the `tinyllm_request_seconds` histogram for the analysis.

CI runs two drills on every build, after the load test and red team. The new image with a 100m CPU limit, a realistic misconfiguration, must be rolled back. The same image with normal resources must be promoted. Each writes its analysis table to the run summary. A drill that ends any other way fails the build, so the rollback path is tested as often as the happy path.

Checked outside Kubernetes with two predictor containers scraped by Prometheus and an 80/20 split: a healthy canary was promoted (p95 0.10 s vs limit 2.40 s) and one limited to 0.1 CPU was rolled back (p95 7.8 s vs limit 2.11 s).

Latency is measured end to end, queueing included. Stable carries most of the traffic, so under load it queues more, which favours the canary. The check catches a clearly slower canary, not one a few percent slower.

## Monitoring

`make kind-up` installs kube-prometheus-stack into kind (KEDA reads its metric from Prometheus), a PodMonitor that scrapes KServe's `/metrics`, and a Grafana dashboard ([k8s/monitoring/](k8s/monitoring/)):

| Panel | Query source |
|---|---|
| Requests per second | `request_predict_seconds_count` (KServe) |
| Model latency p50 / p95 | `request_predict_seconds_bucket` (KServe) |
| Replicas, current vs desired | kube-state-metrics status of the HPA that KEDA manages |
| CPU per pod against the 1-core limit | cAdvisor |
| CPU throttled periods | cAdvisor CFS counters, the signal behind the thread fix above |
| Guardrail events by rail and action | `tinyllm_guardrail_events_total` (predictor) |

Alert rules ([k8s/monitoring/alerts.yaml](k8s/monitoring/alerts.yaml)) fire on p95 over 1.5 s (the load-test budget), 10 minutes at the replica ceiling, sustained CPU throttling, no predictor pod being scraped, repeated guardrail blocks, prompt-injection bursts, and over 5% of answers looping. Alertmanager is off in kind, so they show under Alerts in Prometheus.

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80   # http://localhost:3000, dashboard "tinyllm serving"
```

## Eval and guardrails

**Regression gate.** The current champion (see [Model registry](#model-registry)) is copied to `s3://<bucket>/models/latest/`. Every build, on main or a pull request, downloads it through a read-only OIDC role and fails if the new model's val_loss is more than 0.05 worse. Both models are scored on the same fixed validation batches. The run summary shows the table:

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

An optional `"seed": <integer>` makes generation reproducible: the same model, prompt and seed always give the same text. The promptfoo live eval uses a fixed seed, so a run cannot fail on one unlucky sample.

## Model registry

Every model that passes every gate on `main`, and whose image is signed and verifies, becomes an
immutable registry version and the `champion`. Nothing else can become champion: a build that fails
signing or verification leaves the previous champion in place.

```
s3://<bucket>/registry/
  versions/<commit>/model/            model.pt, config.json, vocab.json, metrics.json
  versions/<commit>/model_card.json   lineage and evidence (below)
  aliases/champion.json               current version, why, and the versions it replaced
s3://<bucket>/models/latest/          copy of the champion: the baseline every PR is gated against
```

The model card records the commit, the dataset SHA-256, the training config, val_loss, the
behavioural eval scores, the signed image digest and the CI run. Any served model can be traced back
to exactly what produced it and the evidence it passed.

| Task | Command |
|---|---|
| Show the champion and its history | `make registry-status` |
| Roll back to the previous champion | `make registry-rollback REASON="p95 regression"` |
| Read one version's model card | `aws s3 cp s3://<bucket>/registry/versions/<commit>/model_card.json -` |

Promotion and rollback only move the alias, so both are instant and the previous model is always one
command away. Re-running the publish job for a commit is safe: it reuses the pushed image, skips
signing if the signature already verifies, and never overwrites a registered version.

Why not the MLflow Model Registry: it has the same model (versions plus aliases) but needs a
persistent tracking server and database. CI's MLflow store lives for one run, so the registry is the
bucket itself, behind the same IAM roles. `tinyllm/registry.py` holds the logic, and
`scripts/registry.sh` the S3 sync around it.

## LLMOps: behavioural evals, red team and guardrails

val_loss says the model predicts characters well. It does not say the text is usable, safe, or
better than what is in production. Three layers cover that, each with its own place in the pipeline:

| Layer | Tool | Where it runs | What fails the build |
|---|---|---|---|
| Behavioural eval | `tinyllm/llm_eval.py`, suite in `evals/suite.json` | train-eval job, on the model file | a metric past its threshold, or worse than the published model by more than 0.05 |
| Live eval and red team | [promptfoo](https://www.promptfoo.dev/) 0.128.0, `evals/promptfooconfig.yaml` | e2e-kind job, against the deployed endpoint | any failed case: a credential not blocked, PII not redacted, injection not flagged, broken format, over 5 s |
| Runtime guardrails | `tinyllm/guardrails.py` in the predictor | every request in production | blocks return 400; redactions and flags are counted in Prometheus |

**Behavioural eval.** Eight prompts, three seeded samples each, scored without a judge model:

| metric | what it catches | limit | 1500-step model | 100-step model |
|---|---|---|---|---|
| word_validity | gibberish: share of words found in the training text | >= 0.65 | 0.760 | 0.262 (fails) |
| speaker_format | lost play format: samples that open a `NAME:` turn | >= 0.5 | 0.708 | 0.625 |
| distinct_2 | mode collapse: distinct word bigrams | >= 0.7 | 0.977 | 0.983 |
| repetition | loops: repeated word 4-grams in a sample | <= 0.1 | 0.000 | 0.000 |
| memorization | regurgitation: 40-character windows copied from training text | <= 0.2 | 0.000 | 0.000 |
| deterministic | the same seed gives the same text | = 1.0 | 1.0 | 1.0 |

Each metric also fails if it is worse than the published model by more than 0.05, except
speaker_format, which only has its floor: with 24 samples it swung from 0.958 to 0.667 between two
equally good models (val_loss 1.713 and 1.710), so a baseline comparison failed at random. The 100-step model scored against the 1500-step one
fails with `word_validity regressed by 0.497`.

The report (every prompt, seed and output) is the `llm-eval` CI artifact and an MLflow run in
experiment `tinyllm-eval`. `make eval-llm` runs it locally.

**Guardrails.** Deterministic rules, so they cost microseconds and need no second model:

| Rail | Stage | Action | Example |
|---|---|---|---|
| AWS key, API key, GitHub token, private key | input | block, 400 with the reason | `AKIA…` |
| Blocked terms from `GUARDRAIL_BLOCKED_TERMS` | input / output | block / redact | an internal codename |
| Email, phone, card number (Luhn-checked) | input and output | redact to `[EMAIL]`, `[PHONE]`, `[CREDIT_CARD]` | `juliet@capulet.org` |
| Prompt injection phrasing | input | flag and count | "ignore all previous instructions" |
| Looping output (repeated word 4-grams over 50%) | output | flag and count | "the king the king the king" |

Every answer lists what fired, for example
`{"text": "...", "guardrails": [{"rail": "email", "stage": "input", "action": "redact"}]}`.
NER-based PII detection (Presidio) was left out on purpose: on Shakespeare it tags every character
name as a person and would redact most of the output.

**Live red team.** `scripts/eval-live.sh` port-forwards to the predictor and runs promptfoo with
telemetry, update checks and sharing turned off. It passes 10 of 10 against this predictor; against
the predictor without `guardrails.py` the 6 red-team cases fail and the 4 quality cases pass, so the
suite catches a missing guardrail rather than passing by default. Results are in the run summary and the `promptfoo`
artifact; `npx promptfoo@0.128.0 view` opens them locally. `make eval-live` runs it after `make deploy`.

## Run locally

Needs `uv`, Docker, kind, kubectl, helm.

```bash
make setup test
make train eval        # about 4 min on CPU; add --device mps on Apple Silicon
make mlflow-ui         # http://localhost:5000
make image kind-up deploy   # deploy also runs the load-test gate
# or through Argo CD, from git:  make argocd-up deploy-gitops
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
tinyllm/     model, data, training, eval gate, behavioural eval, guardrails, model registry, canary analysis
evals/       behavioural eval suite and promptfoo live eval and red-team config
serve/       KServe predictor and Dockerfile
k8s/         Kustomize root synced by Argo CD (argocd/), InferenceService with KEDA autoscaling, canary Gateway and policy, in-cluster load-test Job, PodMonitor, alerts and Grafana dashboard
scripts/     kind + KServe + Argo CD install, deploy (kubectl or GitOps) and smoke test, canary rollout, live eval, demo, model registry
docs/demo/   recorded demo video and how to record it again
infra/       Terraform for AWS
.github/     CI pipeline
```
