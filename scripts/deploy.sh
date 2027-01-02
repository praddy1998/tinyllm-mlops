#!/usr/bin/env bash
# Loads the image into kind, deploys the InferenceService and runs a smoke test.
# With GITOPS=1 the deploy goes through Argo CD (scripts/gitops-deploy.sh) instead of kubectl apply.
# With LOADTEST=1 it also runs the in-cluster load test and fails unless KEDA scaled the predictor out.
set -euo pipefail
CLUSTER="${CLUSTER:-tinyllm}"
IMAGE="${IMAGE:-tinyllm:local}"

# Tag by content: KServe reverts `rollout restart`, so only a new image reference rolls out new pods.
TAG="${IMAGE%%:*}:$(docker image inspect -f '{{.Id}}' "$IMAGE" | cut -c8-19)"
docker tag "$IMAGE" "$TAG"
kind load docker-image "$TAG" --name "$CLUSTER"
if [ "${GITOPS:-0}" = 1 ]; then
  # Argo CD applies k8s/ from git at GITOPS_REVISION; this only chooses the image.
  scripts/gitops-deploy.sh "$TAG" "${GITOPS_REVISION:-main}"
else
  sed "s|image: .*|image: $TAG|" k8s/inferenceservice.yaml | kubectl apply -f -
fi
kubectl wait isvc/tinyllm --for=condition=Ready --timeout=300s
# The InferenceService stays Ready during a rollout; wait until old pods are gone.
kubectl rollout status deploy/tinyllm-predictor --timeout=300s

kubectl port-forward svc/tinyllm-predictor 8080:80 >/dev/null &
PF=$!
trap 'kill $PF' EXIT
for i in $(seq 30); do
  if out=$(curl -fs localhost:8080/v1/models/tinyllm:predict \
      -H 'Content-Type: application/json' -d '{"prompt": "ROMEO:", "max_new_tokens": 80}'); then
    echo "$out"
    break
  fi
  [ "$i" = 30 ] && { echo "smoke test failed" >&2; exit 1; }
  sleep 1
done

if [ "${LOADTEST:-0}" = 1 ]; then
  # In-cluster load test through the Service, so KEDA scale-out actually spreads the load.
  kubectl create configmap tinyllm-loadtest --from-file=scripts/loadtest.py --dry-run=client -o yaml | kubectl apply -f -
  kubectl delete job tinyllm-loadtest --ignore-not-found --wait
  sed "s|image: .*|image: $TAG|" k8s/loadtest-job.yaml | kubectl apply -f -

  max=0
  for _ in $(seq 72); do  # up to 6 minutes
    r=$(kubectl get deploy tinyllm-predictor -o jsonpath='{.status.readyReplicas}')
    [ "${r:-0}" -gt "$max" ] && max=${r:-0}
    kubectl get job tinyllm-loadtest -o jsonpath='{.status.conditions[*].type}' | grep -qE 'Complete|Failed' && break
    sleep 5
  done
  kubectl logs job/tinyllm-loadtest
  kubectl get scaledobject,hpa 2>/dev/null || true
  echo "max ready replicas during load: $max (need ${MIN_SCALED_REPLICAS:-2})"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    { echo "### In-cluster load test"; echo; kubectl logs job/tinyllm-loadtest | grep '^|'; echo
      echo "Max ready replicas during load: $max (gate: at least ${MIN_SCALED_REPLICAS:-2})"; echo; } >> "$GITHUB_STEP_SUMMARY"
  fi

  [ "$(kubectl get job tinyllm-loadtest -o jsonpath='{.status.succeeded}')" = 1 ] || { echo "load-test gate failed" >&2; exit 1; }
  [ "$max" -ge "${MIN_SCALED_REPLICAS:-2}" ] || { echo "autoscaling gate failed: never scaled past $max replica(s)" >&2; exit 1; }
fi
