#!/usr/bin/env bash
# Supprime entièrement le cluster local (toutes les données sont perdues)
set -euo pipefail
kind delete cluster --name telcocare
