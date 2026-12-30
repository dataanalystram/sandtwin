# Memos (second demo subject) — honest result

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
  published .proto schemas). Not built.
