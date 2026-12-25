#!/usr/bin/env bash
# Installe les briques de plateforme dans le cluster courant (kubectl context) :
# ingress-nginx, metrics-server, Dapr (mTLS), Prometheus/Grafana/Alertmanager, Loki + Alloy, Tempo,
# OpenTelemetry Collector, Falco (optionnel : WITH_FALCO=1).
set -euo pipefail
cd "$(dirname "$0")/.."
step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

DAPR_VERSION="${DAPR_VERSION:-1.17.2}"

step "Dépôts Helm"
helm repo add dapr https://dapr.github.io/helm-charts >/dev/null
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
helm repo add grafana https://grafana.github.io/helm-charts >/dev/null
helm repo add kedacore https://kedacore.github.io/charts >/dev/null
helm repo add falcosecurity https://falcosecurity.github.io/charts >/dev/null
helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/ >/dev/null
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx >/dev/null
helm repo update >/dev/null

step "Ingress NGINX"
if [ "${KIND:-0}" = "1" ]; then
  # kind : le contrôleur doit tourner sur le nœud control-plane, dont les ports 80/443 sont exposés à l'hôte
  kubectl label node telcocare-control-plane ingress-ready=true --overwrite
  helm -n ingress-nginx status ingress-nginx >/dev/null 2>&1 || \
    kubectl delete -f https://kind.sigs.k8s.io/examples/ingress/deploy-ingress-nginx.yaml --ignore-not-found >/dev/null 2>&1 || true
  helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx --create-namespace \
    --set controller.hostPort.enabled=true \
    --set controller.service.type=NodePort \
    --set-string controller.nodeSelector.ingress-ready=true \
    --set "controller.tolerations[0].key=node-role.kubernetes.io/control-plane" \
    --set "controller.tolerations[0].operator=Exists" \
    --set "controller.tolerations[0].effect=NoSchedule" \
    --set controller.ingressClassResource.default=true \
    --set controller.admissionWebhooks.enabled=false \
    --wait --timeout 5m
else
  helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx --create-namespace --wait
fi

step "metrics-server (pour les HPA)"
helm upgrade --install metrics-server metrics-server/metrics-server -n kube-system \
  --set args="{--kubelet-insecure-tls}" --wait

step "Dapr ${DAPR_VERSION} (mTLS activé)"
helm upgrade --install dapr dapr/dapr --version "${DAPR_VERSION}" -n dapr-system --create-namespace \
  --set global.mtls.enabled=true --set global.logAsJson=true --wait

step "KEDA (autoscaling selon le retard Kafka)"
helm upgrade --install keda kedacore/keda -n keda --create-namespace -f k8s/keda/values.yaml --wait --timeout 5m

step "Secrets applicatifs"
bash scripts/generate-secrets.sh

step "Prometheus + Alertmanager + Grafana"
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack -n monitoring --create-namespace \
  -f k8s/observability/values-kube-prometheus-stack.yaml --wait --timeout 10m

step "Loki + Alloy (logs) et Tempo (traces)"
helm upgrade --install loki grafana/loki -n monitoring -f k8s/observability/values-loki.yaml --wait --timeout 10m
helm upgrade --install alloy grafana/alloy -n monitoring -f k8s/observability/values-alloy.yaml --wait
helm upgrade --install tempo grafana/tempo -n monitoring -f k8s/observability/values-tempo.yaml --wait
kubectl apply -f k8s/observability/otel-collector.yaml

step "Tableaux de bord Grafana"
for f in observability/grafana/dashboards/*.json; do
  name="dashboard-$(basename "$f" .json)"
  kubectl -n monitoring create configmap "$name" --from-file="$f" --dry-run=client -o yaml \
    | kubectl label --local -f - grafana_dashboard=1 -o yaml \
    | kubectl annotate --local -f - grafana_folder=TelcoCare -o yaml | kubectl apply -f -
done

if [ "${WITH_FALCO:-0}" = "1" ]; then
  step "Falco + Falcosidekick (sécurité runtime)"
  TOKEN=$(kubectl -n monitoring get secret aiops-webhook -o jsonpath='{.data.token}' | base64 -d)
  helm upgrade --install falco falcosecurity/falco -n falco --create-namespace \
    -f k8s/security/values-falco.yaml \
    --set-string falcosidekick.config.webhook.customHeaders="Authorization:Bearer ${TOKEN}" --wait --timeout 10m
fi

echo -e "\nPlateforme installée."
