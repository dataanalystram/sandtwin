import { useEffect, useRef, useState } from 'react'
import gsap from 'gsap'

// Static hosting (GitHub Pages) serves the same answers as files: /api/x → api/x.json, relative to the page.
const STATIC = import.meta.env.VITE_STATIC === '1'
const get = (p) => fetch(STATIC ? `${p.slice(1)}.json` : p).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${p}: HTTP ${r.status}`))))
const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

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

function StepTable({ report }) {
  return (
    <table className="steps">
      <caption className="sr">Per-step fidelity</caption>
      <thead><tr><th>#</th><th>action</th><th>route (orig → twin)</th><th>SSIM</th><th>text</th><th>verdict</th></tr></thead>
      <tbody>
        {report.steps.map((s) => (
          <tr key={s.index} className={s.passed ? '' : 'miss'}>
            <td className="mono">{s.index}</td>
            <td className="mono">{s.action}</td>
            <td className="mono">{s.orig_route} → {s.twin_route}</td>
            <td><Scale v={s.ssim} name="SSIM" /><span className="mono small">{s.ssim.toFixed(3)}</span></td>
            <td><Scale v={s.text_sim} name="text similarity" /><span className="mono small">{s.text_sim.toFixed(3)}</span></td>
            <td className={`stamp ${s.passed ? 'pass' : 'fail'}`}>{s.passed ? 'pass' : 'miss'}</td>
          </tr>
        ))}
      </tbody>
    </table>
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

function Episodes({ eps }) {
  return (
    <div className="eps">
      {eps.map((e) => (
        <article key={e.task_id} className={`ep ${e.false_pass ? 'falsepass' : ''}`}>
          <header className="mono">{e.task_id} · {e.steps.length} steps</header>
          <p>Agent said: <b>{e.claimed_done ? '“done”' : 'gave up'}</b></p>
          <p>Verifier: <b className={e.verified ? 'okt' : 'badt'}>{e.verified ? 'state changed as asked' : 'not done'}</b></p>
          <p className="mono small">{e.reason}</p>
          {e.false_pass && <div className="stamp-big">FALSE PASS CAUGHT</div>}
          <footer className="small">responses: {[...new Set(e.steps.map((s) => s.source))].join(', ')}</footer>
        </article>
      ))}
    </div>
  )
}

const Top = () => (
  <header className="top">
    <h1>Sandtwin</h1>
    <p className="lede">A safe double of your web app for AI agents to rehearse on. Every number below is measured, with its file.</p>
  </header>
)

export default function App() {
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    Promise.all([get('/api/subjects'), get('/api/fidelity/flaskr/held_out'), get('/api/tasks/flaskr'), get('/api/episodes/flaskr'),
      get('/api/fidelity/memos/held_out')])
      .then(([subjects, held, suite, eps, memosHeld]) => setD({ subjects, held, suite, eps, memosHeld }))
      .catch((e) => setErr(String(e)))
  }, [])
  if (err) return <main className="wrap"><Top /><p role="alert">Could not load results: {err}</p></main>
  if (!d) return <main className="wrap"><Top /><p>Loading measured results…</p></main>
  const fl = d.subjects.find((s) => s.subject === 'flaskr')
  const me = d.subjects.find((s) => s.subject === 'memos')
  return (
    <main className="wrap">
      <Top />
      <section aria-labelledby="h-bench" className="bench">
        <h2 id="h-bench">Bench · Flaskr</h2>
        <div className="readings">
          <Reading value={fl.held_out.passed} of={fl.held_out.steps} label="steps reproduce on the twin (held-out workflow)" source={fl.sources.held_out} />
          <Reading value={fl.in_sample.passed} of={fl.in_sample.steps} label="steps reproduce (in-sample)" source={fl.sources.in_sample} />
          <Reading value={fl.tasks.sound} of={fl.tasks.sound + fl.tasks.rejected} label="generated tasks passed the soundness gate" source={fl.sources.tasks} />
        </div>
        <StepTable report={d.held} />
      </section>
      {me && me.held_out && (
        <section aria-labelledby="h-spa" className="bench">
          <h2 id="h-spa">Bench · Memos (single-page app, binary protobuf RPC)</h2>
          <p className="note">The twin serves Memos&apos; own recorded frontend and answers its RPC calls from recorded traffic. Held-out: built from one workflow, scored on another user, other memos and a reload, against the real app in the same browser.</p>
          <div className="readings">
            <Reading value={me.held_out.passed} of={me.held_out.steps} label="steps reproduce on the SPA twin (held-out workflow)" source={me.sources.held_out} />
            <Reading value={me.ablation_replay_only.passed} of={me.ablation_replay_only.steps} label="ablation: replay recorded responses only (held-out)" source={me.sources.ablation_replay_only} />
            <Reading value={me.form_twin.passed} of={me.form_twin.steps} label="before: the form-app twin on this SPA" source={me.sources.form_twin} />
            <Reading value={me.in_sample.passed} of={me.in_sample.steps} label="steps reproduce (in-sample)" source={me.sources.in_sample} />
            {me.deployed && <Reading value={me.deployed.passed} of={me.deployed.steps} label="the public twin, scored over the internet (held-out)" source={me.sources.deployed} />}
          </div>
          <p className="note">Try the twin yourself (your own private session; free instance, first load can take ~50 s): <a className="link" href="https://sandtwin-memos-twin.onrender.com/">sandtwin-memos-twin.onrender.com</a></p>
          <StepTable report={d.memosHeld} />
        </section>
      )}
      <section aria-labelledby="h-tasks">
        <h2 id="h-tasks">Tasks · three-way soundness checks</h2>
        <Tasks suite={d.suite} />
      </section>
      <section aria-labelledby="h-runs">
        <h2 id="h-runs">Runs · the verifier decides, not the agent</h2>
        <p className="note">These episodes use scripted placeholder responses (no Token Factory key yet). They show the harness, not model performance.</p>
        <Episodes eps={d.eps} />
      </section>
      <footer className="foot small">Model path: nvidia/Nemotron-3.5-Super-VL on Nebius Token Factory (live calls pending key). MIT licence.</footer>
    </main>
  )
}
