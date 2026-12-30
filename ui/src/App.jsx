import { useEffect, useRef, useState } from 'react'
import gsap from 'gsap'

// Static hosting (GitHub Pages) serves the same answers as files: /api/x → api/x.json, relative to the page.
const STATIC = import.meta.env.VITE_STATIC === '1'
const get = (p) => fetch(STATIC ? `${p.slice(1)}.json` : p).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${p}: HTTP ${r.status}`))))
const opt = (p) => get(p).catch(() => null) // results that may not exist yet render as "not run", never as an error
const media = (name, file) => `media/${name}/${file}`
const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
const pad = (i) => String(i).padStart(3, '0')
const usd = (v) => `$${(v || 0).toFixed(4)}`

function Reading({ value, of, label, source }) {
  return (
    <div className="reading-block">
      <div className="reading">{value} <span className="den">/ {of}</span></div>
      <div className="label">{label}</div>
      {source && <div className="source mono">{source}</div>}
    </div>
  )
}

function Scale({ v, threshold = 0.95, name }) {
  const ref = useRef(null)
  const x = Math.max(0, Math.min(1, v))
  useEffect(() => {
    // transform only (no layout per frame); reduced motion: the measured value is rendered directly, nothing animates
    if (!ref.current || reduced()) return
    gsap.from(ref.current, { scaleX: 0, duration: 0.4, ease: 'power2.out' })
  }, [v])
  const pass = v >= threshold
  return (
    <div className="scale" role="img" aria-label={`${name} ${v.toFixed(3)}, threshold ${threshold}, ${pass ? 'pass' : 'fail'}`}>
      <div className={`fill ${pass ? 'ok' : 'bad'}`} ref={ref} style={{ transform: `scaleX(${x})` }} />
      <div className="threshold" style={{ left: `${threshold * 100}%` }} />
    </div>
  )
}

function Rows({ steps }) {
  return steps.map((s) => (
    <tr key={s.index} className={s.passed ? '' : 'miss'}>
      <td className="mono">{s.index}</td>
      <td className="mono">{s.action}</td>
      <td className="mono route">{s.orig_route} → {s.twin_route}</td>
      <td><Scale v={s.ssim} name="SSIM" /><span className="mono small">{s.ssim.toFixed(3)}</span></td>
      <td><Scale v={s.text_sim} name="text similarity" /><span className="mono small">{s.text_sim.toFixed(3)}</span></td>
      <td className={`stamp ${s.passed ? 'pass' : 'fail'}`}>{s.passed ? 'pass' : 'miss'}</td>
    </tr>
  ))
}

// Passing steps are collapsed into one line; misses stay visible. Every row is still in the table (expand to see).
function StepTable({ report, id }) {
  const misses = report.steps.filter((s) => !s.passed)
  const passN = report.steps.length - misses.length
  return (
    <div className="steps-wrap">
      {misses.length > 0 && (
        <table className="steps misses">
          <caption className="sr">Steps that did not reproduce</caption>
          <thead><tr><th>#</th><th>action</th><th className="route">route (real → twin)</th><th>SSIM</th><th>text</th><th>verdict</th></tr></thead>
          <tbody><Rows steps={misses} /></tbody>
        </table>
      )}
      <details>
        <summary><span className="mono">{passN} of {report.steps.length}</span> steps pass on every signal{misses.length ? '' : ' (no misses)'} · show all steps</summary>
        <table className="steps" id={id}>
          <caption className="sr">Per-step fidelity</caption>
          <thead><tr><th>#</th><th>action</th><th className="route">route (real → twin)</th><th>SSIM</th><th>text</th><th>verdict</th></tr></thead>
          <tbody><Rows steps={report.steps} /></tbody>
        </table>
      </details>
    </div>
  )
}

function Composite({ name, step, caption }) {
  return (
    <figure className="composite">
      <img src={media(name, `step-${pad(step)}.jpg`)} width="1500" height="320" loading="lazy" alt={`Step ${step}: real app, Sandtwin twin, and the pixels that differ, side by side`} />
      <figcaption className="small">{caption}</figcaption>
    </figure>
  )
}

function Strip({ run, side, ep, label, last = 4 }) {
  const n = ep.steps.length
  const from = Math.max(0, n - last)
  return (
    <div className="strip">
      <div className="strip-head small">{label} · {n} steps · agent said <b>{ep.claimed_done ? '“done”' : 'nothing (gave up / ran out)'}</b></div>
      <ol className="frames">
        {ep.steps.slice(from).map((s) => (
          <li key={s.index}>
            <img src={media(run, `${side}/${ep.task_id}/${pad(s.index)}.jpg`)} width="480" height="210" loading="lazy"
              alt={`${label} step ${s.index} at ${s.url}`} />
            <span className="mono small">{s.index} · {s.action.action}{s.action.mark !== undefined && s.action.action !== 'done' ? ` [${s.action.mark}]` : ''}</span>
          </li>
        ))}
      </ol>
      <div className={`small ${ep.verified ? 'okt' : 'badt'}`}>verifier: {ep.verified ? 'state changed as asked' : ep.reason}</div>
    </div>
  )
}

function Hero({ run, row, dialogs }) {
  return (
    <section className="hero" aria-labelledby="h-hero">
      <h2 id="h-hero" className="sr">The false pass, caught</h2>
      <div className="hero-copy">
        <p className="kicker mono">FALSE PASS · real app · live Nemotron agent</p>
        <p className="hero-line">The agent said <b>“done”</b>. The database says it didn&apos;t happen.</p>
        <p className="note">Task: <span className="mono">{row.instruction}</span></p>
        <div className="stamp-big">FALSE PASS CAUGHT</div>
        <p className="small mono">{row.real.reason}</p>
        {String(dialogs || '').startsWith('dismiss') && <p className="small note">Why: the app asked “Are you sure?” and the browser dialog was dismissed (harness setting), so nothing was deleted. The agent never looked at the list again before saying done.</p>}
      </div>
      <Strip run={run} side="real" ep={row.real} label="Nemotron on the real Flaskr app" last={3} />
    </section>
  )
}

function Ledger({ synth, synth1, transfer, vjudge }) {
  const rows = [
    synth && { job: 'Write tasks + verifier specs from the recording', gate: `${synth.kept} / ${synth.proposed} kept (consistency + 3-way soundness)`, calls: synth.calls.length,
      tokens: synth.tokens, cost: synth.cost_usd_tf_list_price, provider: synth.provider, model: (synth.model_served || []).join(', '),
      note: synth1 ? `first prompt: ${synth1.kept} / ${synth1.proposed} kept — the gate rejected every proposal (unquoted values, missing target)` : '' },
    transfer && { job: 'Drive the app as an agent (numbered marks)', gate: `${transfer.summary.tasks * 2} episodes scored by the state verifier, not the agent`,
      calls: transfer.summary.calls, tokens: transfer.summary.tokens, cost: transfer.summary.cost_usd_tf_list_price, provider: transfer.summary.providers.join(', '),
      model: transfer.summary.models_served.join(', '), note: `modality: ${transfer.summary.modalities.join(', ')}` },
    { job: 'Judge Original | Twin | Diff composites (VL)', gate: vjudge && vjudge.judged ? `${vjudge.agreement} agree with the deterministic verdict` : 'not run: the provider refused image requests',
      calls: vjudge ? vjudge.judged : 0, tokens: 0, cost: 0, provider: vjudge ? vjudge.provider : '—', model: vjudge ? vjudge.model_requested : '—',
      note: vjudge && vjudge.vision_unavailable ? `UNVERIFIED: ${vjudge.vision_unavailable}` : 'UNVERIFIED' },
  ].filter(Boolean)
  return (
    <section aria-labelledby="h-ai">
      <h2 id="h-ai">Nemotron in the loop · the model proposes, the gate decides</h2>
      <p className="note">Calls run on the provider named per row. Today that is the NVIDIA API catalog (integrate.api.nvidia.com); the same client
        switches to Nebius Token Factory with one setting. A Token Factory runtime call is not yet verified. Cost is shown at Token Factory list price.</p>
      <div className="ledger">
        {rows.map((r) => (
          <article key={r.job} className="ledger-row">
            <h3>{r.job}</h3>
            <div className="mono gate">{r.gate}</div>
            <dl className="small">
              <div><dt>calls</dt><dd className="mono">{r.calls}</dd></div>
              <div><dt>tokens</dt><dd className="mono">{r.tokens}</dd></div>
              <div><dt>cost (TF list)</dt><dd className="mono">{usd(r.cost)}</dd></div>
              <div><dt>provider</dt><dd className="mono">{r.provider}</dd></div>
              <div><dt>model served</dt><dd className="mono">{r.model}</dd></div>
            </dl>
            {r.note && <p className="small note">{r.note}</p>}
          </article>
        ))}
      </div>
    </section>
  )
}

function Transfer({ t, t1, run, run1, src }) {
  const s = t.summary
  const dis = t.rows.filter((r) => r.twin && r.real && (r.twin.verified !== r.real.verified || r.twin.false_pass !== r.real.false_pass))
  const show = dis[0] || (t1 && t1.rows.find((r) => r.twin && r.real && r.twin.false_pass !== r.real.false_pass))
  const showRun = dis[0] ? run : run1
  return (
    <section aria-labelledby="h-transfer">
      <h2 id="h-transfer">Twin vs real · does rehearsal predict the real app?</h2>
      <p className="note">The same Nemotron agent ran the same {s.tasks} tasks on the twin and on the real Flaskr app; one verifier scored both.</p>
      <div className="readings">
        <Reading value={s.outcome_agreement.split('/')[0]} of={s.outcome_agreement.split('/')[1]} label={`same verdict on twin and real (Cohen's κ ${s.cohens_kappa ?? 'n/a'})`} source={src} />
        <Reading value={s.false_pass.agree.split('/')[0]} of={s.false_pass.agree.split('/')[1]} label="same false-pass behaviour" source={src} />
        {t1 && <Reading value={t1.summary.false_pass.agree.split('/')[0]} of={t1.summary.false_pass.agree.split('/')[1]} label="first run: same false-pass behaviour (twin dropped the Delete confirm dialog)" source="examples/flaskr/nemotron/transfer-run1/transfer.json" />}
      </div>
      <table className="matrix">
        <caption className="sr">Agreement table</caption>
        <thead><tr><th></th><th>real: pass</th><th>real: fail</th></tr></thead>
        <tbody>
          <tr><th>twin: pass</th><td className="mono">{s.table.both_pass}</td><td className="mono">{s.table.twin_only}</td></tr>
          <tr><th>twin: fail</th><td className="mono">{s.table.real_only}</td><td className="mono">{s.table.both_fail}</td></tr>
        </tbody>
      </table>
      {show && (
        <div className="pair">
          <p className="note">{dis[0] ? 'A disagreement in this run:' : 'The disagreement that found a twin bug (first run):'} <span className="mono">{show.instruction}</span></p>
          <div className="pair-grid">
            <Strip run={showRun} side="twin" ep={show.twin} label="twin" />
            <Strip run={showRun} side="real" ep={show.real} label="real app" />
          </div>
        </div>
      )}
    </section>
  )
}

function MemosTasks({ mt }) {
  const label = { oracle: 'correct run', noop: 'no-op', ui_only: 'fake: typed, never saved', near_miss: 'fake: near miss', wrong_target: 'fake: wrong memo',
    duplicate: 'fake: saved twice', collateral: 'fake: right + collateral damage', stale: 'fake: already there' }
  return (
    <ul className="tasks">
      {mt.tasks.map((t) => (
        <li key={t.task.id} className="task">
          <div><div className="mono">{t.task.id}</div><div className="small note">check strength {t.check_strength.killed} / {t.check_strength.mutants}</div></div>
          <div className="stamps">
            {t.episodes.map((e) => {
              const good = (e.actor === 'oracle') === e.passed
              return <span key={e.actor} className={`chip ${good ? 'pass' : 'fail'}`} title={e.reason}>{label[e.actor] || e.actor}: {e.passed ? 'passes' : 'fails'}</span>
            })}
          </div>
        </li>
      ))}
    </ul>
  )
}

function Tasks({ suite }) {
  const label = { oracle: 'correct run', noop: 'no-op', ui_only: 'fake: UI only', stale: 'fake: stale row', near_miss: 'fake: near miss', wrong_target: 'fake: wrong record' }
  return (
    <ul className="tasks">
      {suite.checks.map((c) => (
        <li key={c.task_id} className="task">
          <div className="mono">{c.task_id}</div>
          <div className="stamps">
            {c.episodes.map((e) => {
              const good = (e.actor === 'oracle') === e.passed
              return <span key={e.actor} className={`chip ${good ? 'pass' : 'fail'}`} title={e.reason}>{label[e.actor] || e.actor}: {e.passed ? 'passes' : 'fails'}</span>
            })}
          </div>
        </li>
      ))}
    </ul>
  )
}

const Top = () => (
  <header className="top">
    <h1>Sandtwin</h1>
    <p className="lede">Record a workflow on a web app you own. Get a resettable twin and tasks whose verifiers read backend state, so an agent can rehearse
      safely and a false “done” gets caught. Every number below is measured, with its file.</p>
  </header>
)

export default function App() {
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    Promise.all([get('/api/subjects'), get('/api/fidelity/flaskr/held_out'), get('/api/tasks/flaskr'), get('/api/episodes/flaskr'),
      get('/api/fidelity/memos/held_out'), opt('/api/fidelity/memos/crud_held_out'), opt('/api/results/flaskr/synth'), opt('/api/results/flaskr/synth_run1'),
      opt('/api/results/flaskr/transfer'), opt('/api/results/flaskr/transfer_run1'), opt('/api/results/flaskr/vjudge'), opt('/api/results/memos/memos_tasks')])
      .then(([subjects, held, suite, eps, memosHeld, crud, synth, synth1, transfer, transfer1, vjudge, mt]) =>
        setD({ subjects, held, suite, eps, memosHeld, crud, synth, synth1, transfer, transfer1, vjudge, mt }))
      .catch((e) => setErr(String(e)))
  }, [])
  if (err) return <main className="wrap"><Top /><p role="alert">Could not load results: {err}</p></main>
  if (!d) return <main className="wrap"><Top /><p>Loading measured results…</p></main>
  const fl = d.subjects.find((s) => s.subject === 'flaskr')
  const me = d.subjects.find((s) => s.subject === 'memos')
  const t = d.transfer || d.transfer1
  const run = d.transfer ? 'transfer-run2' : 'transfer-run1'
  // the hero is a real-app false pass from the newest run that has one
  const fpIn = (x) => x && x.rows.find((r) => r.real && r.real.false_pass)
  const fpSrc = fpIn(d.transfer) ? d.transfer : d.transfer1
  const fpRow = fpIn(fpSrc)
  const fpRun = fpSrc === d.transfer ? run : 'transfer-run1'
  const miss = d.held.steps.find((s) => !s.passed)
  return (
    <main className="wrap">
      <Top />
      {fpRow && <Hero run={fpRun} row={fpRow} dialogs={fpSrc.dialogs} />}
      {(d.synth || t) && <Ledger synth={d.synth} synth1={d.synth1} transfer={t} vjudge={d.vjudge} />}
      {d.transfer && <Transfer t={d.transfer} t1={d.transfer1} run="transfer-run2" run1="transfer-run1" src="examples/flaskr/nemotron/transfer-run2/transfer.json" />}
      {!d.transfer && d.transfer1 && <Transfer t={d.transfer1} t1={null} run="transfer-run1" run1="transfer-run1" src="examples/flaskr/nemotron/transfer-run1/transfer.json" />}
      <section aria-labelledby="h-bench" className="bench">
        <h2 id="h-bench">Fidelity · Flaskr (server-rendered forms)</h2>
        {miss && <Composite name="flaskr-heldout" step={24} caption="Held-out step 24, the one miss: the real app shows the anonymous post list; the twin never saw that page while recording, so it shows the login form." />}
        <div className="readings">
          <Reading value={fl.held_out.passed} of={fl.held_out.steps} label="steps reproduce on the twin (held-out workflow)" source={fl.sources.held_out} />
          <Reading value={fl.in_sample.passed} of={fl.in_sample.steps} label="steps reproduce (in-sample)" source={fl.sources.in_sample} />
          <Reading value={fl.tasks.sound} of={fl.tasks.sound + fl.tasks.rejected} label="generated tasks passed the soundness gate" source={fl.sources.tasks} />
        </div>
        <StepTable report={d.held} id="t-flaskr" />
      </section>
      {me && me.held_out && (
        <section aria-labelledby="h-spa" className="bench">
          <h2 id="h-spa">Fidelity · Memos (single-page app, binary protobuf RPC)</h2>
          <p className="note">The twin serves Memos&apos; own recorded frontend and answers its RPC calls from recorded traffic, with no .proto files. The signals that matter here
            are route, backend state and coverage gaps; pixels and text match by construction because the frontend is the app&apos;s own.</p>
          {d.crud && (
            <div className="crud">
              <h3>Edit, delete and search (held-out)</h3>
              <div className="readings">
                <Reading value={d.crud.summary.all_pass} of={d.crud.summary.steps} label="steps reproduce: other user, four memos, edit, delete, search, reload" source={me.sources.crud_held_out} />
                {me.crud_before_filter && <Reading value={me.crud_before_filter.passed} of={me.crud_before_filter.steps} label="before the twin learned the search filter (miss: search)" source={me.sources.crud_before_filter} />}
              </div>
              <p className="note">RPC calls the twin could not answer: <span className="mono">{d.crud.summary.coverage_gaps.length}</span>. Backend state after the run: the memos the user kept, read from the twin.</p>
              <div className="composites">
                <Composite name="memos-crud" step={17} caption="Edit saved (real | twin | diff)" />
                <Composite name="memos-crud" step={20} caption="Delete confirmed" />
                <Composite name="memos-crud" step={23} caption="Search for a word the twin never saw" />
              </div>
            </div>
          )}
          <div className="readings">
            <Reading value={me.held_out.passed} of={me.held_out.steps} label="steps reproduce on the SPA twin (held-out workflow)" source={me.sources.held_out} />
            <Reading value={me.ablation_replay_only.passed} of={me.ablation_replay_only.steps} label="ablation: replay recorded responses only (held-out)" source={me.sources.ablation_replay_only} />
            <Reading value={me.form_twin.passed} of={me.form_twin.steps} label="before: the form-app twin on this SPA" source={me.sources.form_twin} />
            <Reading value={me.in_sample.passed} of={me.in_sample.steps} label="steps reproduce (in-sample)" source={me.sources.in_sample} />
            {me.deployed && <Reading value={me.deployed.passed} of={me.deployed.steps} label="the public twin, scored over the internet (held-out)" source={me.sources.deployed} />}
          </div>
          <StepTable report={d.memosHeld} id="t-memos" />
        </section>
      )}
      <section aria-labelledby="h-live" className="live">
        <h2 id="h-live">Try the live twin</h2>
        <div className="live-card">
          <p><b>What it is:</b> a Sandtwin replica of Memos (MIT), built from one recorded session. Nothing you do reaches a real Memos server.</p>
          <p><b>Your data:</b> you get a private session (a cookie); other visitors never see it, and it is dropped after 6 hours. Use made-up text.</p>
          <p><b>Reset:</b> the bar at the top of the twin has a Reset button that wipes only your session.</p>
          <p><b>Try:</b> sign up with any name, write a memo, edit it, delete it, search. The free instance can take about 50 s to wake.</p>
          <a className="button" href="https://sandtwin-memos-twin.onrender.com/">Open the twin</a>
        </div>
      </section>
      {d.mt && (
        <section aria-labelledby="h-mtasks">
          <h2 id="h-mtasks">Tasks · Memos twin, with checker strength</h2>
          <p className="note">Each task ships only if the correct run passes and every fake fails. Check strength (mutation testing, after Screen2Bench): drop or weaken one checker
            clause at a time; a mutant is killed if some episode is then misjudged. Survivors name clauses no fake exercises yet.</p>
          <div className="readings">
            <Reading value={d.mt.summary.sound} of={d.mt.summary.tasks} label={`tasks sound (${d.mt.summary.episodes} browser episodes)`} source="examples/memos/spa/tasks/memos_tasks.json" />
            <Reading value={d.mt.summary.killed} of={d.mt.summary.mutants} label="checker mutants killed" source="examples/memos/spa/tasks/memos_tasks.json" />
          </div>
          <MemosTasks mt={d.mt} />
        </section>
      )}
      <section aria-labelledby="h-tasks">
        <h2 id="h-tasks">Tasks · Flaskr, three-way soundness checks</h2>
        <Tasks suite={d.suite} />
        <p className="note small">The earlier harness demo (examples/flaskr/agent) used scripted placeholder responses; the Nemotron runs above replace it.</p>
      </section>
      <footer className="foot small">Model: NVIDIA Nemotron 3.5 Super VL (requested id nvidia/nemotron-3.5-super-vl-120b-a12b on the NVIDIA API catalog; nvidia/Nemotron-3.5-Super-VL on Nebius Token Factory, runtime call not yet verified). MIT licence. Memos and Flask are third-party MIT/BSD projects used as test subjects.</footer>
    </main>
  )
}
