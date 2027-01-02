#!/usr/bin/env bash
# Installs Argo CD into the current cluster (run after kind-up.sh).
set -euo pipefail
ARGOCD_VERSION="${ARGOCD_VERSION:-v3.6.7}"
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
# Server-side apply: the CRDs are too large for the last-applied annotation of a client-side apply.
kubectl apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/$ARGOCD_VERSION/manifests/install.yaml"
kubectl -n argocd wait deploy --all --for=condition=Available --timeout=300s
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=300s
echo "Argo CD UI: kubectl -n argocd port-forward svc/argocd-server 8443:443, then https://localhost:8443"
echo "Password for admin: kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"
