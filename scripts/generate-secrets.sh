#!/usr/bin/env bash
# Génère TOUS les secrets de la plateforme avec des valeurs aléatoires et les crée dans Kubernetes.
# Aucun secret n'est stocké dans Git. En production : Sealed Secrets, External Secrets ou Vault.
set -euo pipefail
NS="${NAMESPACE:-telcocare}"
SERVICES=(customer complaint diagnostic outage billing appointment notification feedback analytics aiops)

# (pas de « tr < /dev/urandom | head » : avec pipefail, le SIGPIPE de tr arrêterait le script)
rand() { head -c 64 /dev/urandom | base64 -w0 | LC_ALL=C tr -dc 'A-Za-z0-9' | cut -c1-"${1:-24}"; }
apply_secret() { kubectl -n "$NS" create secret generic "$@" --dry-run=client -o yaml | kubectl apply -f - >/dev/null; }

kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

# Redis (state store Dapr) : créé aussi lors de la mise à jour d'une plateforme déjà installée
kubectl -n "$NS" get secret crm-redis >/dev/null 2>&1 || apply_secret crm-redis --from-literal=password="$(rand 24)"
# Keycloak : base PostgreSQL et compte technique d'inscription (créés aussi lors d'une mise à jour)
kubectl -n "$NS" get secret crm-keycloak-db >/dev/null 2>&1 || apply_secret crm-keycloak-db --from-literal=password="$(rand 24)"
kubectl -n "$NS" get secret crm-registration >/dev/null 2>&1 || apply_secret crm-registration --from-literal=client_secret="$(rand 32)"

# Ne pas écraser les secrets existants (sinon PostgreSQL et les services ne seraient plus d'accord)
if kubectl -n "$NS" get secret crm-postgres-admin >/dev/null 2>&1 && [ "${FORCE:-0}" != "1" ]; then
  echo "Secrets déjà présents (FORCE=1 pour les régénérer avant le premier démarrage de PostgreSQL)."
  exit 0
fi

ADMIN_PWD=$(rand 28)
INIT_SQL=$(mktemp)
trap 'rm -f "$INIT_SQL"' EXIT

for svc in "${SERVICES[@]}"; do
  pwd=$(rand 24)
  cat >> "$INIT_SQL" <<SQL
CREATE USER ${svc} WITH PASSWORD '${pwd}';
CREATE DATABASE ${svc}_db OWNER ${svc};
REVOKE CONNECT ON DATABASE ${svc}_db FROM PUBLIC;
SQL
  apply_secret "crm-db-${svc}" \
    --from-literal=DATABASE_URL="postgresql+psycopg://${svc}:${pwd}@postgres.${NS}.svc.cluster.local:5432/${svc}_db"
  echo "  secret crm-db-${svc} créé"
done

apply_secret crm-postgres-admin --from-literal=password="$ADMIN_PWD"
apply_secret crm-postgres-init --from-file=init.sql="$INIT_SQL"
apply_secret crm-keycloak-admin --from-literal=password="$(rand 20)"
WEBHOOK=$(rand 32)
apply_secret crm-aiops-webhook --from-literal=token="$WEBHOOK"
apply_secret crm-llm --from-literal=api_key="${LLM_API_KEY:-}"

# Le même jeton doit être connu d'Alertmanager (namespace monitoring) et de Falcosidekick
kubectl get ns monitoring >/dev/null 2>&1 || kubectl create ns monitoring
kubectl -n monitoring create secret generic aiops-webhook --from-literal=token="$WEBHOOK" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
echo "Secrets générés dans le namespace $NS (et monitoring/aiops-webhook)."
echo "Mot de passe admin Keycloak : kubectl -n $NS get secret crm-keycloak-admin -o jsonpath='{.data.password}' | base64 -d"
