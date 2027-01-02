#!/usr/bin/env bash
# Deploys the serving stack through Argo CD instead of kubectl apply.
#
#   scripts/gitops-deploy.sh <image> [git revision]
#
# Points the Application at k8s/ in git at <revision> (default main) with <image>, then waits until
# Argo CD reports that revision Synced and the app Healthy. CI passes the commit under test, so the
# manifests deployed are exactly the ones in the pull request.
set -euo pipefail
IMAGE="${1:?usage: scripts/gitops-deploy.sh <image> [revision]}"
REVISION="${2:-main}"

sed "s|targetRevision: .*|targetRevision: $REVISION|; s|images: .*|images: [\"tinyllm=$IMAGE\"]|" \
  k8s/argocd/application.yaml | kubectl apply -f -

status() { kubectl -n argocd get application tinyllm -o jsonpath="$1" 2>/dev/null; }
for i in $(seq 60); do  # up to 5 minutes
  sync=$(status '{.status.sync.status}') health=$(status '{.status.health.status}') rev=$(status '{.status.sync.revision}')
  echo "argocd: sync=$sync health=$health revision=${rev:0:12}"
  [ "$sync" = Synced ] && [ "$health" = Healthy ] && [[ "$rev" == "$REVISION"* || "$REVISION" = main ]] && break
  if [ "$i" = 60 ]; then
    kubectl -n argocd get application tinyllm -o jsonpath='{.status.conditions}{"\n"}{.status.operationState.message}{"\n"}'
    echo "Argo CD did not sync $REVISION" >&2
    exit 1
  fi
  sleep 5
done
kubectl -n argocd get application tinyllm -o jsonpath='{range .status.resources[*]}{.kind}/{.name}: {.status}, {.health.status}{"\n"}{end}'
