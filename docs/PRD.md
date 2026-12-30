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
Cloning third-party sites; canvas/WebGL apps; streaming-RPC apps (untested); payments; pixel-perfect styling beyond what the recording shows;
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
- V1 Every generated task ships three checks: scripted correct run passes, no-op run fails, fake-success run (UI shows success, state unchanged) fails. — PROVEN (12/12, 60 episodes; tests/test_tasks.py)
- V2 A task whose three checks do not all behave is rejected, not shipped. — PROVEN (weak verifier rejected; test)
### Agent / export
- G1 Agent runner replays recorded model responses offline and logs each step (action, model id, provider, tokens, cost=0 labelled "recorded"). — PROVEN with scripted placeholder responses (live Nemotron UNVERIFIED)
- G2 Export passes `gym env validate` and `gym env test`. — PROVEN (exports/nemo_gym/sandtwin_flaskr/EVIDENCE.md)
- G3 No code path calls a hosted model other than Nebius Token Factory. — PROVEN (tests/test_llm.py)
### Product surface
- P1 CLI `sandtwin record|build|replay|tasks|run|export` each exit 0 on the Flaskr example. — TODO
- P2 HTTP API (read-only results) with allow-listed inputs and per-IP rate limit. — PROVEN (tests/test_api_cli.py)
- P3 UI meets DESIGN.md §8 D1–D6. — PROVEN on the deployed URL (tests/test_ui_e2e.py; Lighthouse 100/100/100/100 in CI verify-live)
- P4 CI: ruff, pytest, bandit (High 0), pip-audit, npm audit, gitleaks, browser e2e — PROVEN (green on GitHub Actions)
### SPA twin (added 30 Dec 2026)
- S1 The SPA twin serves the app's own recorded frontend and answers its binary protobuf RPC from recorded traffic, with no .proto files and no per-app code. — PROVEN (Memos; sandtwin/spa_twin.py)
- S2 Memos held-out workflow (other user, 3 other memos, reload): ≥ 12/13 steps pass against the live real app in the same browser; backend state holds exactly the typed memos; 0 coverage gaps. — PROVEN 13/13 (tests/test_spa_memos_e2e.py, CI)
- S3 The recorded traffic holds no typed password, JWT or session cookie value. — PROVEN (tests/test_spa_twin.py)
- S4 A call the recording never showed returns Connect `unimplemented` and is logged as a gap, never invented. — PROVEN
- S5 Public twin sessions are isolated per visitor; verifier state needs the control token. — PROVEN (test_public_twin_isolates_visitors)
