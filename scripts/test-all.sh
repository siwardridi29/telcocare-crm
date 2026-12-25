#!/usr/bin/env bash
# Lance les tests unitaires de chaque microservice (isolés : chaque service a son propre paquet « app »).
set -euo pipefail
cd "$(dirname "$0")/.."
failed=0
for dir in services/*/; do
  svc=$(basename "$dir")
  echo "=== $svc ==="
  if ! (cd "$dir" && python -m pytest -q -p no:cacheprovider tests "$@"); then
    failed=1
  fi
done
exit $failed
