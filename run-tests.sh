#!/usr/bin/env bash
# With pytest arguments run only the selected backend tests.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
(cd backend && PYTHONPATH=src python3 -m pytest tests/ -p no:cacheprovider -q "$@")
if [[ $# -eq 0 ]]; then
  node --test frontend/tests/*.mjs
fi
