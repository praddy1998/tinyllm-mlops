#!/usr/bin/env bash
# Creates a kind cluster with cert-manager, metrics-server (for HPA) and KServe in Standard mode.
set -euo pipefail
CLUSTER="${CLUSTER:-tinyllm}"
KSERVE_VERSION="${KSERVE_VERSION:-v0.21.0}"
CERT_MANAGER_VERSION="${CERT_MANAGER_VERSION:-v1.17.0}"

kind get clusters 2>/dev/null | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" --wait 120s
kubectl config use-context "kind-$CLUSTER"

helm upgrade -i cert-manager cert-manager --repo https://charts.jetstack.io \
  --version "$CERT_MANAGER_VERSION" -n cert-manager --create-namespace --set crds.enabled=true --wait
helm upgrade -i metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server \
  -n kube-system --set 'args={--kubelet-insecure-tls}' --wait
helm upgrade -i kserve-crd oci://ghcr.io/kserve/charts/kserve-crd \
  --version "$KSERVE_VERSION" -n kserve --create-namespace --wait
helm upgrade -i kserve oci://ghcr.io/kserve/charts/kserve-resources \
  --version "$KSERVE_VERSION" -n kserve --set kserve.controller.deploymentMode=Standard --wait
