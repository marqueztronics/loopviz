// Sidebar panel: pinned variants vs the current result, and the side-by-side board pane.

import { useEffect, useRef, type CSSProperties } from 'react'
import { api } from './api'
import { BoardView } from './BoardView'
import { METRICS, viewKey, type Headline, type Pin } from './compare'

const VIEW_NAME: Record<string, string> = { hot: 'hot loop', on: 'on-state', off: 'off-state', loop: 'loop' }
import { colorize, decodeResult, type ScaleMode } from './heatmap'
import type { SolveResult } from './types'

interface PanelProps {
  pins: Pin[]
  current: { label: string; headline: Headline } | null
  onPin: () => void
  onRemove: (id: number) => void
  sideBySide: number | null
  setSideBySide: (id: number | null) => void
}

export function ComparePanel(p: PanelProps) {
  const cols = [
    ...p.pins.map((x) => ({ key: `pin${x.id}`, label: x.label, h: x.headline, pin: x })),
    ...(p.current ? [{ key: 'current', label: p.current.label, h: p.current.headline, pin: null }] : []),
  ]
  const base = cols[0]?.h
  const kinds = new Set(cols.map((c) => c.h.kind))
  return (
    <section>
      <h2>
        Compare variants <span className="tag">estimates</span>
      </h2>
      <div className="row">
        <button onClick={p.onPin} disabled={!p.current}>
          Pin current result
        </button>
        {p.pins.length > 0 && (
          <select
            className="narrow"
            value={p.sideBySide ?? ''}
            onChange={(e) => p.setSideBySide(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">no side-by-side</option>
            {p.pins.map((x) => (
              <option key={x.id} value={x.id}>
                side by side: {x.label}
              </option>
            ))}
          </select>
        )}
      </div>
      {p.pins.length === 0 && (
        <div className="muted small">
          Pin a result, change the layout (or open another board / revision) and solve again: the numbers appear here
          next to each other, with the change relative to the first column.
        </div>
      )}
      {cols.length > 0 && p.pins.length > 0 && (
        <div className="cmp-wrap">
          <table className="segs cmp" style={{ '--cols': cols.length } as CSSProperties}>
            <thead>
              <tr>
                <th />
                {cols.map((c) => (
                  <th key={c.key}>
                    <span className="cmp-head">
                      <span className="cmp-name" title={c.label}>
                        {c.label}
                      </span>
                      {c.pin ? (
                        <button
                          type="button"
                          className="x"
                          title={`unpin ${c.label}`}
                          aria-label={`unpin ${c.label}`}
                          onClick={() => p.onRemove(c.pin!.id)}
                        >
                          ×
                        </button>
                      ) : (
                        <span className="tag cmp-now" title="the result on screen now; pin it to keep it">
                          now
                        </span>
                      )}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {METRICS.filter((m) => cols.some((c) => c.h[m.key] !== undefined)).map((m) => (
                <tr key={m.key}>
                  <td>
                    {m.label} <span className="muted">({m.unit})</span>
                  </td>
                  {cols.map((c, i) => {
                    const v = c.h[m.key] as number | undefined
                    const b = base?.[m.key] as number | undefined
                    const d = i > 0 && v !== undefined && b ? ((v - b) / b) * 100 : null
                    return (
                      <td key={c.key}>
                        {v === undefined ? '—' : v.toFixed(m.digits)}
                        {d !== null && (
                          <div className={'small ' + (d > 0.5 ? 'worse' : d < -0.5 ? 'better' : 'muted')}>
                            {d > 0 ? '+' : ''}
                            {d.toFixed(0)} %
                          </div>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {kinds.size > 1 && (
        <div className="warn small">
          ⚠ single-loop and switching results mixed: their L rows compare different loops
        </div>
      )}
    </section>
  )
}

interface PaneProps {
  pin: Pin
  want: string // the main view's view key ("dc:on", "hf:hot", ...): shown if the pin has it
  visible: Set<string>
  active: string
  showHeat: boolean
  showArrows: boolean
  showPath: boolean
  scaleMode: ScaleMode
  scale: SolveResult['scale'] | null // the main view's colour scale, so both panes use the same colours
  main: BoardView | null // the main view, kept in step (zoom/pan) while `linked`
  linked: boolean
  setLinked: (b: boolean) => void
}

/** A second board view showing a pinned variant (its own board, heatmap and paths). */
export function ComparePane(p: PaneProps) {
  const ref = useRef<HTMLCanvasElement>(null)
  const viewRef = useRef<BoardView | null>(null)

  useEffect(() => {
    if (ref.current && !viewRef.current) viewRef.current = new BoardView(ref.current)
  }, [])

  // the same view as the main one if the pin has it; else the same loop view at DC; else as pinned
  const [wantField, wantView] = p.want.split(':')
  const key = [p.want, viewKey('dc', wantView)].find((k) => k in p.pin.views) ?? p.pin.shownKey
  const shown = p.pin.views[key]
  const [shownField, shownView] = key.split(':')

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      const [board, layers] = await Promise.all([api.getBoard(p.pin.boardId), decodeResult(shown.result)])
      if (cancelled || !viewRef.current) return
      colorize(layers, shown.result, p.scaleMode, shown.palette, p.scale ?? undefined)
      const v = viewRef.current
      v.setBoard(board)
      v.heat = { result: shown.result, layers }
      v.paths = shown.paths
      if (p.linked && p.main) v.setViewState(p.main.viewState())
      v.requestRender()
    })()
    return () => {
      cancelled = true
    }
  }, [p.pin, shown, p.scaleMode, p.scale]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const v = viewRef.current
    if (!v) return
    v.visible = p.visible
    v.active = p.active
    v.showHeat = p.showHeat
    v.showArrows = p.showArrows
    v.showPath = p.showPath
    v.requestRender()
  }, [p.visible, p.active, p.showHeat, p.showArrows, p.showPath])

  // two-way zoom/pan link with the main view (same board coordinates)
  useEffect(() => {
    const v = viewRef.current
    const m = p.main
    if (!v || !m || !p.linked) return
    v.setViewState(m.viewState())
    m.onViewChange = () => v.setViewState(m.viewState())
    v.onViewChange = () => m.setViewState(v.viewState())
    return () => {
      m.onViewChange = () => {}
      v.onViewChange = () => {}
    }
  }, [p.main, p.linked])

  return (
    <div className="compare-pane">
      <div className="compare-label small">
        pinned: <b>{p.pin.label}</b>
        <span className={key === p.want ? 'muted' : 'warn'}>
          · {VIEW_NAME[shownView] ?? shownView} · {shownField === 'hf' ? 'HF' : 'DC'}
          {key !== p.want &&
            (shownView !== wantView
              ? ` (this pin has no ${VIEW_NAME[wantView] ?? wantView} view)`
              : wantField === 'hf'
                ? ' (no FastHenry result in this pin)'
                : '')}
        </span>
        {p.scale && <span className="muted">· colours on the main view&apos;s scale</span>}
        <label title="zoom and pan both views together">
          <input type="checkbox" checked={p.linked} onChange={(e) => p.setLinked(e.target.checked)} /> link views
        </label>
        <button onClick={() => viewRef.current?.fit()}>Fit</button>
      </div>
      <canvas ref={ref} />
    </div>
  )
}
