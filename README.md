# Sandtwin

**Record a short workflow on a web app you own. Get a safe, resettable double of it (a "twin") and a task suite whose
verifiers check backend state, so an AI agent can rehearse before it touches the real app.**

- Bench (UI + results): https://dataanalystram.github.io/sandtwin/
- Try a twin yourself, Memos SPA twin (your own private session; free instance, first load can take ~50 s): https://sandtwin-memos-twin.onrender.com/
- Read-only results API: https://sandtwin-api.onrender.com/api/subjects

Every number below comes from a file in this repo and a test that recomputes it. Anything not proven is marked
**UNVERIFIED**.

## Nemotron in the loop: the model proposes, deterministic gates decide

NVIDIA Nemotron 3.5 Super VL does three jobs. None of its outputs is trusted on its own word:

| Job | What the model does | What decides | Result | Evidence |
|---|---|---|---|---|
| Task synthesis | Reads what the recording showed (entity, fields, actions) and a seed state; writes tasks and verifier specs as JSON | (1) consistency gate: kind observed, fields exist, target in seed, instruction quotes the login, values and target verbatim; (2) three-way soundness on the twin: correct run passes, no-op and every typed fake fail | first prompt **0 / 12 kept** (the gate rejected all: values not quoted, target missing); revised prompt **12 / 12 kept** | `examples/flaskr/nemotron/synth-run1.json`, `synth.json` |
| Agent | Drives the app through numbered marks (set-of-marks), one JSON action per turn | the state verifier reads the database; the agent's "done" is never the verdict | see Twin vs real below | `examples/flaskr/nemotron/transfer-run*/` |
| Visual judge | Reads one Original \| Twin \| Diff composite per request and names the functional difference | compared with the four deterministic signals; disagreements flagged, never trusted | **not run**: the provider refused every image request ("content safety screening is temporarily unavailable") | `examples/flaskr/nemotron/vjudge-heldout.json` |

**Provider, honestly.** These calls ran on the **NVIDIA API catalog** (`integrate.api.nvidia.com`, requested model
`nvidia/nemotron-3.5-super-vl-120b-a12b`; the API reports the served model as `private/nvidia/nemotron-3.5-super-120b-a12b`).
The client (`sandtwin/llm.py`) picks the provider only from `SANDTWIN_LLM_BASE_URL`, so moving to **Nebius Token
Factory** is one setting (`https://api.tokenfactory.nebius.com/v1/`, model `nvidia/Nemotron-3.5-Super-VL`). Every
ledger line and result names its provider, host, requested and served model, tokens, latency and cost. Cost is
computed at Token Factory list price ($0.30 / $0.06 / $0.90 per 1M input / cached / output tokens); the NVIDIA
catalog calls were billed $0. **A Token Factory runtime call is not yet verified** (no key yet). Recorded
responses are kept as fixtures, so CI replays them without spending anything (`tests/test_nemotron_jobs.py`).

Images: while the catalog refused images, the agent ran on the numbered mark list alone, and every such step is
labelled `modality: text-marks`. No step claims to have used a screenshot.

## Twin vs real: does rehearsal on the twin predict the real app?

The same Nemotron agent ran the same 12 synthesized tasks (4 create, 4 update, 4 delete) on the twin **and** on the
real Flaskr app. One verifier scored both sides (the twin's state API; the real app's SQLite, read out of band).

| Run | Twin build | Browser dialogs | Same verdict | Cohen's κ | Same false-pass behaviour | Agent success (twin / real) | Calls · tokens · cost (TF list) |
|---|---|---|---|---|---|---|---|
| 1 | before the fix below | dismissed | 11 / 11 (1 twin episode crashed) | 1.0 | **8 / 11** | 8 / 11 · 8 / 11 | 199 · 75,692 · $0.0272 |
| 2 | re-emits recorded dialogs | dismissed, agent told | 12 / 12 | 1.0 | **12 / 12** (0 false passes either side) | 8 / 12 · 8 / 12 | 244 · 97,607 · $0.0348 |

**What run 1 found.** On every delete task the two sides failed for different reasons. Real Flaskr asks "Are you
sure?" in a `confirm()` dialog. The harness dismissed it, nothing was deleted, and the agent said "done" anyway: a
**false pass on the real app**, caught by the verifier. The twin had no dialog at all (snapshots are script-free), so
its Delete button acted at once, and the agent went on deleting other posts. Outcome agreement looked perfect while
the behaviour differed. Fix: the recorder already logs every dialog; the twin now re-emits a recorded `confirm()` on
the same control (`sandtwin/twin.py`, `_replay_dialogs`), and the harness tells the agent when a dialog appeared.
Run 2 re-ran the identical tasks on the fixed twin.

**What run 2 found.** With the dialog re-emitted, the twin now behaves like the real app on the four delete tasks:
on both sides the agent clicked Delete, the `confirm()` was dismissed, the post stayed, and the agent kept trying and
never claimed success. Both sides fail every delete for the same reason ("target record still exists"), with **no
false pass on either side**; creates and updates pass on both (8 / 12). Evidence:
`examples/flaskr/nemotron/transfer-run2/transfer.json`, step strips in `transfer-run2/strips/`, ledger and recorded
fixtures alongside. All steps ran text-marks only (no screenshot input).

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
| Memos | SPA twin built from a CRUD recording, before it learned search | held-out (other user, 4 memos, **edit, delete, search**, reload) | 24 / 25 | 22 / 25 | `examples/memos/spa/crud_heldout/fidelity-replay-before-search-filter.json` |
| Memos | **SPA twin** with a learned search filter | **held-out** (same workflow) | **25 / 25** | 23 / 25 | `examples/memos/spa/crud_heldout/fidelity-replay.json` |

The one Flaskr held-out miss is honest: the anonymous home page was never in the training recording, so after log-out
the twin sends you to the login page instead.

For the Memos held-out run, real Memos is re-recorded live in the same browser first, so screenshots differ only by app
(real or twin), never by machine. The twin's backend state after the run holds exactly the three memos typed in the
held-out workflow, and no call fell outside what the recording covered (0 coverage gaps). Two side-by-sides:
`examples/memos/spa/heldout/composites/`.

**Edit, delete and search on Memos.** A new training recording (`demo_apps/memos_workflow_crud.json`: sign up,
three memos, edit one, delete one, search "basil") recorded 23 / 23 steps on real Memos. Held-out
(`memos_workflow_crud_heldout.json`: another user, four other memos, edit and delete different ones, search
"passport") first scored 24 / 25: the search step showed every memo, because the twin returned the whole list. The
twin now learns a search filter from that single example with no knowledge of the filter language: the recorded list
request differed from the usual one by an inserted fragment `&& (content.contains("basil"))` and the response held only
memos containing "basil", so the fragment becomes a template with a slot. Held-out is then 25 / 25, 0 coverage gaps,
and the twin's state holds the three memos the user kept. The two inexact-text steps are the edit screen, where the
twin's timestamp differs by seconds.

**Tasks and checkers on the Memos twin** (`sandtwin/memos_tasks.py`, `examples/memos/spa/tasks/memos_tasks.json`):
3 tasks (create, edit, delete), 18 browser episodes, **3 / 3 sound**: the correct run passes; the no-op and every
fake fails (typed but never saved, near miss, saved twice, wrong memo, right action plus collateral damage, already
there). The twin's state has protobuf field numbers, not names, so the checker learns which field holds the text from
the seed itself. **Check strength** (mutation testing, after Screen2Bench): each mutant drops or weakens one checker
clause; **10 / 14 mutants are killed**. The 4 survivors name clauses no fake exercises yet (creator; "no new memo" on
edit and delete; "target still exists" on edit, which "others unchanged" already covers).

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
    SY[Nemotron proposes<br/>tasks + verifier specs] --> TK[gates: consistency +<br/>3-way soundness]
    FT & ST --> TK
    TK --> AG[Nemotron agent on twin<br/>AND on the real app] --> V[state verifier<br/>decides]
    V --> TR[twin vs real<br/>agreement]
  end
  FID & TK & TR --> OUT[NeMo Gym export · API · bench UI]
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

**Where Nemotron is used:** task synthesis (`sandtwin/synth.py`), the agent (`sandtwin/agent.py`, `transfer.py`), and the
visual judge (`sandtwin/vjudge.py`, built and tested, not yet run live). All go through `sandtwin/llm.py`: two allowed
hosts (Nebius Token Factory, NVIDIA API catalog), PII refused before sending, a spend cap, retries with backoff, a
minimum gap between calls on the free tier, and a fixture mode for CI. No other hosted model or router appears in the
code (`tests/test_llm.py`).

## Related work, and how Sandtwin differs

| Work | What it does | Difference |
|---|---|---|
| [Screen2Bench](https://arxiv.org/abs/2611.39246) (Stanford, Nov 2026) | Claude Code multi-agent plugin: screen recordings → interactive environment + tasks + verifiers validated on correct and incorrect runs; "check strength" by mutation testing | Same pipeline shape and verifier idea; Sandtwin reads real traffic, builds the twin deterministically ($0, no coding agent), uses typed fake-success runs, and borrows check strength (cited above) |
| [niko](https://github.com/TomoKanazawa/niko) | Record once, serve the app's own frontend at its URLs, `501` for uncaptured requests, verified / replayed-only labels, held-back instances; a coding agent builds a stateful copy | Closest to the SPA twin. Sandtwin's stateful layer is learned from traffic (resource store, aggregates, search filter) instead of generated code, and adds task soundness gates, a twin-vs-real agent study and a NeMo Gym export |
| [forge-replica](https://github.com/iamalisajid/forge-replica) | URL → standalone full-stack replica by agents with deterministic gates; held-out scenarios; write-rollback mutants | forge produces new code; Sandtwin replays the recorded app and is much lighter. Both use held-out checks and negatives |
| [WebArena-Infinity](https://github.com/web-arena-x/webarena-infinity) | Multi-agent pipeline generates browser environments with verifiable tasks from manuals and workflows, at scale | Generated synthetic apps at scale; Sandtwin targets *your own* app from one recording and measures fidelity against it |
| [VeriEnv](https://arxiv.org/abs/2603.10505) (ICML 2026) | A coding agent clones real websites into executable environments with an SDK for verifiable rewards | Same goal of verifiable rewards; Sandtwin clones by recording rather than by a coding agent and reports held-out fidelity per step |
| [CUA-Gym-Hub](https://github.com/xlang-ai/CUA-Gym-Hub) | Mock web apps with per-episode session isolation and `/verify` endpoints (also shipped in NeMo Gym) | Hand-built mocks; Sandtwin derives the mock from a recording and exports to NeMo Gym |
| [Plato Web Clone Bench](https://plato.so/research/web-clone-bench) | 9 reference apps; models rebuild them from scratch; expert verifiers | Measures models' cloning ability; Sandtwin is a tool for your app |
| [Vibrant Labs Cloning Bench](https://vibrantlabs.com/research/cloning-bench) | Agents clone apps visually with a pixel-diff loop; SSIM metrics | Sandtwin adds function and backend state to the visual signal |

Honest differentiators: deterministic and $0 to build a twin; an open model on Nebius / NVIDIA for the AI roles,
each gated; typed fake-success soundness gate plus check strength; schema-less binary RPC twinning; a published
twin-vs-real agreement study; NeMo Gym export. No single piece is new; the combination is the contribution.

## UNVERIFIED (not yet proven)

- **No Nebius Token Factory runtime call yet** (no key). Live Nemotron calls so far ran on the NVIDIA API catalog
  and are labelled so everywhere. The Token Factory path is the same client with a different base URL, tested
  against a mock transport only.
- **No live visual judgement yet.** The NVIDIA catalog refused every image request during these runs ("content
  safety screening is temporarily unavailable"), so the visual judge has not produced a verdict and the agent ran on
  the numbered mark list without screenshots.
- The transfer study is small: 12 tasks on one form app (Flaskr), one seed each. No Memos agent episodes yet.
- Check strength 10 / 14: four checker clauses are not exercised by any fake yet.
- One SPA app so far (Memos). Other RPC styles (JSON REST, GraphQL, streaming RPC) are untested.
- Uptime through judging (to 9 Apr 2027): the Render free instances sleep when idle (~50 s cold start). The bench on
  GitHub Pages is static and does not sleep.

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
python -m playwright install chromium          # or set CHROMIUM_PATH to a Chromium binary
python -m pytest -q                            # unit tests (fast; no network, no browser)
eval "$(sh scripts/get_memos.sh)"              # Memos 26.11.3, sha256-pinned → MEMOS_BIN
python -m pytest -q -m e2e                     # browser tests: Flaskr, Memos, UI (UI tests skip if ui/dist is not built)

# Nemotron jobs (provider from the base URL; recorded fixtures make reruns free)
export SANDTWIN_LLM_BASE_URL=https://integrate.api.nvidia.com/v1/   # or https://api.tokenfactory.nebius.com/v1/ with NEBIUS_API_KEY
python -m sandtwin.synth --rec examples/flaskr/recording --out /tmp/synth --mode record
python -m sandtwin.transfer --rec examples/flaskr/recording --tasks examples/flaskr/nemotron/synth.json --out /tmp/transfer --mode record
python -m sandtwin.memos_tasks --traffic examples/memos/spa/crud_train/recording/traffic --out /tmp/memos-tasks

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
