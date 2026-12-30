# Facts register (Phase 1) — every number/claim used in product, README, video or Devpost text
Rule: primary source fetched and read, or a live test in this repo. Unverified items are marked UNVERIFIED.

## Nebius Token Factory / model
| # | Fact | Source / evidence | Verified |
|---|---|---|---|
| F1 | Base URL `https://api.tokenfactory.nebius.com/v1/`, OpenAI-compatible, `Authorization: Bearer $NEBIUS_API_KEY` | https://docs.tokenfactory.nebius.com/ (quickstart code, fetched 30 Dec 2026) | docs ✓ · live UNVERIFIED (no key) |
| F2 | Model `nvidia/Nemotron-3.5-Super-VL`, BF16, 121B params, 1M ctx, input text/image/video, tool calling, structured output, reasoning, Responses API, streaming | https://nebius.com/models/nvidia/Nemotron-3.5-Super-VL (fetched 30 Dec 2026) | docs ✓ · model id live UNVERIFIED |
| F3 | Public endpoint price: $0.30 / 1M input, $0.06 / 1M cached, $0.90 / 1M output; base flavor 282.4 tok/s | same page | ✓ (used in `sandtwin/ledger.py`) |
| F4 | Images passed as `image_url` (URL or base64 data URL) in chat content | https://docs.tokenfactory.nebius.com/api-reference/examples/vision-capabilities.md | ✓ |
| F5 | NVIDIA's reference vLLM serve uses `--limit-mm-per-prompt '{"video": 1, "image": 1}'`; card: "each request can contain one image and one video" | HF model card (https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16, fetched 30 Dec 2026) | card ✓ · Token Factory's own limit UNVERIFIED → design sends ONE composite image per request |
| F6 | Image tokens: patch 16 px, pixel-shuffle factor 2, per-image budget 1024–13312 patches → tokens = w·h patches / 4 (256–3328); 1280×800 → 80×50 patches → **1000 tokens** (≈ $0.0003) | `preprocessor_config.json` + `image_processing_nemotron_h_omni.py` in the same HF repo; re-implemented in `sandtwin/vision_tokens.py` with tests | ✓ from code · live usage UNVERIFIED |
| F7 | Dynamic rate limits; 429 = rate limit, 529 = endpoint busy → retry with backoff + jitter | https://docs.tokenfactory.nebius.com/ai-models-inference/rate-limits.md | ✓ |
| F8 | Token Factory Sandboxes (Beta, request access) for isolated agent execution | https://docs.tokenfactory.nebius.com/sandboxes/overview.md | ✓ (rollout option; access NEEDS RAM) |

## NeMo Gym
| F9 | Contribution path `gym env init --environment NAME --profile custom-gym-verifier` → `gym env validate` → `gym env test` (verifier fixture: full-reward, zero-reward, malformed) | https://docs.nvidia.com/nemo/gym/contribute/environments/new-environment | ✓ |
| F10 | Hello world run locally: NVIDIA-NeMo/Gym @ 6f9c92c, Python 3.13.18 (uv): `gym env init` → 15 files; `gym env validate` ✓; `gym env test` → "✓ Verifier: standin_hello (standin_hello) 3 cases passed." | live run 30 Dec 2026 ~14:45 GMT | ✓ |
| F11 | Gym ships `resources_servers/cuagym`: mock web apps with per-episode `?sid=` isolation and `/seed_session`, `/step`, `/verify` (CUA-Gym-Hub, xlang-ai, 87★, licence NOASSERTION) | Gym repo README; https://api.github.com/repos/xlang-ai/CUA-Gym-Hub | ✓ (our export follows the same sid + seed/verify shape) |

## Playwright capture
| F12 | Tracing (`screenshots=True, snapshots=True`) works with sandbox Chromium 156: 20-step Flaskr workflow → 867 KB trace in 15.6 s | live run 30 Dec 2026 | ✓ (local debug only: traces are unredacted) |
| F13 | `record_har_path` works (5 entries for a login) **and stores the typed password in clear text** | live run 30 Dec 2026 | ✓ → Sandtwin never persists raw HAR; it stores its own redacted per-step network log |

## Competitors / market
| F14 | Vibrant Labs Cloning Bench (19 Mar 2026): DOM-compiling clone reached SSIM 0.87–0.91 with "zero interactivity"; interactive clones 0.58–0.76; "structural fidelity to a DOM snapshot and functional interactivity are partially competing objectives" | https://vibrantlabs.com/research/cloning-bench (fetched 30 Dec 2026) | ✓ |
| F15 | Plato Web Clone Bench v1 (5 Oct 2026): 9 apps, 8 h limit; best full score 65.8% (Claude Fable 5.2 max) at $1,585.74 and 6h 39m per run; shipping the reference's HTML/bundles is disqualified (someone else's work) | https://plato.so/research/web-clone-bench (fetched 30 Dec 2026) | ✓ — Sandtwin is only for apps you own, so compiling your own DOM is legitimate |
| F16 | Epoch AI: website replicas ~$20k; reward-hacking robustness top criterion; "what everyone does is vibe code a buggy website" | https://epoch.ai/gradient-updates/state-of-rl-envs (via nebius-idea-v3.md) | ✓ (idea worker) |

## Demo subjects
| F17 | Flaskr BSD-3-Clause, vendored unmodified from pallets/flask@49943b5 | https://api.github.com/repos/pallets/flask | ✓ |
| F18 | Memos MIT, 65,383★, release 26.11.3 has `memos_26.11.3_linux_arm64.tar.gz` | https://api.github.com/repos/usememos/memos(/releases/latest) | ✓ |
