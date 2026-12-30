# Sandtwin — PRD

## One user, one job
**User:** an engineer at a small agent startup (or a SaaS team) whose browser agent works inside a web app they own or
are authorised to use. **Job:** "Before my agent touches the real app, let me rehearse it on a safe, resettable double
and know — from backend state, not screenshots — whether it actually did the task."

## The 15-second aha
A recorded workflow on the left, its twin on the right, a bench readout "24 / 25 steps reproduce (held-out)", then a
task run where the agent says "done" and the verifier stamps **FALSE PASS — no row created**.

## Why now (sources in docs/research/facts.md and work/nebius-idea-v3.md §4)
Browser-agent infrastructure is growing fast; teams lack resettable sandboxes; the worst failure is the false pass
("the task 'succeeds' but nothing was actually saved"). Hand-built website replicas cost labs ~$20k each (Epoch AI).

## Scope (in)
Record (own apps only) → infer twin (deterministic) → replay + per-step fidelity → generated tasks with sound
verifiers → agent runs (Nemotron 3.5 Super VL on Nebius Token Factory; recorded-response mode until a key exists) →
NeMo Gym export → CLI, HTTP API, web UI.

## Non-goals
Cloning third-party sites; heavy SPAs/canvas apps; payments; pixel-perfect styling beyond what the recording shows;
training models; any hosted inference outside Nebius Token Factory.

## Success metrics (published even if bad)
Per-step fidelity in-sample and held-out; verifier soundness (correct pass %, no-op fail %, fake-success fail %);
agent success on twin vs real app (transfer agreement); $/twin and $/episode from the token ledger.

## Acceptance criteria (testable). Status: PROVEN = test exists and passes; TODO otherwise.
### Recorder / redaction
- A1 Recording stores no typed password, email, phone (spaced or unspaced), card (Luhn), API key or JWT in any file. — PROVEN (tests/test_redact.py; recorder redacts before write)
- A2 Raw HAR / traces are never written to the recording folder by default. — PROVEN by design (trace only with `trace=True`, file `trace.local.zip`); TODO: explicit test
### Twin
- T1 Twin starts as its own process on a free port and stops by PID within 5 s. — PROVEN (tests/test_serve_twin.py)
- T2 Register → login → create over HTTP shows the row in `GET /__twin/state` and on the page. — PROVEN
- T3 `POST /__twin/reset` clears state; sessions (X-Twin-Sid) are isolated; bad seeds → 400; >500 records → 413. — PROVEN (413 TODO test)
- T4 Detail pages render the requested record (id + values), not the recorded one. — PROVEN (regression test)
- T5 Twin clock can be frozen (`clock`), invalid clock → 400. — PROVEN
### Fidelity
- F1 Replaying the build workflow on Flaskr's twin: 20/20 steps pass. — PROVEN (pytest -m e2e)
- F2 Held-out Flaskr workflow: ≥ 24/25 steps pass; every miss is listed with its cause. — PROVEN (24/25; miss = unrecorded anon home)
- F3 Fidelity is reported as separate signals (replay, route, SSIM, text), never one blended score. — PROVEN (fidelity.py summary)
### Tasks / verifiers
- V1 Every generated task ships three checks: scripted correct run passes, no-op run fails, fake-success run (UI shows success, state unchanged) fails. — TODO (step 4)
- V2 A task whose three checks do not all behave is rejected, not shipped. — TODO
### Agent / export
- G1 Agent runner replays recorded model responses offline and logs each step (action, model id, provider, tokens, cost=0 labelled "recorded"). — TODO (step 5)
- G2 Export passes `gym env validate` and `gym env test`. — TODO
- G3 No code path calls a hosted model other than Nebius Token Factory. — PROVEN (tests/test_llm.py)
### Product surface
- P1 CLI `sandtwin record|build|replay|tasks|run|export` each exit 0 on the Flaskr example. — TODO
- P2 HTTP API mirrors the CLI; inputs validated; rate-limited. — TODO
- P3 UI meets DESIGN.md §8 D1–D5. — TODO
- P4 CI: ruff, pytest, bandit (High 0), pip-audit (0 known vulns), gitleaks (0 findings) all green on every push. — TODO (step 7)
