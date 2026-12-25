#!/usr/bin/env bash
# Déploiement complet sur un cluster local kind, de zéro à la plateforme opérationnelle (~10-15 min).
# Prérequis : docker, kind, kubectl, helm. Mémoire conseillée : 12 Go pour Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
step() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
SERVICES=(customer-service complaint-service ai-service diagnostic-service outage-service billing-service
          appointment-service notification-service feedback-service analytics-service aiops-agent)

for bin in docker kind kubectl helm; do
  command -v "$bin" >/dev/null || { echo "Outil manquant : $bin"; exit 1; }
done

step "1/5 Cluster kind « telcocare »"
kind get clusters | grep -qx telcocare || kind create cluster --config k8s/kind-config.yaml
kubectl config use-context kind-telcocare

step "2/5 Construction et chargement des images"
bash scripts/images.sh

step "3/5 Briques de plateforme (Dapr, observabilité, sécurité)"
KIND=1 bash scripts/install-platform.sh

step "4/5 Application (kustomize overlay dev)"
kubectl apply -k k8s/overlays/dev
kubectl apply -f k8s/observability/servicemonitors.yaml -f k8s/observability/prometheus-rules.yaml
# Un Deployment ne peut pas être piloté à la fois par un HPA et par KEDA
kubectl -n telcocare delete hpa ai-service notification-service --ignore-not-found
kubectl apply -f k8s/keda/scaledobjects.yaml

step "5/5 Attente du démarrage"
kubectl -n telcocare rollout status statefulset/postgres --timeout=300s
kubectl -n telcocare rollout status statefulset/kafka --timeout=300s
for svc in "${SERVICES[@]}" frontend; do
  kubectl -n telcocare rollout status "deployment/$svc" --timeout=300s
done

cat <<EOF

  Plateforme TelcoCare déployée.

    Point d'entrée unique : http://localhost
    (secours sans Ingress : bash scripts/open.sh  ->  http://localhost:8090)

  Comptes (mot de passe Telco2026!) : client1, agent1, admin1
  Démonstration : python3 scripts/demo.py      (5 scénarios, voir SOUTENANCE.md)
EOF
