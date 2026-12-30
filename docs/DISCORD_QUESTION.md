# Question for the Nebius Discord (#hackathon) — draft for Ram to post (not posted)

Hi! Quick eligibility check for the AI Builder Hackathon before I commit to an architecture.

My project (Sandtwin) records a short workflow on a web app the user owns, then builds a resettable "twin" of it plus a task suite so AI agents can be tested safely. All model inference — building the twin, judging screenshot fidelity, and the browser agent itself — is a direct runtime call to Nebius Token Factory (nvidia/Nemotron-3.5-Super-VL, OpenAI-compatible endpoint, no router).

The non-model parts are light: a FastAPI service that serves the twins and checks database state, plus headless Chromium that executes the agent's clicks during evaluation runs.

1. Does Token Factory inference as the core AI workload satisfy "core AI workload on Nebius", with the light API hosted elsewhere (Render free / Cloudflare Pages)?
2. Or should the evaluation rollouts (headless Chromium driven by Nemotron) run on a Nebius AI Cloud CPU VM, or on Token Factory Sandboxes (beta)? If Sandboxes is preferred, could I get beta access for the hackathon?
3. Is extra Token Factory credit available for a published evaluation (~30 apps×tasks×3 seeds of screenshot-based agent runs; I estimate ~$15–25 with a hard spend cap in code)?

Thanks!
