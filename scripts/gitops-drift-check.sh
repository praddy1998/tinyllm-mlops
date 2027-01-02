#!/usr/bin/env bash
# Proves Argo CD self-heal: changes the live InferenceService by hand, as an operator might during
# an incident, and fails unless Argo CD puts git's value back within the time limit.
set -euo pipefail
LIMIT="${LIMIT:-180}"
want=$(kubectl get isvc tinyllm -o jsonpath='{.spec.predictor.maxReplicas}')
kubectl patch isvc tinyllm --type merge -p '{"spec":{"predictor":{"maxReplicas":7}}}'
echo "drifted: maxReplicas 7 (git says $want)"
start=$(date +%s)
while [ "$(kubectl get isvc tinyllm -o jsonpath='{.spec.predictor.maxReplicas}')" != "$want" ]; do
  [ $(( $(date +%s) - start )) -ge "$LIMIT" ] && { echo "Argo CD did not revert the drift within ${LIMIT}s" >&2; exit 1; }
  sleep 2
done
msg="Argo CD reverted manual drift (maxReplicas 7 -> $want) in $(( $(date +%s) - start ))s"
echo "$msg"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "### GitOps self-heal"$'\n\n'"$msg" >> "$GITHUB_STEP_SUMMARY"; fi
