# Sandtwin — DESIGN.md ("calibration bench")

Status: Phase 2 spec. Every rule here is checkable; the checks are listed in §8 and become Playwright/axe tests.

## 1. Direction in one line
Sandtwin looks like a **calibration bench**: a graphite workbench where an original app and its twin sit side by side
under instruments, and every reading (fidelity per step, verifier verdicts, cost) is a measured number with its unit,
never a mood. The product's promise is "measured, not claimed", so the interface must read like test equipment, not a
marketing site.

## 2. What we take from where (inspiration only)
References were browsed on vibrant.design. Its licence page (fetched 30 Dec 2026, https://vibrant.design/licence) says:
"Work shown on Vibrant belongs to the original creators. We share it for inspiration only." So: **no assets, layouts,
code, screenshots or copy from any referenced work enter the repo.** We take ideas at the level of principle:

| Idea (principle, not copy) | How Sandtwin uses it |
|---|---|
| Instrument panels: dense numeric readouts, hairline rules, tick scales | Fidelity bars drawn as tick scales with the 0.95 threshold as a marked line |
| Editorial grid with big plain numerals | One hero number per screen (e.g. "24 / 25 steps"), always a fraction, never a bare % |
| Split-view "before / after" comparison | Original \| Twin \| Diff triptych, the same composite the model judges |
| Filmstrips / contact sheets | Episode runs as strips of step thumbnails with verdict stamps |

## 3. Tokens
Colours are the same values the fidelity composite already uses (sandtwin/fidelity.py), so screen and model input match.

| Token | Value | Use |
|---|---|---|
| `--bench` | `#121211` | page background (graphite) |
| `--panel` | `#1C1C1A` | cards / instrument faces |
| `--paper` | `#EFEDE6` | primary text on bench; light readout panels |
| `--rule` | `#3A3A36` | hairlines, ticks |
| `--muted` | `#9A978C` | secondary text (contrast ≥ 4.5:1 on `--bench`, checked in §8) |
| `--signal` | `#E8431A` | the ONE accent: failures, false-pass catches, the threshold line (borders/fills only: 4.27:1 on `--panel` is below 4.5:1 for text) |
| `--signal-ink` | `#EE5A35` | the same accent for TEXT (≥ 4.9:1 on bench, panel and the missed-row tint; found by axe, 30 Dec) |
| `--pass` | `#7FB069` | passed readings (never the only signal: always paired with text "pass") |

Type (all free licences, self-hosted, no Google Fonts CDN): **General Sans** (Fontshare, ITF Free Font Licence) for
UI and headings; **JetBrains Mono** (SIL OFL 1.1) for every number, route, selector and verifier code. Scale 12/14/16/20/28/44 px.
Spacing 4-px base (4, 8, 12, 16, 24, 32, 48). Radius 2 px (instruments, not bubbles). No shadows; depth via rules.

## 4. Motion (GSAP)
GSAP under its Standard "No Charge" License (fetched 30 Dec 2026, https://gsap.com/standard-license): permitted on "any
website, web application", commercial use allowed; prohibited only in no-code visual animation builders competing with
Webflow (Sandtwin is not one). GSAP is NOT OSI-licensed: it is a dependency under its own terms, listed in NOTICE; our
code stays MIT.
Rules: motion only reports state changes (a needle settling on a measured value, a verdict stamp landing, a filmstrip
advancing). Max 400 ms per transition, ease `power2.out`. No looping decoration, no parallax, no scroll-jacking.
`prefers-reduced-motion: reduce` → all GSAP timelines jump to their end state (test in §8).

## 5. Screens
1. **Record** — URL of an app you own + permission checkbox (required), workflow steps timeline, redaction counts.
2. **Bench** (the aha) — per-step triptych Original | Twin | Diff, tick-scale bars for replay / SSIM / text, Nemotron
   verdict text when a key is present, else the label "recorded response". Hero: "N / M steps reproduce".
3. **Tasks** — generated tasks with their three soundness checks (correct run passes, no-op fails, fake-success fails) shown as three stamps.
4. **Runs** — filmstrips per episode; FALSE PASS catches in `--signal` with the verifier's reason in mono.
5. **Export** — NeMo Gym folder tree + `gym env validate` output pasted verbatim.

## 6. Data honesty rules (visible in UI)
- Every number shows its denominator and source file (e.g. "24 / 25 · examples/flaskr/heldout/fidelity-replay.json").
- Held-out vs in-sample is labelled on every fidelity reading.
- Anything produced from recorded model responses is labelled "recorded response", never presented as live.
- Model id `nvidia/Nemotron-3.5-Super-VL` and provider "Nebius Token Factory" shown on every model-produced verdict.

## 7. Anti-slop list (banned)
Purple/blue gradients; glassmorphism; emoji in UI; stock 3D blobs; "AI sparkles" icons; bare percentages without
denominators; fake testimonials or logos; lorem ipsum; animated counters that count up to a number; dark patterns;
any number not traceable to a file or a test.

## 8. Checks (become tests in step 7)
- D1 axe-core: 0 serious/critical violations on all 5 screens.
- D2 Contrast: `--paper` and `--muted` on `--bench` ≥ 4.5:1 (computed in a unit test from the token file).
- D3 Reduced motion: with `prefers-reduced-motion`, no element has a running GSAP tween after 50 ms.
- D4 No external font/CDN requests (Playwright request log contains only same-origin + API host).
- D5 Every element with class `reading` contains a "/" denominator or a unit.
- D6 Lighthouse perf / a11y / best-practices ≥ 90 on the deployed URL (Phase 4).
