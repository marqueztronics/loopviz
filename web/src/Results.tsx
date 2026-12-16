import type { ScaleMode } from './heatmap'
import type { SolveResult, SwitchingResult, ViewKey } from './types'

interface Props {
  result: SolveResult
  scaleMode: ScaleMode
  setScaleMode: (m: ScaleMode) => void
  showHeat: boolean
  setShowHeat: (b: boolean) => void
  showArrows: boolean
  setShowArrows: (b: boolean) => void
  showPath: boolean
  setShowPath: (b: boolean) => void
  showXsec: boolean
  setShowXsec: (b: boolean) => void
}

const pct = (x: number) => `${(x * 100).toFixed(1)} %`

export function Results(p: Props) {
  const r = p.result
  const g = r.geometry
  const hf = r.mode === 'hf'
  // HF views: the headline L is FastHenry's for this excitation, not the path's geometric estimate
  const lShown = g ? (hf && r.l_hf_nh !== undefined ? r.l_hf_nh + g.l_pkg_nh : g.l_total_nh) : 0
  const lSeg = new Map(g?.segments.map((s) => [s.index, s]) ?? [])
  return (
    <section className="results">
      {g && (
        <>
          <h2>
            {hf ? 'HF loop' : 'Loop'} <span className="tag">{hf ? 'FastHenry · estimate' : 'estimate'}</span>
          </h2>
          <div className="headline">
            <div>
              <div className="big">{lShown.toFixed(1)} nH</div>
              <div className="muted small">
                {hf ? 'loop inductance (FastHenry)' : 'loop inductance'}
                {g.l_pkg_nh > 0 ? ` (incl. ${g.l_pkg_nh.toFixed(1)} nH packages)` : ''}
              </div>
            </div>
            <div>
              <div className="big">{g.area_top_mm2.toFixed(1)} mm²</div>
              <div className="muted small">area, top view</div>
            </div>
          </div>
          <table className="kv">
            <tbody>
              <tr>
                <td title="in-plane part of the vector area: the loop the current closes through the stackup">
                  Vertical area (cross-section)
                </td>
                <td>{g.area_vertical_mm2.toFixed(2)} mm²</td>
              </tr>
              <tr>
                <td>Path length</td>
                <td>{g.length_mm.toFixed(1)} mm</td>
              </tr>
            </tbody>
          </table>
          <div className="row">
            <label className="small">
              <input type="checkbox" checked={p.showPath} onChange={(e) => p.setShowPath(e.target.checked)} /> loop path
            </label>
            <label className="small">
              <input type="checkbox" checked={p.showXsec} onChange={(e) => p.setShowXsec(e.target.checked)} />{' '}
              cross-section
            </label>
          </div>
          <div className="muted small">
            {hf
              ? 'Path = where the HF current (FastHenry) flows on average: area and path of the current at f.'
              : 'Path = where the DC current flows on average. DC return current spreads wider than at switching ' +
                'frequencies, so L and area are pessimistic for plane returns — use them to compare layouts.'}
          </div>
        </>
      )}
      <h2>
        {hf ? 'HF current' : 'DC result'} <span className="tag">{hf ? 'FastHenry · estimate' : 'estimate'}</span>
      </h2>
      <div className="row">
        <label className="small">
          <input type="checkbox" checked={p.showHeat} onChange={(e) => p.setShowHeat(e.target.checked)} /> heatmap
        </label>
        <label className="small">
          <input type="checkbox" checked={p.showArrows} onChange={(e) => p.setShowArrows(e.target.checked)} /> arrows
        </label>
        <select className="narrow" value={p.scaleMode} onChange={(e) => p.setScaleMode(e.target.value as ScaleMode)}>
          <option value="log">log scale</option>
          <option value="linear">linear scale</option>
        </select>
      </div>
      <div className="muted small">Heatmap shows the active layer — click a layer name to switch.</div>

      {r.segments.length > 0 && (
        <>
          <table className="kv">
            <tbody>
              <tr>
                <td>{hf ? 'Loop resistance at f' : 'Copper loop resistance'}</td>
                <td>
                  <b>{r.total_copper_r_mohm.toFixed(3)} mΩ</b>
                </td>
              </tr>
              <tr>
                <td>
                  Copper loss at {r.current_a} A{hf ? ' rms' : ''}
                </td>
                <td>{r.copper_loss_mw.toFixed(3)} mW</td>
              </tr>
            </tbody>
          </table>

          <table className="segs">
            <thead>
              <tr>
                <th>#</th>
                <th>segment</th>
                <th>{hf ? 'HF' : 'DC'}</th>
                {g && <th title="partial-inductance share of the loop inductance">L</th>}
              </tr>
            </thead>
            <tbody>
              {r.segments.map((s) => (
                <tr key={s.index} className={s.kind}>
                  <td>{s.index + 1}</td>
                  <td>
                    {s.kind === 'copper' ? (
                      <>
                        net <b>{s.net}</b>
                      </>
                    ) : (
                      <>
                        {s.refs.join(' ∥ ')}
                        {s.is_source && <span className="tag"> source</span>}
                      </>
                    )}
                    <div className="muted small">{s.label}</div>
                  </td>
                  <td>
                    {s.kind === 'copper' && s.r_mohm !== null && <>{s.r_mohm.toFixed(3)} mΩ</>}
                    {s.kind === 'component' &&
                      s.branches.length > 1 &&
                      s.branches.map((b) => (
                        <div key={b.ref} className="small">
                          {b.ref}: {pct(b.share)}
                        </div>
                      ))}
                    {s.kind === 'component' && s.branches.length === 1 && (
                      <span className="muted small">ideal link</span>
                    )}
                  </td>
                  {g && (
                    <td>
                      {(lSeg.get(s.index)?.l_nh ?? 0).toFixed(2)} nH
                      {(lSeg.get(s.index)?.l_pkg_nh ?? 0) > 0 && (
                        <div className="muted small">+{lSeg.get(s.index)!.l_pkg_nh.toFixed(2)} pkg</div>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {r.vias.length > 0 && (
        <details open>
          <summary>Vias carrying loop current ({r.vias.filter((v) => v.share >= 0.005).length})</summary>
          <table className="segs">
            <tbody>
              {r.vias.slice(0, 15).map((v) => (
                <tr key={v.label}>
                  <td>{v.label}</td>
                  <td>{v.net}</td>
                  <td>
                    {v.current_a.toPrecision(3)} A · {pct(v.share)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}

      {r.warnings.map((w, i) => (
        <div key={i} className="warn small">
          ⚠ {w}
        </div>
      ))}

      <details>
        <summary>Assumptions ({r.assumptions.length})</summary>
        <dl className="assumptions">
          {r.assumptions.map((a) => (
            <div key={a.name}>
              <dt>{a.name}</dt>
              <dd>{a.text}</dd>
            </div>
          ))}
        </dl>
      </details>
      <div className="muted small">
        {r.stats.unknowns.toLocaleString()} unknowns · cell {r.stats.cell_mm.toFixed(3)} mm · {r.stats.method} ·{' '}
        {r.stats.seconds.toFixed(2)} s · residual {r.stats.residual.toExponential(1)}
      </div>
    </section>
  )
}

const VIEW_LABEL: Record<ViewKey, string> = {
  hot: 'Hot loop (on − off)',
  on: 'On-state',
  off: 'Off-state',
}

export function SwitchingSummary({
  sw,
  view,
  setView,
}: {
  sw: SwitchingResult
  view: ViewKey
  setView: (v: ViewKey) => void
}) {
  const s = sw.summary
  return (
    <section className="results">
      <h2>
        Hot loop <span className="tag">estimate</span>
      </h2>
      <div className="headline">
        <div>
          <div className="big hot">{s.l_hot_nh.toFixed(1)} nH</div>
          <div className="muted small">
            hot-loop inductance
            {s.l_hot_pkg_nh > 0 ? ` (incl. ${s.l_hot_pkg_nh.toFixed(1)} nH packages)` : ''}
          </div>
        </div>
        <div>
          <div className="big hot">{s.area_hot_top_mm2.toFixed(1)} mm²</div>
          <div className="muted small">hot-loop area, top view</div>
        </div>
      </div>
      <table className="kv">
        <tbody>
          <tr>
            <td>
              <span className="dot" style={{ background: '#4fc3ff' }} /> On-state loop L
            </td>
            <td>
              {s.l_on_nh.toFixed(2)} nH · {s.r_on_mohm.toFixed(2)} mΩ
            </td>
          </tr>
          <tr>
            <td>
              <span className="dot" style={{ background: '#9dff6a' }} /> Off-state loop L
            </td>
            <td>
              {s.l_off_nh.toFixed(2)} nH · {s.r_off_mohm.toFixed(2)} mΩ
            </td>
          </tr>
          <tr>
            <td title="mutual inductance between the on- and off-state current paths">Mutual M(on, off)</td>
            <td>{s.m_on_off_nh.toFixed(2)} nH</td>
          </tr>
          <tr>
            <td title="L_on + L_off − 2M">Hot loop L, geometric</td>
            <td>{s.l_hot_geom_nh.toFixed(2)} nH</td>
          </tr>
          <tr>
            <td title="in-plane part of the hot loop's vector area">Hot-loop vertical area</td>
            <td>{s.area_hot_vertical_mm2.toFixed(2)} mm²</td>
          </tr>
        </tbody>
      </table>
      <div className="small">
        <span className="muted">switched current: </span>
        <b>{s.hot_components.join(', ') || '—'}</b>
        <span className="muted"> · continuous (cancels): </span>
        {s.shared_components.join(', ') || '—'}
      </div>
      <div className="row seg-toggle">
        {(['hot', 'on', 'off'] as const).map((v) => (
          <button key={v} className={view === v ? 'on' : ''} onClick={() => setView(v)}>
            {VIEW_LABEL[v]}
          </button>
        ))}
      </div>
      {sw.warnings.map((w, i) => (
        <div key={i} className="warn small">
          ⚠ {w}
        </div>
      ))}
      <details>
        <summary>Assumptions ({sw.assumptions.length})</summary>
        <dl className="assumptions">
          {sw.assumptions.map((a) => (
            <div key={a.name}>
              <dt>{a.name}</dt>
              <dd>{a.text}</dd>
            </div>
          ))}
        </dl>
      </details>
    </section>
  )
}
