# Memos (second demo subject)

## After: SPA twin (30 Dec 2026)
See `spa/`. The SPA twin serves Memos' own recorded frontend and fakes its protobuf RPC backend from recorded traffic.
In-sample 10/10, HELD-OUT 13/13 (other user, 3 different memos, reload; live real-app reference), deployed on Render
13/13 over the internet; ablation (replay recorded responses only) 7/13. Tests: tests/test_spa_twin.py, tests/test_spa_memos_e2e.py.

## Before: form twin — honest negative result (kept as the baseline)

Memos 26.11.3 (MIT, https://github.com/usememos/memos), official linux_arm64 binary (sha256 96a31f7a…93e1), run locally
by `sandtwin.serve.start_memos`. Workflow: create admin account, skip welcome guide, write two memos (10 steps).

- Recording: 10/10 steps ok. Memos talks Connect RPC with **binary protobuf** bodies (`application/proto`). The sign-up
  body carries the password in clear inside the protobuf → Sandtwin now stores binary bodies as size-only stubs (test:
  tests/test_recorder_bodies.py). Redaction no longer mangles SVG path data (was 34 PHONE + 5 CARD false positives).
- Deterministic inference: no list structure found; all 5 mutating calls `unknown` (opaque binary bodies).
- Replay on the compiled twin: **0 / 10 steps pass** (fidelity-replay.json). The SPA routes client-side
  (`/` → `/auth/signup`), and the compiled twin has no JS, so nothing is clickable.
- Conclusion: the current twin covers server-rendered form apps (Flaskr: 20/20 in-sample, 24/25 held-out). SPAs with
  binary RPC need a different twin mode (serve the app's own MIT frontend, mock its API from recorded calls using the
  published .proto schemas). → Built as the SPA twin (above); it turned out the .proto schemas were not needed.
