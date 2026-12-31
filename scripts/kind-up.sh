#!/usr/bin/env bash
# Creates a kind cluster with cert-manager, metrics-server, KEDA, KServe in Standard mode,
# Envoy Gateway (weighted canary traffic split) and Prometheus (KEDA scaling, canary analysis).
set -euo pipefail
CLUSTER="${CLUSTER:-tinyllm}"
KSERVE_VERSION="${KSERVE_VERSION:-v0.21.0}"
CERT_MANAGER_VERSION="${CERT_MANAGER_VERSION:-v1.17.0}"
KEDA_VERSION="${KEDA_VERSION:-2.21.1}"
ENVOY_GATEWAY_VERSION="${ENVOY_GATEWAY_VERSION:-v1.10.1}"

kind get clusters 2>/dev/null | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" --wait 120s
kubectl config use-context "kind-$CLUSTER"

helm upgrade -i cert-manager cert-manager --repo https://charts.jetstack.io \
  --version "$CERT_MANAGER_VERSION" -n cert-manager --create-namespace --set crds.enabled=true --wait
helm upgrade -i metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server \
  -n kube-system --set 'args={--kubelet-insecure-tls}' --wait
# Before KServe: its controller only manages KEDA ScaledObjects if the KEDA CRDs exist when it starts.
helm upgrade -i keda keda --repo https://kedacore.github.io/charts \
  --version "$KEDA_VERSION" -n keda --create-namespace --wait
helm upgrade -i kserve-crd oci://ghcr.io/kserve/charts/kserve-crd \
  --version "$KSERVE_VERSION" -n kserve --create-namespace --wait
helm upgrade -i kserve oci://ghcr.io/kserve/charts/kserve-resources \
  --version "$KSERVE_VERSION" -n kserve --set kserve.controller.deploymentMode=Standard --wait
# Gateway API CRDs and controller; scripts/canary.sh splits traffic with an HTTPRoute.
helm upgrade -i eg oci://docker.io/envoyproxy/gateway-helm \
  --version "$ENVOY_GATEWAY_VERSION" -n envoy-gateway-system --create-namespace --wait

"$(dirname "$0")/monitoring-up.sh"
