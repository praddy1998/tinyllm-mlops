#!/usr/bin/env bash
# Loads the image into kind, deploys the InferenceService and runs a smoke test (and the load-test gate with LOADTEST=1).
set -euo pipefail
CLUSTER="${CLUSTER:-tinyllm}"
IMAGE="${IMAGE:-tinyllm:local}"

kind load docker-image "$IMAGE" --name "$CLUSTER"
sed "s|image: .*|image: $IMAGE|" k8s/inferenceservice.yaml | kubectl apply -f -
kubectl rollout restart deploy/tinyllm-predictor 2>/dev/null || true
kubectl wait isvc/tinyllm --for=condition=Ready --timeout=300s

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
  python3 scripts/loadtest.py
fi
