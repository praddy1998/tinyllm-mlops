#!/usr/bin/env bash
# Installs Prometheus and Grafana into the kind cluster and loads the tinyllm dashboard.
set -euo pipefail
CHART_VERSION="${CHART_VERSION:-83.4.0}"

helm upgrade -i monitoring kube-prometheus-stack --repo https://prometheus-community.github.io/helm-charts \
  --version "$CHART_VERSION" -n monitoring --create-namespace --wait --timeout 10m \
  --set alertmanager.enabled=false \
  --set nodeExporter.enabled=false \
  --set prometheus.prometheusSpec.podMonitorSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.ruleSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.scrapeInterval=15s
kubectl apply -f k8s/monitoring/

echo "Grafana: kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80, then http://localhost:3000"
echo "Password for admin: kubectl -n monitoring get secret monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d"
