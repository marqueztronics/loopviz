import { useEffect, useMemo, useRef, useState } from 'react'
import { api, engine } from './api'
import { BoardView, layerColor, type Hit, type OverlayPath } from './BoardView'
import { colorize, decodeResult, ramp, type DecodedLayer, type Palette, type ScaleMode } from './heatmap'
import { fmtJ, fmtMHz } from './format'
import { SideResizer } from './SideResizer'
import { addPad, loopFromText, loopToText, type LoopNodes } from './loop'
import { CrossSection } from './CrossSection'
import { Results, SwitchingSummary } from './Results'
import { ComparePane, ComparePanel } from './ComparePanel'
import { headlineOf, viewKey, type Pin, type PinView } from './compare'
import { HFPanel } from './HFPanel'
import { Home } from './Home'
import type { BoardJ, FieldKind, HFResultJ, LoopValidation, SolveResult, SwitchingResult, ViewKey } from './types'

type Mode = 'inspect' | 'pick'
type LoopKey = 'single' | 'on' | 'off'
const LOOP_KEYS: LoopKey[] = ['single', 'on', 'off']
const PATH_COLOR = { on: '#4fc3ff', off: '#9dff6a' }

const componentSegments = (r: SolveResult) =>
  new Set(r.segments.filter((s) => s.kind === 'component').map((s) => s.index))

const paletteOf = (k: string): Palette => (k === 'on' ? 'blue' : k === 'off' ? 'green' : 'inferno')

/** Loop paths drawn with a field: the single loop's, or the on/off paths (both for the hot loop). */
function pathsFor(
  sw: SwitchingResult | null,
  result: SolveResult | null,
  view: string,
  hfViews: Partial<Record<string, SolveResult>> | null,
): OverlayPath[] {
  if (sw) {
    const keys: ('on' | 'off')[] = view === 'hot' ? ['on', 'off'] : [view as 'on' | 'off']
    return keys
      .map((k) => ({ r: hfViews?.[k] ?? sw[k], k }))
      .filter(({ r }) => r.geometry)
      .map(({ r, k }) => ({ geometry: r.geometry!, components: componentSegments(r), color: PATH_COLOR[k] }))
  }
  const r = hfViews?.loop ?? result
  return r?.geometry ? [{ geometry: r.geometry, components: componentSegments(r), color: null }] : []
}

export default function App() {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const viewRef = useRef<BoardView | null>(null)
  const [loading, setLoading] = useState(false)
  const [board, setBoard] = useState<BoardJ | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [visible, setVisible] = useState<Set<string>>(new Set())
  const [active, setActive] = useState('F.Cu')
  const [net, setNet] = useState<string | null>(null)
  const [netFilter, setNetFilter] = useState('')
  const [hover, setHover] = useState<{
    mm: [number, number]
    hit: Hit | null
  } | null>(null)
  const [mode, setMode] = useState<Mode>('inspect')
  const [loopMode, setLoopMode] = useState<'single' | 'switching'>('single')
  const [swTarget, setSwTarget] = useState<'on' | 'off'>('on')
  const [loops, setLoops] = useState<Record<LoopKey, LoopNodes>>({
    single: [],
    on: [],
    off: [],
  })
  const editKey: LoopKey = loopMode === 'single' ? 'single' : swTarget
  const loop = loops[editKey]
  const setLoop = (f: LoopNodes | ((l: LoopNodes) => LoopNodes)) =>
    setLoops((ls) => ({
      ...ls,
      [editKey]: typeof f === 'function' ? f(ls[editKey]) : f,
    }))
  const [loopName, setLoopName] = useState('hot')
  // raw textarea text per loop, so typing spaces is not normalised away and switching loops shows the right text
  const [drafts, setDrafts] = useState<Record<LoopKey, string>>({ single: '', on: '', off: '' })
  const draft = drafts[editKey]
  const setDraft = (t: string) => setDrafts((d) => ({ ...d, [editKey]: t }))
  const [validations, setValidations] = useState<Record<LoopKey, LoopValidation | null>>({
    single: null,
    on: null,
    off: null,
  })
  const validation = validations[editKey]
  const [result, setResult] = useState<SolveResult | null>(null) // single-loop result
  const [sw, setSw] = useState<SwitchingResult | null>(null) // on/off/hot result
  const [view, setView] = useState<ViewKey>('hot')
  const [decodedAll, setDecodedAll] = useState<Partial<Record<LoopKey | ViewKey, Map<string, DecodedLayer>>>>({})
  const [fasthenry, setFasthenry] = useState<string | null | undefined>(undefined)
  const [hf, setHf] = useState<HFResultJ | null>(null)
  // DC or FastHenry current on the board; the HF fields are decoded when a run finishes
  const [field, setField] = useState<FieldKind>('dc')
  const [decodedHf, setDecodedHf] = useState<Partial<Record<'loop' | ViewKey, Map<string, DecodedLayer>>>>({})
  const hfKey: 'loop' | ViewKey = sw ? view : 'loop'
  const hfShown = field === 'hf' ? (hf?.views?.views[hfKey] ?? null) : null
  const shownKey: LoopKey | ViewKey = sw ? view : 'single'
  const shown: SolveResult | null = hfShown ?? (sw ? sw[view] : result)
  const decoded = (hfShown ? decodedHf[hfKey] : decodedAll[shownKey]) ?? null
  const palette: Palette = paletteOf(shownKey)
  const [solving, setSolving] = useState(false)
  const [solveError, setSolveError] = useState<string | null>(null)
  const [scaleMode, setScaleMode] = useState<ScaleMode>('log')
  const [showHeat, setShowHeat] = useState(true)
  const [showArrows, setShowArrows] = useState(true)
  const [showPath, setShowPath] = useState(true)
  const [showXsec, setShowXsec] = useState(true)
  const [pathHover, setPathHover] = useState<number | null>(null)
  const [currentA, setCurrentA] = useState('1')
  const [cellMm, setCellMm] = useState('')
  const [pins, setPins] = useState<Pin[]>([])
  const pinSeq = useRef(1)
  const [sideBySide, setSideBySide] = useState<number | null>(null)
  const [linked, setLinked] = useState(true)
  const sidePin = pins.find((x) => x.id === sideBySide) ?? null
  // browser-only build: start downloading Python and loopviz while the visitor picks a board
  useEffect(() => engine.start(), [])
  useEffect(() => {
    api
      .capabilities()
      .then((c) => setFasthenry(c.fasthenry))
      .catch(() => setFasthenry(null))
  }, [])
  // a FastHenry result belongs to the DC result it was run with
  useEffect(() => setHf(null), [result, sw])
  // a new FastHenry result: decode its current fields and show them
  useEffect(() => {
    let stop = false
    const views = hf?.views?.views
    if (!views) {
      setDecodedHf({})
      setField('dc')
      return
    }
    const keys = Object.keys(views) as ('loop' | ViewKey)[]
    Promise.all(keys.map((k) => decodeResult(views[k]!))).then((maps) => {
      if (stop) return
      setDecodedHf(Object.fromEntries(keys.map((k, i) => [k, maps[i]])))
      setField('hf')
    })
    return () => {
      stop = true
    }
  }, [hf])

  // ---- board loading ------------------------------------------------------------------
  // the home page opens a board; boards are not listed or reopened from the server's memory
  const openBoard = async (id: string) => {
    try {
      const b = await api.getBoard(id)
      setBoard(b)
      setVisible(new Set(b.layers))
      setActive(b.layers[0])
      setNet(null)
      setLoops({ single: [], on: [], off: [] })
      setDrafts({ single: '', on: '', off: '' })
      setResult(null)
      setSw(null)
      setDecodedAll({})
      setSolveError(null)
      setError(null)
    } catch (e) {
      setError(String(e))
    }
  }

  const onUpload = async (f: File | undefined) => {
    if (!f) return
    setLoading(true)
    setError(null)
    try {
      const { id } = await api.uploadBoard(f)
      await openBoard(id)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    } finally {
      setLoading(false)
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
    v.showHeat = showHeat
    v.showArrows = showArrows
    v.heat = shown && decoded ? { result: shown, layers: decoded } : null
    v.showPath = showPath
    v.paths = paths
    v.pathHover = pathHover
    v.requestRender()
  })

  // solved paths to draw: the single loop coloured by depth, or the on/off paths in their colours
  const hfViews = field === 'hf' ? (hf?.views?.views ?? null) : null
  const paths: OverlayPath[] = useMemo(
    () => pathsFor(sw, result, sw ? view : 'loop', hfViews),
    [sw, view, result, hfViews],
  )

  useEffect(() => {
    if (shown && decoded) {
      colorize(decoded, shown, scaleMode, palette)
      viewRef.current?.requestRender()
    }
  }, [shown, decoded, scaleMode, palette])

  const runSolve = async () => {
    if (!board) return
    setSolving(true)
    setSolveError(null)
    try {
      const settings: Record<string, unknown> = {
        current_a: Number(currentA) || 1,
      }
      if (cellMm.trim()) settings.cell_mm = Number(cellMm)
      let r: SolveResult
      if (loopMode === 'single') {
        r = await api.solve(board.id, loopToText(loops.single), settings)
        setDecodedAll({ single: await decodeResult(r) })
        setResult(r)
        setSw(null)
      } else {
        const s = await api.solveSwitching(board.id, loopToText(loops.on), loopToText(loops.off), settings)
        const [on, off, hot] = await Promise.all([decodeResult(s.on), decodeResult(s.off), decodeResult(s.hot)])
        setDecodedAll({ on, off, hot })
        setSw(s)
        setResult(null)
        setView('hot')
        r = s.hot
      }
      // show the layer that carries the most current density first
      const best = [...r.layers].sort((a, b) => b.max_j_a_mm2 - a.max_j_a_mm2)[0]
      if (best && !visible.has(best.name)) setVisible(new Set([...visible, best.name]))
    } catch (e) {
      setSolveError(String(e instanceof Error ? e.message : e))
    } finally {
      setSolving(false)
    }
  }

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
  }, [mode, net, editKey])

  // validate the loop on the server whenever it changes
  const loopText = loopToText(loop)
  // keep the textarea in sync when the loop changes by picking (but not while it is being typed)
  useEffect(() => {
    if (loopToText(loopFromText(draft)) !== loopText) setDraft(loopText)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loopText, editKey])
  const loopTexts = LOOP_KEYS.map((k) => loopToText(loops[k])).join('\n')
  useEffect(() => {
    if (!board) return
    const t = setTimeout(() => {
      for (const k of LOOP_KEYS) {
        const text = loopToText(loops[k])
        if (!text) {
          setValidations((v) => ({ ...v, [k]: null }))
          continue
        }
        api
          .validateLoop(board.id, text)
          .then((r) => setValidations((v) => ({ ...v, [k]: r })))
          .catch((e) => setError(String(e)))
      }
    }, 150)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [board, loopTexts])
  const canSolve = loopMode === 'single' ? !!validations.single?.ok : !!validations.on?.ok && !!validations.off?.ok
  const stale = sw
    ? sw.on.loop.pads !== loopToText(loops.on) || sw.off.loop.pads !== loopToText(loops.off)
    : !!result && result.loop.pads !== loopToText(loops.single)

  const headline = headlineOf(result, sw, hf)
  const variantLabel = () => {
    const stem = (board?.source ?? 'board').replace(/^.*[\\/]/, '').replace(/\.kicad_pcb$/, '')
    return `${stem}:${loopName || (sw ? 'switching' : 'loop')}`
  }
  const pinCurrent = () => {
    if (!board || !headline || !shown) return
    const id = pinSeq.current++
    const taken = new Set(pins.map((x) => x.label))
    let label = variantLabel()
    for (let k = 2; taken.has(label); k++) label = `${variantLabel()} #${k}`
    // every view, DC and (if run) HF, so the pinned pane can follow the main view
    const views: Record<string, PinView> = {}
    const hv = hf?.views?.views ?? null
    for (const f of hv ? (['dc', 'hf'] as const) : (['dc'] as const)) {
      const src = f === 'hf' ? hv : null
      for (const k of sw ? (['hot', 'on', 'off'] as const) : (['loop'] as const)) {
        const r = src ? src[k] : sw ? sw[k as ViewKey] : result
        if (r) views[viewKey(f, k)] = { result: r, paths: pathsFor(sw, result, k, src), palette: paletteOf(k) }
      }
    }
    const shownView = viewKey(hfShown ? 'hf' : 'dc', sw ? view : 'loop')
    setPins([...pins, { id, label, boardId: board.id, headline, views, shownKey: shownView }])
  }

  const hoverJ = hover && viewRef.current ? viewRef.current.heatAt(hover.mm[0], hover.mm[1]) : null

  const nets = useMemo(
    () => (board ? board.nets.filter((n) => n.toLowerCase().includes(netFilter.toLowerCase())) : []),
    [board, netFilter],
  )

  const downloadLoop = () => {
    const content =
      loopMode === 'single'
        ? { name: loopName, pads: loopText, components: {} }
        : {
            name: loopName,
            on: { name: 'on', pads: loopToText(loops.on), components: {} },
            off: { name: 'off', pads: loopToText(loops.off), components: {} },
          }
    const blob = new Blob([JSON.stringify(content, null, 2)], {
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
            <span className="board-name" title={board?.source}>
              {board?.source.split(/[\\/]/).pop()}
            </span>
            <label className="btn" title="open another .kicad_pcb (pinned results are kept for comparison)">
              {loading ? 'Loading…' : 'Open…'}
              <input
                type="file"
                accept=".kicad_pcb"
                hidden
                disabled={loading}
                onChange={(e) => {
                  onUpload(e.target.files?.[0])
                  e.target.value = ''
                }}
              />
            </label>
            <button onClick={() => setBoard(null)} title="back to the start page">
              Close
            </button>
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
                {shown && (
                  <span className="small jmax" title="peak current density on this layer">
                    {fmtJ(shown.layers.find((l) => l.name === c.name)?.max_j_a_mm2 ?? 0)}
                  </span>
                )}
              </div>
            ))}
          </section>
        )}

        {board && (
          <section>
            <h2>
              Nets{' '}
              {net && (
                <a className="links" onClick={() => setNet(null)}>
                  clear “{net}”
                </a>
              )}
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
            <div className="row seg-toggle">
              <button className={loopMode === 'single' ? 'on' : ''} onClick={() => setLoopMode('single')}>
                Single loop
              </button>
              <button className={loopMode === 'switching' ? 'on' : ''} onClick={() => setLoopMode('switching')}>
                Switching: on / off
              </button>
            </div>
            {loopMode === 'switching' && (
              <>
                <div className="muted small">
                  Describe the on-state and the off-state current loops, each in the direction the current flows. The
                  hot loop is their difference: what they share (inductor, output cap) cancels.
                </div>
                <div className="row seg-toggle">
                  {(['on', 'off'] as const).map((k) => (
                    <button
                      key={k}
                      className={swTarget === k ? 'on' : ''}
                      onClick={() => setSwTarget(k)}
                      style={{ borderColor: PATH_COLOR[k] }}
                    >
                      {k === 'on' ? 'Edit on-state' : 'Edit off-state'}{' '}
                      {validations[k]?.ok ? '✓' : loops[k].length ? '✖' : ''}
                    </button>
                  ))}
                </div>
              </>
            )}
            <div className="row">
              <button
                className={mode === 'pick' ? 'on' : ''}
                onClick={() => setMode(mode === 'pick' ? 'inspect' : 'pick')}
              >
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
              Click pads in the order the current flows. Pads on the same net are joined by copper automatically; two
              pads of one part are joined through that part. <b>shift+click</b>: another pin of the same terminal (e.g.
              an IC&apos;s GND pins) · <b>ctrl/alt+click</b>: a parallel part (e.g. a second input cap; its other pad
              goes in the matching position of the next node).
            </div>
            <input value={loopName} onChange={(e) => setLoopName(e.target.value)} placeholder="loop name" />
            <textarea
              rows={2}
              value={draft}
              placeholder="e.g. C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2"
              onChange={(e) => {
                setDraft(e.target.value)
                setLoop(loopFromText(e.target.value))
              }}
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
              <label className="small">
                I <input className="num" value={currentA} onChange={(e) => setCurrentA(e.target.value)} /> A
              </label>
              <label className="small" title="raster cell size; empty = automatic">
                cell{' '}
                <input className="num" value={cellMm} placeholder="auto" onChange={(e) => setCellMm(e.target.value)} />{' '}
                mm
              </label>
              <button className="primary" onClick={runSolve} disabled={!canSolve || solving}>
                {solving ? 'Solving…' : loopMode === 'single' ? 'Solve DC' : 'Solve on / off / hot'}
              </button>
            </div>
            {solveError && <div className="err small">{solveError}</div>}
            {stale && <div className="warn small">Results are for an older loop definition — solve again.</div>}
            <div className="row">
              <button onClick={() => navigator.clipboard.writeText(loopText)} disabled={!loop.length}>
                Copy text
              </button>
              <button onClick={downloadLoop} disabled={!canSolve}>
                Download .loop.json
              </button>
            </div>
          </section>
        )}

        {board && (
          <ComparePanel
            pins={pins}
            current={headline && !stale ? { label: variantLabel(), headline } : null}
            onPin={pinCurrent}
            onRemove={(id) => {
              setPins(pins.filter((x) => x.id !== id))
              if (sideBySide === id) setSideBySide(null)
            }}
            sideBySide={sideBySide}
            setSideBySide={setSideBySide}
          />
        )}
        {board && (sw || result?.geometry) && !stale && (
          <HFPanel
            boardId={board.id}
            loops={sw ? [sw.on.loop.pads, sw.off.loop.pads] : [result!.loop.pads]}
            available={fasthenry}
            dcL={sw ? sw.summary.l_hot_geom_nh : result!.geometry!.l_geom_nh}
            pkgL={sw ? sw.summary.l_hot_pkg_nh : result!.geometry!.l_pkg_nh}
            settings={{ current_a: Number(currentA) || 1 }}
            hf={hf}
            setHf={setHf}
            field={field}
            setField={setField}
            dcArea={
              sw
                ? [sw.summary.area_hot_top_mm2, sw.summary.area_hot_vertical_mm2]
                : [result!.geometry!.area_top_mm2, result!.geometry!.area_vertical_mm2]
            }
          />
        )}
        {sw && <SwitchingSummary sw={sw} view={view} setView={setView} />}
        {shown && (
          <Results
            result={shown}
            scaleMode={scaleMode}
            setScaleMode={setScaleMode}
            showHeat={showHeat}
            setShowHeat={setShowHeat}
            showArrows={showArrows}
            setShowArrows={setShowArrows}
            showPath={showPath}
            setShowPath={setShowPath}
            showXsec={showXsec}
            setShowXsec={setShowXsec}
          />
        )}
      </aside>
      <SideResizer />

      <main className={'main' + (shown?.geometry && showXsec ? ' with-xsec' : '') + (sidePin ? ' split' : '')}>
        <canvas ref={canvasRef} className={mode === 'pick' ? 'pick' : ''} />
        {sidePin && (
          <ComparePane
            pin={sidePin}
            want={viewKey(hfShown ? 'hf' : 'dc', sw ? view : 'loop')}
            visible={visible}
            active={active}
            showHeat={showHeat}
            showArrows={showArrows}
            showPath={showPath}
            scaleMode={scaleMode}
            scale={shown?.scale ?? null}
            main={viewRef.current}
            linked={linked}
            setLinked={setLinked}
          />
        )}
        {shown?.geometry && showXsec && (
          <CrossSection result={shown} boardLayers={board?.layers ?? []} hover={pathHover} setHover={setPathHover} />
        )}
        <div className="toolbar">
          <button onClick={() => viewRef.current?.fit()}>Fit</button>
        </div>
        {shown && showHeat && (
          <ColorBar
            result={shown}
            mode={scaleMode}
            layer={active}
            palette={palette}
            view={sw ? view : null}
            source={shown.mode === 'hf' && hf ? `FastHenry ${fmtMHz(hf.freq_hz)} MHz` : 'DC estimate'}
          />
        )}
        <footer className="status">
          {hover && (
            <>
              <span>
                x {hover.mm[0].toFixed(3)} y {hover.mm[1].toFixed(3)} mm
              </span>
              {hover.hit && (
                <span>
                  {hover.hit.kind}
                  {hover.hit.pad &&
                    ` ${hover.hit.pad.id}${hover.hit.pad.pinfunction ? ` (${hover.hit.pad.pinfunction})` : ''}`}
                  {hover.hit.layer && ` on ${hover.hit.layer}`} · net <b>{hover.hit.net || '—'}</b>
                </span>
              )}
              {hoverJ && (
                <span>
                  {active}: {hoverJ.terminal ? 'pad/via (equipotential)' : `|J| ≈ ${fmtJ(hoverJ.j)}`}
                </span>
              )}
            </>
          )}
        </footer>
      </main>
      {!board && <Home loading={loading} error={error} onFile={onUpload} />}
    </div>
  )
}

function ColorBar({
  result,
  mode,
  layer,
  palette,
  view,
  source,
}: {
  result: SolveResult
  mode: ScaleMode
  layer: string
  palette: Palette
  view: ViewKey | null
  source: string
}) {
  const stops = Array.from({ length: 11 }, (_, i) => {
    const [r, g, b] = ramp(i / 10, palette)
    return `rgb(${r},${g},${b}) ${i * 10}%`
  }).join(', ')
  const s = result.scale
  const mid = mode === 'log' ? Math.sqrt(s.j_lo * s.j_hi) : s.j_hi / 2
  return (
    <div className="colorbar">
      <div className="small">
        {view && <b>{view === 'hot' ? 'hot loop (on − off)' : `${view}-state`} · </b>}
        |J| on <b>{layer}</b> · {mode} · I = {result.current_a} A · {source}
      </div>
      <div className="bar" style={{ background: `linear-gradient(to right, ${stops})` }} />
      <div className="ticks small">
        <span>{mode === 'log' ? fmtJ(s.j_lo) : '0'}</span>
        <span>{fmtJ(mid)}</span>
        <span>{fmtJ(s.j_hi)}</span>
      </div>
    </div>
  )
}
