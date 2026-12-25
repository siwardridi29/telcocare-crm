#!/usr/bin/env bash
# Construit les 12 images et les copie dans kind en utilisant le moins de disque possible.
# Appelé par kind-up.sh et upgrade.sh.  « images.sh clean » efface les anciennes versions après une mise à jour.
set -euo pipefail
cd "$(dirname "$0")/.."
WORKERS=(telcocare-worker telcocare-worker2)      # aucun pod de l'application ne tourne sur le control-plane
MIN_GB="${MIN_GB:-10}"
SERVICES=(customer-service complaint-service ai-service diagnostic-service outage-service billing-service
          appointment-service notification-service feedback-service analytics-service aiops-agent)

if [ "${1:-}" = "clean" ]; then
  # Les images sans étiquette « import-... » sont les anciennes versions remplacées par kind load
  for n in telcocare-control-plane "${WORKERS[@]}"; do
    old=$(docker exec "$n" crictl images 2>/dev/null | awk '$1 ~ /\/import-/ && $2 == "<none>" {print $3}' | sort -u) || true
    for id in $old; do docker exec "$n" crictl rmi "$id" >/dev/null 2>&1 || true; done
  done
  docker builder prune -af >/dev/null || true
  df -h / | tail -1 | awk '{print "  Espace libre : " $4}'
  exit 0
fi

free=$(df --output=avail -BG / | tail -1 | tr -dc '0-9')
if [ "$free" -lt "$MIN_GB" ]; then
  echo "Il reste ${free} Go libres et il en faut ${MIN_GB}. Libérez de la place puis relancez." >&2
  echo "Voir ce qui prend de la place : docker system df" >&2
  exit 1
fi

for img in "${SERVICES[@]}" frontend; do
  if [ "$img" = frontend ]; then
    docker build -q -t "telcocare/$img:local" frontend >/dev/null
  else
    docker build -q -f services/Dockerfile --build-arg SERVICE="$img" -t "telcocare/$img:local" . >/dev/null
  fi
  kind load docker-image --name telcocare --nodes "$(IFS=,; echo "${WORKERS[*]}")" "telcocare/$img:local" >/dev/null
  docker image rm "telcocare/$img:local" >/dev/null || true     # kind a sa propre copie
  echo "  $img"
done
