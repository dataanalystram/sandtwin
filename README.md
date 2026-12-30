# Sandtwin

**Record a short workflow on a web app you own. Get a safe, resettable double of it (a "twin") and a task suite whose
verifiers check backend state, so an AI agent can rehearse before it touches the real app.**

- Bench (UI + results): https://dataanalystram.github.io/sandtwin/
- Try a twin yourself, Memos SPA twin (your own private session; free instance, first load can take ~50 s): https://sandtwin-memos-twin.onrender.com/
- Read-only results API: https://sandtwin-api.onrender.com/api/subjects

Every number below comes from a file in this repo and a test that recomputes it. Anything not proven is marked
**UNVERIFIED**.

## Results

Fidelity is scored per step as four separate signals: the action replayed, the URL route matches, the screenshot
matches (SSIM ≥ 0.95), and the visible text matches (≥ 0.95). A step passes only if all four pass. "Held-out" means the
twin was built from one workflow and scored on a different workflow it never saw. "Exact text" is a stricter count
(text similarity ≥ 0.9995), because the 0.95 bar can let a one-word slip through (see the ablation row).

| App | Twin | Split | Steps pass | Exact text | Evidence |
|---|---|---|---|---|---|
| Flaskr (server-rendered forms) | form twin | in-sample | **20 / 20** | 20 / 20 | `examples/flaskr/fidelity-replay.json` |
| Flaskr | form twin | **held-out** (new user, 3 posts, edit, delete, log out) | **24 / 25** | 24 / 25 | `examples/flaskr/heldout/fidelity-replay.json` |
| Memos 26.11.3 (single-page app, binary protobuf RPC) | form twin: the "before" | in-sample | **0 / 10** | 1 / 10 | `examples/memos/fidelity-replay.json` |
| Memos | SPA twin, ablation: replay recorded responses only | held-out | 7 / 13 | 3 / 13 | `examples/memos/spa/ablation_replay_only/fidelity-replay.json` |
| Memos | **SPA twin** | in-sample | **10 / 10** | 10 / 10 | `examples/memos/spa/in_sample/fidelity-replay.json` |
| Memos | **SPA twin** | **held-out** (other user and password, 3 different memos, page reload) | **13 / 13** | 13 / 13 | `examples/memos/spa/heldout/fidelity-replay.json` |
| Memos | SPA twin **deployed on Render**, scored over the internet | held-out | **13 / 13** | 13 / 13 | `examples/memos/spa/deployed/fidelity-replay.json` |

The one Flaskr held-out miss is honest: the anonymous home page was never in the training recording, so after log-out
the twin sends you to the login page instead.

For the Memos held-out run, real Memos is re-recorded live in the same browser first, so screenshots differ only by app
(real or twin), never by machine. The twin's backend state after the run holds exactly the three memos typed in the
held-out workflow, and no call fell outside what the recording covered (0 coverage gaps). Two side-by-sides:
`examples/memos/spa/heldout/composites/`.

**Tasks and verifiers (Flaskr):** 12 generated tasks, 12 / 12 pass the soundness gate. Each task's verifier must
pass a correct run and fail a no-op run plus four fake-success runs (UI only, stale row, near miss, wrong record): 60
episodes. A deliberately weak verifier is rejected by the gate. In Chromium, correct runs pass 3 / 3 and UI-only fakes
fail 3 / 3. Evidence: `examples/flaskr/tasks/suite.json`, `tests/test_tasks.py`.

**NeMo Gym export:** `gym env validate` ✓ and `gym env test` "3 cases passed" on NVIDIA-NeMo/Gym @ 81685b4.
Evidence: `exports/nemo_gym/sandtwin_flaskr/EVIDENCE.md`.

**UI checks on the deployed site** (CI job `verify-live`): axe-core 0 serious or critical issues (desktop and
mobile), reduced motion honoured (with a control test that proves the check can fail), no third-party requests, every
reading shows its denominator, the numbers on screen match the API. Lighthouse mobile: performance 100,
accessibility 100, best practices 100, SEO 100 (GitHub Actions run, 30 Dec 2026; locally 93–96 performance).

## How it works

```mermaid
flowchart LR
  subgraph Record["1 · Record (an app you own)"]
    W[workflow JSON] --> R[recorder<br/>Playwright]
    R -->|redacted DOM, screenshots,<br/>events| REC[(recording)]
    R -->|request + response bytes<br/>passwords, JWTs, cookies scrubbed| TR[(traffic)]
  end
  subgraph Build["2 · Build a twin"]
    REC --> INF[infer + compile<br/>form twin] --> FT[form twin<br/>FastAPI + Jinja]
    TR --> LRN[learn: resource store,<br/>states, aggregates,<br/>substitutions] --> ST[SPA twin<br/>app's own frontend +<br/>faked protobuf RPC]
  end
  subgraph Measure["3 · Measure"]
    FT & ST --> RP[replay a held-out workflow] --> FID[per-step fidelity<br/>replay · route · SSIM · text]
    FT --> TK[tasks + verifiers<br/>soundness gate]
    TK --> AG[agent runs<br/>Nemotron 3.5 Super VL on<br/>Nebius Token Factory<br/>live call UNVERIFIED]
  end
  FID & TK & AG --> OUT[NeMo Gym export · API · bench UI]
```

**Form twin** (`sandtwin/infer.py`, `twin.py`): for server-rendered apps, it infers pages, forms and the entity they
write, then compiles a FastAPI app with its own SQLite store, sessions and `/__twin/state` for verifiers.

**SPA twin** (`sandtwin/spa_twin.py`, `protowire.py`, `traffic.py`): most modern apps are a JavaScript bundle that
talks RPC to a backend, so regenerating HTML cannot work (Memos: 0 / 10). The SPA twin serves the app's **own**
recorded frontend (Memos is MIT; see `examples/memos/spa/NOTICE`) and answers its RPC calls itself. It needs no
`.proto` files and no per-app code:
- a schema-less protobuf codec that round-trips every recorded body byte for byte;
- `Create/List/Get/Update/Delete` calls (Google AIP naming, which Connect/gRPC APIs like Memos follow) drive a
  resource store: new requests' strings go into the recorded response shape, and the twin mints a fresh resource id;
- every other call replays a recorded response, chosen by state (which state-changing calls happened so far), then by
  exact request;
- values that flow from a request into other responses (a username) are substituted everywhere;
- counts and per-item timestamp lists are learned from the recording (only if seen at two different non-zero sizes),
  then recomputed from the store;
- timestamps shift to now; responses take as long as the real app took;
- anything the recording never showed gets a Connect `unimplemented` error, logged at `/__twin/gaps`. Nothing is
  invented.

Public twins give each visitor a private session (cookie), so one judge's memos never appear for another.

**Where Nemotron is used** (`sandtwin/llm.py`): `nvidia/Nemotron-3.5-Super-VL` on **Nebius Token Factory**
(`https://api.tokenfactory.nebius.com/v1/`, OpenAI-compatible chat completions, one composite image per request) is
the agent policy (`sandtwin/agent.py`, `NemotronPolicy`), with a per-call token and cost ledger and a spending cap.
A visual fidelity-judge role (it reads the same Original | Twin | Diff composite the bench shows) is designed but
**not wired yet**; fidelity today is the four deterministic signals above. No other hosted model or router appears in
the code (`tests/test_llm.py`). See UNVERIFIED below.

## UNVERIFIED (not yet proven)

- **No live Nemotron call yet.** There is no Nebius Token Factory key, so the request format is tested against a mock
  transport only. The agent episodes shown use **scripted placeholder responses**, labelled as such in the data and
  the UI. They show the harness, not model performance.
- Memos held-out covers sign-up, creating memos and reload. Editing, deleting and search are not exercised on Memos.
  The SPA twin's update and delete paths are tested in-process only.
- One SPA app so far (Memos). Other RPC styles (JSON REST, GraphQL, streaming RPC) are untested.
- Uptime through judging (to 9 Apr 2027): the Render free instances sleep when idle (~50 s cold start). The bench on
  GitHub Pages is static and does not sleep.

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
python -m playwright install chromium          # or set CHROMIUM_PATH to a Chromium binary
python -m pytest -q                            # unit tests (fast)
python -m pytest -q -m e2e                     # browser tests: Flaskr, Memos (needs MEMOS_BIN), UI

# Flaskr: record → twin → held-out fidelity
python -m sandtwin.replay --rec examples/flaskr/heldout/recording --build-rec examples/flaskr/recording \
  --workflow demo_apps/flaskr_workflow_heldout.json --out /tmp/flaskr-ho --live-reference

# Memos SPA twin: held-out fidelity against the real binary (Memos 26.11.3 release, MIT)
MEMOS_BIN=/path/to/memos python -m sandtwin.spa replay --build examples/memos/spa/train/recording/traffic \
  --workflow demo_apps/memos_workflow_heldout.json --live-reference --held-out --out /tmp/memos-ho

# Serve a twin, the API, or the UI
python -m sandtwin.spa_twin build --traffic examples/memos/spa/train/recording/traffic --out /tmp/twin
python -m sandtwin.spa_twin serve --dir /tmp/twin --port 8095
cd ui && npm ci && npm run build && cd .. && python -m sandtwin api --port 8090   # UI at http://127.0.0.1:8090/
```

CI on every push: ruff, pytest, bandit (High 0), pip-audit, npm audit, gitleaks, then the browser tests. Pages deploys
the bench and checks it live. Security notes: `docs/SECURITY.md`. Design rules: `docs/DESIGN.md`. Spec and acceptance
criteria: `docs/PRD.md`. Third-party licences: `NOTICE`.

Licence: MIT. Built for the Nebius AI Builder Hackathon (2027).
