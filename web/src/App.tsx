import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { BoardView, layerColor, type Hit } from './BoardView'
import { addPad, loopFromText, loopToText, type LoopNodes } from './loop'
import type { BoardJ, LoopValidation } from './types'

type Mode = 'inspect' | 'pick'

export default function App() {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const viewRef = useRef<BoardView | null>(null)
  const [boards, setBoards] = useState<{ id: string; source: string }[]>([])
  const [board, setBoard] = useState<BoardJ | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [visible, setVisible] = useState<Set<string>>(new Set())
  const [active, setActive] = useState('F.Cu')
  const [net, setNet] = useState<string | null>(null)
  const [netFilter, setNetFilter] = useState('')
  const [hover, setHover] = useState<{ mm: [number, number]; hit: Hit | null } | null>(null)
  const [mode, setMode] = useState<Mode>('inspect')
  const [loop, setLoop] = useState<LoopNodes>([])
  const [loopName, setLoopName] = useState('hot')
  const [validation, setValidation] = useState<LoopValidation | null>(null)

  // ---- board loading ------------------------------------------------------------------
  const refreshBoards = () => api.listBoards().then(setBoards).catch((e) => setError(String(e)))
  useEffect(() => {
    refreshBoards()
  }, [])
  useEffect(() => {
    if (!board && boards.length) openBoard(boards[0].id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boards])

  const openBoard = async (id: string) => {
    try {
      const b = await api.getBoard(id)
      setBoard(b)
      setVisible(new Set(b.layers))
      setActive(b.layers[0])
      setNet(null)
      setLoop([])
      setError(null)
    } catch (e) {
      setError(String(e))
    }
  }

  const onUpload = async (f: File | undefined) => {
    if (!f) return
    try {
      const { id } = await api.uploadBoard(f)
      await refreshBoards()
      await openBoard(id)
    } catch (e) {
      setError(String(e))
    }
  }

  // ---- view wiring --------------------------------------------------------------------
  useEffect(() => {
    if (canvasRef.current && !viewRef.current) viewRef.current = new BoardView(canvasRef.current)
  }, [])
  useEffect(() => {
    if (board && viewRef.current) viewRef.current.setBoard(board)
  }, [board])
  useEffect(() => {
    const v = viewRef.current
    if (!v) return
    v.visible = visible
    v.active = active
    v.highlightNet = net
    v.loop = { nodes: loop.map((n, i) => ({ label: String(i + 1), pads: n })) }
    v.requestRender()
  }, [visible, active, net, loop])

  // click handling depends on current mode; keep the handler fresh
  useEffect(() => {
    const v = viewRef.current
    if (!v) return
    v.onHover = (mm, hit) => setHover({ mm, hit })
    v.onClick = (_mm, hit, ev) => {
      if (mode === 'pick') {
        if (hit?.kind === 'pad' && hit.pad) {
          const how = ev.shiftKey ? 'group' : ev.altKey || ev.ctrlKey ? 'branch' : 'node'
          setLoop((l) => addPad(l, hit.pad!.id, how))
        }
      } else {
        setNet(hit && hit.net ? (hit.net === net ? null : hit.net) : null)
      }
    }
  }, [mode, net])

  // validate the loop on the server whenever it changes
  const loopText = loopToText(loop)
  useEffect(() => {
    if (!board || loop.length === 0) {
      setValidation(null)
      return
    }
    const t = setTimeout(() => {
      api.validateLoop(board.id, loopText).then(setValidation).catch((e) => setError(String(e)))
    }, 150)
    return () => clearTimeout(t)
  }, [board, loopText, loop.length])

  const nets = useMemo(
    () => (board ? board.nets.filter((n) => n.toLowerCase().includes(netFilter.toLowerCase())) : []),
    [board, netFilter],
  )

  const downloadLoop = () => {
    const blob = new Blob([JSON.stringify({ name: loopName, pads: loopText, components: {} }, null, 2)], {
      type: 'application/json',
    })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${loopName || 'loop'}.loop.json`
    a.click()
    URL.revokeObjectURL(a.href)
  }

  return (
    <div className="app">
      <aside className="side">
        <header>
          <h1>loopviz</h1>
          <span className="tag">estimates · not a field solver</span>
        </header>

        <section>
          <h2>Board</h2>
          <div className="row">
            <select value={board?.id ?? ''} onChange={(e) => openBoard(e.target.value)}>
              {boards.length === 0 && <option value="">(none loaded)</option>}
              {boards.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.source}
                </option>
              ))}
            </select>
            <label className="btn">
              Open…
              <input type="file" accept=".kicad_pcb" hidden onChange={(e) => onUpload(e.target.files?.[0])} />
            </label>
          </div>
          {board && (
            <div className="muted small">
              {board.format} {board.version} · {board.footprints.length} footprints · {board.nets.length} nets ·{' '}
              {board.stackup.board_thickness_mm.toFixed(2)} mm thick
            </div>
          )}
          {board?.warnings.map((w, i) => (
            <div key={i} className="warn small">
              ⚠ {w}
            </div>
          ))}
          {error && <div className="err small">{error}</div>}
        </section>

        {board && (
          <section>
            <h2>
              Layers{' '}
              <span className="links">
                <a onClick={() => setVisible(new Set(board.layers))}>all</a>
                <a onClick={() => setVisible(new Set([active]))}>only active</a>
              </span>
            </h2>
            {board.stackup.copper.map((c, i) => (
              <div key={c.name} className={'layer' + (c.name === active ? ' active' : '')}>
                <input
                  type="checkbox"
                  checked={visible.has(c.name)}
                  onChange={(e) => {
                    const s = new Set(visible)
                    if (e.target.checked) s.add(c.name)
                    else s.delete(c.name)
                    setVisible(s)
                  }}
                />
                <span className="swatch" style={{ background: layerColor(c.name, i) }} />
                <span className="lname" onClick={() => setActive(c.name)} title="make active (drawn on top)">
                  {c.name}
                </span>
                <span className="muted small">
                  {(c.thickness_mm * 1000).toFixed(0)} µm · z {c.z_mm.toFixed(3)}
                </span>
              </div>
            ))}
          </section>
        )}

        {board && (
          <section>
            <h2>
              Nets {net && <a className="links" onClick={() => setNet(null)}>clear “{net}”</a>}
            </h2>
            <input placeholder="filter nets…" value={netFilter} onChange={(e) => setNetFilter(e.target.value)} />
            <div className="netlist">
              {nets.slice(0, 300).map((n) => (
                <div key={n} className={'net' + (n === net ? ' sel' : '')} onClick={() => setNet(n === net ? null : n)}>
                  {n}
                </div>
              ))}
            </div>
          </section>
        )}

        {board && (
          <section>
            <h2>Loop</h2>
            <div className="row">
              <button className={mode === 'pick' ? 'on' : ''} onClick={() => setMode(mode === 'pick' ? 'inspect' : 'pick')}>
                {mode === 'pick' ? '● Picking pads' : 'Pick pads'}
              </button>
              <button onClick={() => setLoop(loop.slice(0, -1))} disabled={!loop.length}>
                Undo
              </button>
              <button onClick={() => setLoop([])} disabled={!loop.length}>
                Clear
              </button>
            </div>
            <div className="muted small">
              click = next node · shift+click = same terminal (pad group) · alt/ctrl+click = parallel branch
            </div>
            <input value={loopName} onChange={(e) => setLoopName(e.target.value)} placeholder="loop name" />
            <textarea
              rows={2}
              value={loopText}
              placeholder="e.g. C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2"
              onChange={(e) => setLoop(loopFromText(e.target.value))}
            />
            {validation?.error && <div className="err small">{validation.error}</div>}
            {validation && (
              <ol className="segments">
                {validation.segments.map((s) => (
                  <li key={s.index} className={s.kind}>
                    {s.kind === 'copper' && (
                      <>
                        copper · net <b>{s.net}</b>
                      </>
                    )}
                    {s.kind === 'component' && (
                      <>
                        component · <b>{s.refs.join(' ∥ ')}</b> (ideal link)
                      </>
                    )}
                    {s.kind === 'invalid' && <>✖ {s.problem}</>}
                  </li>
                ))}
              </ol>
            )}
            <div className="row">
              <button onClick={() => navigator.clipboard.writeText(loopText)} disabled={!loop.length}>
                Copy text
              </button>
              <button onClick={downloadLoop} disabled={!validation?.ok}>
                Download .loop.json
              </button>
            </div>
          </section>
        )}
      </aside>

      <main className="main">
        <canvas ref={canvasRef} className={mode === 'pick' ? 'pick' : ''} />
        <div className="toolbar">
          <button onClick={() => viewRef.current?.fit()}>Fit</button>
        </div>
        <footer className="status">
          {hover && (
            <>
              <span>
                x {hover.mm[0].toFixed(3)} y {hover.mm[1].toFixed(3)} mm
              </span>
              {hover.hit && (
                <span>
                  {hover.hit.kind}
                  {hover.hit.pad && ` ${hover.hit.pad.id}${hover.hit.pad.pinfunction ? ` (${hover.hit.pad.pinfunction})` : ''}`}
                  {hover.hit.layer && ` on ${hover.hit.layer}`} · net <b>{hover.hit.net || '—'}</b>
                </span>
              )}
            </>
          )}
          {!board && !error && <span>Load a board: `loopviz serve board.kicad_pcb` or “Open…”</span>}
        </footer>
      </main>
    </div>
  )
}
