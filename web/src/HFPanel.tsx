// FastHenry (high-frequency) impedance of the current loop or hot loop, on request.

import { useState } from 'react'
import { api } from './api'
import type { HFResultJ } from './types'

interface Props {
  boardId: string
  loops: string[] // [loop] or [on, off]
  available: string | null | undefined // FastHenry path; null = not installed; undefined = unknown yet
  dcL: number // the DC-path estimate (copper only), nH
  pkgL: number // package inductance added to both, nH
  settings: Record<string, unknown>
  hf: HFResultJ | null
  setHf: (r: HFResultJ | null) => void
}

export function HFPanel(p: Props) {
  const [freqMHz, setFreqMHz] = useState('50')
  const [cell, setCell] = useState('0.5')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const switching = p.loops.length === 2

  const run = async () => {
    setRunning(true)
    setError(null)
    try {
      const names = switching ? ['on', 'off'] : ['loop']
      const r = await api.solveHF(
        p.boardId,
        p.loops.map((pads, i) => ({ pads, name: names[i] })),
        (Number(freqMHz) || 50) * 1e6,
        Number(cell) || 0.5,
        p.settings,
      )
      p.setHf(r)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    } finally {
      setRunning(false)
    }
  }

  const r = p.hf
  const total = r ? r.l_nh + p.pkgL : 0
  const dcTotal = p.dcL + p.pkgL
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
      {running && <div className="muted small">This can take from seconds to several minutes.</div>}
      {error && <div className="err small">{error}</div>}
      {r && (
        <>
          <div className="headline">
            <div>
              <div className={'big' + (switching ? ' hot' : '')}>{total.toFixed(1)} nH</div>
              <div className="muted small">
                {switching ? 'hot-loop' : 'loop'} L at {(r.freq_hz / 1e6).toFixed(3).replace(/\.?0+$/, '')} MHz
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
