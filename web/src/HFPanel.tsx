// FastHenry (high-frequency) impedance of the current loop or hot loop, on request.

import { useEffect, useRef, useState } from 'react'
import { api, IN_BROWSER } from './api'
import { fmtMHz } from './format'
import type { FieldKind, HFProgressJ, HFResultJ } from './types'

interface Props {
  boardId: string
  loops: string[] // [loop] or [on, off]
  available: string | null | undefined // FastHenry path; null = not installed; undefined = unknown yet
  dcL: number // the DC-path estimate (copper only), nH
  pkgL: number // package inductance added to both, nH
  settings: Record<string, unknown>
  hf: HFResultJ | null
  setHf: (r: HFResultJ | null) => void
  field: FieldKind // which current the board shows
  setField: (f: FieldKind) => void
  dcArea: [number, number] // DC path area (top view, vertical), mm²: loop, or hot loop
}

export function HFPanel(p: Props) {
  const [freqMHz, setFreqMHz] = useState('50')
  const [cell, setCell] = useState('1')
  const [job, setJob] = useState<string | null>(null)
  const [progress, setProgress] = useState<HFProgressJ | null>(null)
  const [error, setError] = useState<string | null>(null)
  const jobRef = useRef<string | null>(null) // for the unmount cleanup
  const switching = p.loops.length === 2
  const running = job !== null

  // poll the running job once a second; it reports which FastHenry step is running
  useEffect(() => {
    if (!job) return
    let stop = false
    const tick = async () => {
      try {
        const j = await api.hfJob(job)
        if (stop) return
        setProgress(j.progress)
        if (j.state === 'running') return
        if (j.state === 'done' && j.result) p.setHf(j.result)
        if (j.state === 'error') setError(j.error)
        setJob(null)
      } catch (e) {
        if (!stop) {
          setError(String(e instanceof Error ? e.message : e))
          setJob(null)
        }
      }
    }
    const t = window.setInterval(tick, 1000)
    tick()
    return () => {
      stop = true
      window.clearInterval(t)
    }
  }, [job]) // eslint-disable-line react-hooks/exhaustive-deps

  // a run nobody is watching any more (loop edited, board closed) is cancelled
  useEffect(() => {
    jobRef.current = job
  }, [job])
  useEffect(
    () => () => {
      if (jobRef.current) api.cancelHF(jobRef.current).catch(() => {})
    },
    [],
  )

  const run = async () => {
    setError(null)
    setProgress(null)
    try {
      const names = switching ? ['on', 'off'] : ['loop']
      const { job } = await api.startHF(
        p.boardId,
        p.loops.map((pads, i) => ({ pads, name: names[i] })),
        (Number(freqMHz) || 50) * 1e6,
        Number(cell) || 1,
        p.settings,
      )
      setJob(job)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }

  const cancel = () => {
    if (job) api.cancelHF(job).catch(() => {})
  }

  const r = p.hf
  const total = r ? r.l_nh + p.pkgL : 0
  const v = r?.views
  const g = v?.views.loop?.geometry
  const hfArea: [number, number] | null =
    v?.area_hot_top_mm2 !== undefined
      ? [v.area_hot_top_mm2, v.area_hot_vertical_mm2 ?? 0]
      : g
        ? [g.area_top_mm2, g.area_vertical_mm2]
        : null
  const dcTotal = p.dcL + p.pkgL
  if (IN_BROWSER)
    return (
      <section className="results">
        <h2>
          High frequency <span className="tag">FastHenry</span>
        </h2>
        <div className="muted small">
          The high-frequency loop impedance (FastHenry, with skin and proximity effect) needs the local version of
          loopviz, which runs FastHenry on your computer. See the{' '}
          <a href="https://github.com/marqueztronics/loopviz#quick-start" target="_blank" rel="noreferrer">
            quick start
          </a>
          .
        </div>
      </section>
    )
  return (
    <section className="results">
      <h2>
        High frequency <span className="tag">FastHenry · estimate</span>
      </h2>
      {p.available === null && (
        <div className="muted small">
          FastHenry is not installed. Install it (on Windows the free FastFieldSolvers bundle) and restart{' '}
          <code>loopviz serve</code>, or set <code>LOOPVIZ_FASTHENRY</code> to its path. You can also export the model
          with <code>loopviz hf-export</code>.
        </div>
      )}
      <div className="row">
        <label className="small">
          f <input className="num" value={freqMHz} onChange={(e) => setFreqMHz(e.target.value)} /> MHz
        </label>
        <label className="small" title="model mesh size; smaller is slower (FastHenry time grows quickly)">
          mesh <input className="num" value={cell} onChange={(e) => setCell(e.target.value)} /> mm
        </label>
        <button className="primary" onClick={run} disabled={running || !p.available}>
          {running ? 'Running FastHenry…' : 'Run FastHenry'}
        </button>
      </div>
      {running && <HFProgressView progress={progress} onCancel={cancel} />}
      {error && <div className="err small">{error}</div>}
      {r && (
        <>
          <div className="headline">
            <div>
              <div className={'big' + (switching ? ' hot' : '')}>{total.toFixed(1)} nH</div>
              <div className="muted small">
                {switching ? 'hot-loop' : 'loop'} L at {fmtMHz(r.freq_hz)} MHz
                {p.pkgL > 0 ? ` (incl. ${p.pkgL.toFixed(1)} nH packages)` : ''}
              </div>
            </div>
            <div>
              <div className="big">{r.r_mohm.toFixed(2)} mΩ</div>
              <div className="muted small">R at f (DC {r.r_dc_model_mohm.toFixed(2)} mΩ, same mesh)</div>
            </div>
          </div>
          <table className="kv">
            <tbody>
              <tr>
                <td>DC-path estimate</td>
                <td>
                  {dcTotal.toFixed(2)} nH{' '}
                  <span className="muted">
                    (FastHenry {total >= dcTotal ? '+' : ''}
                    {(((total - dcTotal) / dcTotal) * 100).toFixed(0)} %)
                  </span>
                </td>
              </tr>
              {hfArea && (
                <tr>
                  <td title="area of the path the HF current takes (on − off for the hot loop); top view · vertical">
                    HF path area
                  </td>
                  <td>
                    {hfArea[0].toFixed(1)} · {hfArea[1].toFixed(1)} mm²{' '}
                    <span className="muted">
                      (DC {p.dcArea[0].toFixed(1)} · {p.dcArea[1].toFixed(1)})
                    </span>
                  </td>
                </tr>
              )}
              {switching && r.m_nh !== null && (
                <tr>
                  <td>L_on · L_off · M</td>
                  <td>
                    {r.port_l_nh[0].toFixed(2)} · {r.port_l_nh[1].toFixed(2)} · {r.m_nh.toFixed(2)} nH
                  </td>
                </tr>
              )}
              <tr>
                <td>model</td>
                <td className="muted">
                  {r.n_segments.toLocaleString()} segments, {r.n_filaments.toLocaleString()} filaments, mesh {r.cell_mm}{' '}
                  mm, {r.seconds.toFixed(1)} s
                </td>
              </tr>
            </tbody>
          </table>
          {r.views ? (
            <>
              <div className="row seg-toggle" role="group" aria-label="current shown on the board">
                <button className={p.field === 'dc' ? 'on' : ''} onClick={() => p.setField('dc')}>
                  DC current
                </button>
                <button className={p.field === 'hf' ? 'on' : ''} onClick={() => p.setField('hf')}>
                  HF current · {fmtMHz(r.freq_hz)} MHz
                </button>
              </div>
              <div className="muted small">
                HF current: FastHenry's current at f on its {r.cell_mm} mm mesh, path and all. It returns right under
                the forward path where DC spreads out.
              </div>
            </>
          ) : null}
          {r.warnings.map((w, i) => (
            <div key={i} className="warn small">
              ⚠ {w}
            </div>
          ))}
          <details className="small">
            <summary>HF assumptions</summary>
            <ul>
              {r.assumptions.map((a) => (
                <li key={a.name}>
                  <b>{a.name}:</b> {a.text}
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
    </section>
  )
}

function clock(s: number): string {
  const t = Math.max(0, Math.round(s))
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`
}

/** One segment per FastHenry step: done, running (animated) or to come. FastHenry reports
 *  which step it is in, not a percentage, so the running step has no fill level. */
function HFProgressView({ progress, onCancel }: { progress: HFProgressJ | null; onCancel: () => void }) {
  const steps = progress?.steps ?? ['Starting']
  const k = progress?.step ?? 0
  const eta = progress?.eta_s
  return (
    <div className="hf-progress" role="status" aria-live="polite">
      <div className="hf-bar" aria-hidden>
        {steps.map((s, i) => (
          <div key={s} className={'hf-seg' + (i < k ? ' done' : i === k ? ' now' : '')} title={s} />
        ))}
      </div>
      <div className="hf-line">
        <span>
          Step {k + 1} of {steps.length}: <b>{steps[k]}</b>
        </span>
        <span className="muted">{progress ? clock(progress.elapsed_s) : '0:00'} elapsed</span>
      </div>
      <div className="hf-line small">
        <span className="muted">{progress?.detail || ' '}</span>
        {eta != null && <span className="muted">about {clock(eta)} left</span>}
      </div>
      <div className="row">
        <span className="muted small">Runs take seconds on small loops and can take 15+ minutes on large boards.</span>
        <button onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}
