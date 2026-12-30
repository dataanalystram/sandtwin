# Sandtwin (working name "Stand-in") — rules compliance matrix (Phase 0)

Sources fetched and read 30 Dec 2026 ~14:45 GMT (full pages, not snippets):
- Rules: https://nebiusaibuilderhackathon.devpost.com/rules (3272 participants shown)
- Overview: https://nebiusaibuilderhackathon.devpost.com/
- Resources (partner tracks, inspiration): https://nebiusaibuilderhackathon.devpost.com/resources
- Token Factory quickstart: https://docs.tokenfactory.nebius.com/ ; model page https://nebius.com/models/nvidia/Nemotron-3.5-Super-VL

Status: DONE (proven, evidence linked) · PARTIAL · TODO · NEEDS RAM · UNVERIFIED

| # | Requirement (quote / close paraphrase, source) | How Sandtwin meets it | Evidence | Status |
|---|---|---|---|---|
| R1 | Submission Period ends "Thursday, March 11, 2027 (12:00 pm Pacific Time)" (Rules §1) = 20:00 Dublin | Target submit 10 Mar | — | TODO |
| R2 | Judging Period "Friday, March 12, 2027 (1:00 pm PT) – Friday, April 9, 2027 (1:00 pm PT)" | Hosted demo must stay up until 9 Apr 2027 | uptime plan in SUBMISSION.md | TODO |
| R3 | Eligibility: Ireland in Eligible Countries; age of majority (Rules §3) | Ram, Ireland | — | DONE (Ram confirms at submit: not employee/family of Nebius/Devpost/judge) |
| R4 | "Entrants must use Nebius AI Cloud and/or Nebius Token Factory." (Rules §4) | One client (`sandtwin/llm.py`), two allowed hosts: Nebius Token Factory and NVIDIA API catalog. Roles that exist in code: task synthesis, agent, visual judge. Live so far only on the NVIDIA API catalog | `sandtwin/llm.py`, tests/test_llm.py | PARTIAL — no Token Factory call yet (no key) |
| R5 | "'Uses Nebius Token Factory' means the Project makes a runtime call to the Nebius Token Factory inference API directly, not through a third-party router or provider." | httpx POST `{NEBIUS_BASE_URL}/chat/completions`, default `https://api.tokenfactory.nebius.com/v1/` (quickstart page); no router code; test asserts URL/model/auth header | tests/test_llm.py | PARTIAL (code+test) — live UNVERIFIED |
| R6 | "If the Project uses hosted model inference, it must use Nebius Token Factory." | Only provider in code; fixture mode replays recorded TF responses and is labelled "recorded" in UI | grep test `test_no_third_party_routers` | PARTIAL |
| R7 | "If the Project uses cloud compute for its core AI workload, that workload must run on Nebius AI Cloud." / "Entrants may use other services for integrations, data, tools, and frontend hosting." | Core AI workload = TF inference. Batch agent rollouts (headless Chromium) planned on a Nebius AI Cloud CPU VM or Token Factory Sandboxes (beta) during eval; hosted demo on Cloudflare Pages + Render free (no inference there except proxying TF calls) | Discord question drafted (docs/DISCORD_QUESTION.md) | NEEDS RAM (post Discord question; credits) |
| R8 | "AI-powered software application" | Nemotron VL builds/judges the twin and runs the agent | — | DONE (design) |
| R9 | Functionality: "capable of being successfully installed and running consistently … must function as depicted in the video and/or expressed in the text description" | Every claim in SUBMISSION.md mapped to a test or live check (claims table) | docs/SUBMISSION.md | TODO |
| R10 | New & Existing: created during Submission Period (from 18 Dec 2026) | Repo created 30 Dec 2026 | https://github.com/dataanalystram/sandtwin (first commit 30 Dec) | DONE |
| R11 | Third-party SDK/API/data must be used per their terms | Demo subjects: our own apps + permissively licensed OSS run locally (licence checked per app in docs/research/demo-subjects.md); Playwright Apache-2.0; NeMo Gym Apache-2.0; fonts Fontshare (ITF Free Font Licence) | NOTICE | PARTIAL |
| R12 | Public repo with "all necessary source code, assets, and instructions … including a README with setup instructions" | README + Makefile + .env.example | — | PARTIAL |
| R13 | "OSI-approved open source license file … at the root … detectable and visible at the top of the repository page (in the About section)" | MIT LICENSE created with the repo | GitHub API `license.spdx_id = MIT` returned at creation (30 Dec) | DONE (re-check on main at submit) |
| R14 | "Provide a URL to a working demo, hosted application, or test build" | GitHub Pages bench (static UI + API JSON) + Render free: live Memos SPA twin and API | https://dataanalystram.github.io/sandtwin/ · https://sandtwin-memos-twin.onrender.com/ · https://sandtwin-api.onrender.com/api/health — e2e + Lighthouse run against the live URL in CI (615e2ab: 11/11, Lighthouse mobile 100/100/100/100); public twin shows a "Sandtwin replica" bar with a per-visitor Reset (SANDTWIN_JUDGE_BAR=1, verified live) | DONE (uptime to 9 Apr 2027 still to plan) |
| R15 | Testing: "available free of charge and without any restriction … until the Judging Period ends"; private site needs login creds | No login; public demo twins; Render free cold start mitigated (wake-up banner + static recorded results) | — | TODO |
| R16 | Text description incl. "which Nebius products were used and how" | docs/SUBMISSION.md | — | TODO |
| R17 | Required feedback questions about Nebius products | Draft notes in SUBMISSION.md | — | TODO (Ram answers on form) |
| R18 | "Select and identify any partner tools used" | NVIDIA (Nemotron 3.5 Super VL). Tavily/Composio not used (no forced integration) | — | TODO at submit |
| R19 | Video "less than three (3) minutes", "footage that shows the Project functioning, with audio explaining how the Project uses Nebius AI Cloud and/or Nebius Token Factory", public YouTube, no third-party trademarks/copyrighted music without permission | 2:50 script; no music or own; demo subjects shown are OSS/own apps (check logos) | docs/SUBMISSION.md | NEEDS RAM (record + upload) |
| R20 | English | Yes | — | DONE |
| R21 | Original work; OSS allowed if licences complied with and we "enhance and build upon" | All code new; deps permissive; NeMo Gym used as export target only | NOTICE | PARTIAL |
| R22 | No financial/preferential support from Sponsor/Administrator | Only Builder Program credits (published entrant credits) | — | DONE |
| R23 | Multiple submissions must be substantially different | Sandtwin vs Understory (EUDR) — different domains | — | DONE |
| NV1 | Best Use of NVIDIA: "meaningfully use NVIDIA Nemotron 3.5 Super VL as part of its solution" (Rules §8) | Roles LIVE (NVIDIA API catalog, $0 billed): (1) task synthesis — 12/12 proposals kept by the gates (run 2); (2) agent — twin-vs-real transfer run 1 (199 calls) and run 2 (244 calls, 12/12 same verdict, κ 1.0, 0 false passes). All agent steps text-marks only. Built + tested, NOT live: (3) visual judge — catalog refused image requests ("content safety screening unavailable"), 0/25 judged. Ledger records model requested (`nvidia/nemotron-3.5-super-vl-120b-a12b`) and model served (`private/nvidia/nemotron-3.5-super-120b-a12b`, a text model) | examples/flaskr/nemotron/{synth,transfer-run1,transfer-run2,vjudge-heldout}.json + ledgers | PARTIAL — VL (image) use UNVERIFIED; no Token Factory call |
| NV2 | "Explain where and how your project uses Nemotron 3.5 Super VL, identify the model version and hosting provider, and demonstrate its contribution in your project description, code and demo." (Resources) | README section "Where Nemotron is used" naming `nvidia/Nemotron-3.5-Super-VL` on Nebius Token Factory (BF16 per model page); UI shows the model id on every judged step | — | TODO |
| NV3 | Track: long-running agents that "plan, use tools, maintain progress and recover from failures" (optional) | Agent loop with tool calls + retry/backoff + resumable runs | — | TODO |
| IN1 | Resources "Open Intelligence": "create a dataset or evaluation … develop an agent harness … something other builders can use, inspect, evaluate, or reproduce" | Sandtwin exports NeMo Gym environments + published eval with failure gallery | — | TODO |
| IN2 | Resources "Coding and agentic engineering": "operate in a sandbox … handles failures, and verifies its results" | Verifier soundness checks (oracle/no-op/fake-success) | — | TODO |
| J1–J4 | Judging (equal weight): Technological Implementation (incl. how effectively it uses TF) · Presentation & Documentation · Potential Impact · Quality of the Idea. Tie-break order = listed order. Judging "may utilize … automated AI-driven analysis" | README states TF usage, numbers and limits plainly for machine readers | — | Phase 5 |
| S1 | Stage One pass/fail: fits theme + "reasonably applies Nebius AI Cloud and/or Nebius Token Factory" | Live TF call shown in video + logged | — | NEEDS key |
| X1 | One Overall + up to one Bonus prize | Target Overall + NVIDIA | — | info |

## Needs Ram (from this matrix)
1. Builder Program approval → Token Factory key into the Hark vault (never chat). Then live runs + recorded eval.
2. Post the Discord question (text in docs/DISCORD_QUESTION.md) and paste the answer back.
3. Record + upload the <3 min video (script in docs/SUBMISSION.md); voice must name Nebius Token Factory.
4. Devpost form: feedback questions, partner tool NVIDIA, eligibility confirmations.

## Re-check log
- Phase 0 (30 Dec 14:50 GMT): matrix created from fetched rules.
- 30 Dec 19:40 GMT: R14 hosted URLs live and tested ($0, no card). R4/R5/NV1 still PARTIAL: no live Token Factory call.
- 30 Dec 21:00 GMT: NV1/R4 rewritten to list only live roles (synthesis + agent on the NVIDIA API catalog); visual judge UNVERIFIED (images refused); still no Token Factory call. R14 re-verified on 615e2ab.
