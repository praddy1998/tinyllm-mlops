#!/usr/bin/env bash
# Canary rollout with automatic rollback, on the kind cluster from `make kind-up` + `make deploy`.
#
#   scripts/canary.sh <image>
#
# 1. deploys <image> as InferenceService tinyllm-canary next to stable tinyllm
# 2. sends CANARY_WEIGHT% (default 20) of traffic through the Gateway to it, for DURATION seconds
# 3. compares canary with stable in Prometheus (tinyllm.canary, policy in k8s/canary/policy.json)
# 4. pass: stable takes the canary's image (promote). fail: traffic returns to stable (roll back).
#    Either way, all traffic ends on stable and the canary is deleted.
#
# Exits 0 on promote and 1 on rollback. With EXPECT=promote or EXPECT=rollback it exits 0 only if
# that is what happened, so CI can prove both paths. CANARY_CPU_LIMIT starves the canary of CPU,
# a realistic misconfiguration, for the rollback drill.
set -euo pipefail
IMAGE="${1:?usage: scripts/canary.sh <image>}"
CLUSTER="${CLUSTER:-tinyllm}"
CANARY_WEIGHT="${CANARY_WEIGHT:-20}"
DURATION="${DURATION:-90}"
TITLE="${TITLE:-Canary rollout of $IMAGE}"
PY="${PY:-python3}"

route() {  # route <stable weight> [canary weight]: rewrites the HTTPRoute's split
  {
    cat <<EOF
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {name: tinyllm, namespace: default}
spec:
  parentRefs: [{name: tinyllm}]
  rules:
    - backendRefs:
        - {name: tinyllm-predictor, port: 80, weight: $1}
EOF
    if [ -n "${2:-}" ]; then
      echo "        - {name: tinyllm-canary-predictor, port: 80, weight: $2}"
    fi
  } | kubectl apply -f -
  kubectl wait httproute/tinyllm --timeout=60s \
    --for=jsonpath='{.status.parents[0].conditions[?(@.type=="ResolvedRefs")].status}'=True
  sleep 5  # Envoy picks up the new weights within a second or two
}

cleanup() {
  kill "${PF:-}" 2>/dev/null || true
  kubectl delete job tinyllm-canary-traffic --ignore-not-found --wait=false >/dev/null
}
trap cleanup EXIT

# Same content-addressed tag as deploy.sh, so promotion changes the image reference and rolls out.
TAG="${IMAGE%%:*}:$(docker image inspect -f '{{.Id}}' "$IMAGE" | cut -c8-19)"
docker tag "$IMAGE" "$TAG"
kind load docker-image "$TAG" --name "$CLUSTER"

echo "== Gateway and resting route (100% stable)"
kubectl apply -f k8s/canary/gateway.yaml
kubectl wait gateway/tinyllm --for=condition=Programmed --timeout=180s || {
  kubectl get gatewayclass eg -o jsonpath='{.status.conditions}{"\n"}'
  kubectl get gateway tinyllm -o jsonpath='{.status}{"\n"}'
  kubectl -n envoy-gateway-system get deploy,svc,pods
  exit 1
}
kubectl -n envoy-gateway-system wait deploy --for=condition=Available --timeout=180s \
  -l gateway.envoyproxy.io/owning-gateway-name=tinyllm,gateway.envoyproxy.io/owning-gateway-namespace=default

echo "== Deploy canary $TAG"
manifest=$(sed "s|image: .*|image: $TAG|" k8s/canary/inferenceservice.yaml)
if [ -n "${CANARY_CPU_LIMIT:-}" ]; then manifest=$(sed "s|limits: {cpu: \"1\"|limits: {cpu: $CANARY_CPU_LIMIT|; s|requests: {cpu: 500m|requests: {cpu: $CANARY_CPU_LIMIT|" <<<"$manifest"); fi
kubectl apply -f - <<<"$manifest"
kubectl wait isvc/tinyllm-canary --for=condition=Ready --timeout=300s
kubectl rollout status deploy/tinyllm-canary-predictor --timeout=300s
kubectl get deploy tinyllm-canary-predictor -o jsonpath='canary resources: {.spec.template.spec.containers[0].resources}{"\n"}'
sleep 20  # one Prometheus scrape of the fresh pod at zero, so increase() counts its first requests

echo "== Split traffic: stable $((100 - CANARY_WEIGHT))%, canary $CANARY_WEIGHT% for ${DURATION}s"
route $((100 - CANARY_WEIGHT)) "$CANARY_WEIGHT"
svc=$(kubectl -n envoy-gateway-system get svc -o name \
  -l gateway.envoyproxy.io/owning-gateway-name=tinyllm,gateway.envoyproxy.io/owning-gateway-namespace=default)
url="http://${svc#service/}.envoy-gateway-system.svc/v1/models/tinyllm:predict"
kubectl create configmap tinyllm-loadtest --from-file=scripts/loadtest.py --dry-run=client -o yaml | kubectl apply -f -
kubectl delete job tinyllm-canary-traffic --ignore-not-found --wait
since=$(date +%s)
sed "s|image: .*|image: $TAG|; s|GATEWAY_URL|$url|; s|\"DURATION\"|\"$DURATION\"|" k8s/canary/traffic-job.yaml | kubectl apply -f -
for _ in $(seq $((DURATION / 5 + 24))); do  # until the Job ends; failed requests do not decide anything
  kubectl get job tinyllm-canary-traffic -o jsonpath='{.status.conditions[*].type}' | grep -qE 'Complete|Failed' && break
  sleep 5
done
kubectl logs job/tinyllm-canary-traffic | grep '^|' || true
sleep 35  # two scrape intervals, so the window includes the last requests

echo "== Analyse"
kubectl -n monitoring port-forward svc/prometheus-operated 9090:9090 >/dev/null &
PF=$!
for _ in $(seq 20); do curl -fs localhost:9090/-/ready >/dev/null && break; sleep 1; done
if "$PY" -m tinyllm.canary --prometheus http://localhost:9090 --since "$since" --title "$TITLE"; then
  decision=promote
  echo "== Promote: stable takes $TAG"
  if kubectl -n argocd get application tinyllm >/dev/null 2>&1; then
    # Under Argo CD the desired state changes, not the live object, or self-heal would undo it.
    # In production this is a commit to the image tag in git (Argo CD Image Updater can write it).
    kubectl -n argocd patch application tinyllm --type merge \
      -p "{\"spec\": {\"source\": {\"kustomize\": {\"images\": [\"tinyllm=$TAG\"]}}}}"
    for _ in $(seq 60); do
      [ "$(kubectl get isvc tinyllm -o jsonpath='{.spec.predictor.containers[0].image}')" = "$TAG" ] && break
      sleep 5
    done
  else
    kubectl patch isvc tinyllm --type=json \
      -p "[{\"op\": \"replace\", \"path\": \"/spec/predictor/containers/0/image\", \"value\": \"$TAG\"}]"
  fi
  kubectl rollout status deploy/tinyllm-predictor --timeout=300s
else
  decision=rollback
  echo "== Roll back: all traffic to stable"
fi
route 100
kubectl delete isvc tinyllm-canary --wait=true
echo "Decision: $decision. Stable runs $(kubectl get isvc tinyllm -o jsonpath='{.spec.predictor.containers[0].image}')"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  echo "Decision: **$decision**${EXPECT:+ (expected: $EXPECT)}" >> "$GITHUB_STEP_SUMMARY"
fi

if [ -n "${EXPECT:-}" ]; then
  [ "$decision" = "$EXPECT" ] || { echo "expected $EXPECT, got $decision" >&2; exit 1; }
  exit 0
fi
[ "$decision" = promote ]
