#!/usr/bin/env bash
# Accès de secours sans Ingress : relaie le frontend (et donc /auth, /grafana, /prometheus, /kafka-ui) sur un port local.
PORT="${1:-8090}"
echo "TelcoCare disponible sur http://localhost:${PORT}  (Ctrl+C pour arrêter)"
exec kubectl -n telcocare port-forward svc/frontend "${PORT}:8080"
