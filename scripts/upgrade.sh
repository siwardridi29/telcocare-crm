#!/usr/bin/env bash
# Met à jour une plateforme TelcoCare DÉJÀ déployée sur kind (sans recréer le cluster) :
# nouvelles images, Ingress corrigé, observabilité sous /grafana /prometheus..., Keycloak sous /auth.
set -euo pipefail
cd "$(dirname "$0")/.."
step() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
SERVICES=(customer-service complaint-service ai-service diagnostic-service outage-service billing-service
          appointment-service notification-service feedback-service analytics-service aiops-agent)

kubectl config use-context kind-telcocare >/dev/null

step "1/6 Images (reconstruction + chargement dans kind)"
bash scripts/images.sh

step "2/6 Ingress NGINX sur le nœud control-plane (ports 80/443 de l'hôte)"
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx >/dev/null 2>&1 || true
helm repo update >/dev/null
kubectl label node telcocare-control-plane ingress-ready=true --overwrite
helm -n ingress-nginx status ingress-nginx >/dev/null 2>&1 || \
  kubectl delete -f https://kind.sigs.k8s.io/examples/ingress/deploy-ingress-nginx.yaml --ignore-not-found >/dev/null 2>&1 || true
helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx --create-namespace \
  --set controller.hostPort.enabled=true --set controller.service.type=NodePort \
  --set-string controller.nodeSelector.ingress-ready=true \
  --set "controller.tolerations[0].key=node-role.kubernetes.io/control-plane" \
  --set "controller.tolerations[0].operator=Exists" --set "controller.tolerations[0].effect=NoSchedule" \
  --set controller.ingressClassResource.default=true --set controller.admissionWebhooks.enabled=false \
  --wait --timeout 5m

step "3/6 Observabilité (Grafana /grafana, Prometheus /prometheus, Alertmanager /alertmanager)"
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack -n monitoring \
  -f k8s/observability/values-kube-prometheus-stack.yaml --wait --timeout 10m

step "4/6 KEDA et secrets (Redis, Keycloak)"
helm repo add kedacore https://kedacore.github.io/charts >/dev/null 2>&1 || true
helm repo update kedacore >/dev/null
helm upgrade --install keda kedacore/keda -n keda --create-namespace -f k8s/keda/values.yaml --wait --timeout 5m
bash scripts/generate-secrets.sh

step "5/6 Application (authentification Keycloak activée)"
kubectl apply -k k8s/overlays/dev
kubectl apply -f k8s/observability/servicemonitors.yaml -f k8s/observability/prometheus-rules.yaml
# Un Deployment ne peut pas être piloté à la fois par un HPA et par KEDA
kubectl -n telcocare delete hpa ai-service notification-service --ignore-not-found
kubectl apply -f k8s/keda/scaledobjects.yaml
kubectl -n telcocare rollout status deployment/redis --timeout=180s

step "6/6 Redémarrage progressif"
kubectl -n telcocare rollout restart deployment
for d in redis keycloak frontend kafka-ui "${SERVICES[@]}"; do
  kubectl -n telcocare rollout status "deployment/$d" --timeout=600s   # 1er démarrage de Keycloak avec PostgreSQL : quelques minutes
done

echo "  Nettoyage des anciennes images"
bash scripts/images.sh clean

cat <<EOF

  Mise à jour terminée.

  Accès (point d'entrée unique) :  http://localhost
  Si la page ne répond pas :       bash scripts/open.sh   puis   http://localhost:8090

  Comptes (mot de passe Telco2026!) : client1, agent1, admin1
  Démonstration : python3 scripts/demo.py      (5 scénarios, voir SOUTENANCE.md)
EOF
