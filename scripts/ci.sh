#!/bin/sh
# Sandtwin gates (same as .github/workflows/ci.yml). Each gate must pass; e2e runs separately (needs chromium).
set -e
PY=${PY:-python}
echo "== ruff";      $PY -m ruff check .
echo "== pytest";    $PY -m pytest -q
echo "== bandit";    $PY -m bandit -q -r sandtwin -lll        # High severity must be 0
echo "== pip-audit"; $PY -m pip_audit --progress-spinner off --ignore-vuln GHSA-rr9w-vmjp-9cg9   # see docs/SECURITY.md
echo "== gitleaks";  ${GITLEAKS:-gitleaks} git --no-banner --redact . && ${GITLEAKS:-gitleaks} dir --no-banner --redact .
echo "ALL GATES GREEN"
