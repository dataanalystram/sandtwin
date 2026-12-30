# Security notes

Gates on every push (scripts/ci.sh, .github/workflows/ci.yml): ruff, pytest, bandit (High = 0; Medium currently 0),
pip-audit (0 known vulns except the documented ignore below), gitleaks (0 findings).

## Accepted advisory (re-check weekly; remove the ignore when a fixed Pillow ships)
- **GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940, Pillow 13.0.0 (no fixed version yet, checked 30 Dec 2026).** Integer overflow in
  `ImageMath` divide/modulo reachable from a crafted mode-I TIFF. Sandtwin never imports `ImageMath` and only opens PNG
  screenshots it captured itself, so the vulnerable path is unreachable. `grep -rn ImageMath sandtwin` must stay empty
  (tests/test_security_policy.py).

## Design rules enforced by tests
- Recordings never contain typed passwords, emails, phones, cards, keys or JWTs (tests/test_redact.py); binary request
  bodies are never stored (tests/test_recorder_bodies.py); raw HAR/traces never written by default.
- Twin control endpoints (`/__twin/state`, `/__twin/reset`) need a per-run control token the agent's browser never
  sees; the agent's `goto` cannot reach `/__twin/*` or other sites (tests/test_serve_twin.py, tests/test_agent.py).
- SQL column names in twins are allow-listed (`IDENT_RE`); all values are bound parameters.
- Only Nebius Token Factory hosts are accepted for model calls; PII guard + hard spend cap (tests/test_llm.py).
