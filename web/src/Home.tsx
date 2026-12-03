// Start page: the user opens a KiCad board before anything else is shown.

import { useEffect, useState } from 'react'
import { engine, IN_BROWSER, type EngineStatus } from './api'

// synthetic example boards shipped with the browser build (examples/boards in the repo)
const EXAMPLES = [
  { name: 'buck_good', text: 'buck converter, tight layout' },
  { name: 'buck_bad', text: 'the same, loose layout' },
]

interface Props {
  loading: boolean
  error: string | null
  onFile: (f: File) => void
}

export function Home({ loading, error, onFile }: Props) {
  const [over, setOver] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)
  const [eng, setEng] = useState<EngineStatus>(engine.status())
  useEffect(() => {
    setEng(engine.status())
    return engine.subscribe(setEng)
  }, [])

  const openExample = async (name: string) => {
    try {
      const r = await fetch(`${import.meta.env.BASE_URL}examples/${name}.kicad_pcb`)
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
      onFile(new File([await r.blob()], `${name}.kicad_pcb`))
    } catch (e) {
      setLocalError(`could not load the example ${name}: ${e instanceof Error ? e.message : e}`)
    }
  }

  const take = (f: File | undefined) => {
    if (!f) return
    if (!f.name.toLowerCase().endsWith('.kicad_pcb')) {
      setLocalError(`${f.name} is not a KiCad board: choose a .kicad_pcb file`)
      return
    }
    setLocalError(null)
    onFile(f)
  }

  return (
    <div className="home">
      <main className="home-card">
        <h1 className="home-logo" aria-label="loopviz">
          <img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" />
          <span aria-hidden="true">
            loop<span className="home-logo-viz">viz</span>
          </span>
        </h1>
        <p className="home-sub">PCB current-loop visualizer</p>
        <p className="home-text">
          See how current spreads through the copper of a loop you pick, and get its area and an estimated inductance.
          Built for comparing layouts, such as a switching converter's hot loop.
        </p>

        <label
          className={'drop' + (over ? ' over' : '') + (loading ? ' busy' : '')}
          onDragOver={(e) => {
            e.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault()
            setOver(false)
            if (!loading) take(e.dataTransfer.files?.[0])
          }}
        >
          <input
            type="file"
            accept=".kicad_pcb"
            hidden
            disabled={loading}
            onChange={(e) => {
              take(e.target.files?.[0])
              e.target.value = '' // allow choosing the same file again
            }}
          />
          {loading ? (
            <span className="drop-main">
              {IN_BROWSER && eng.state === 'loading'
                ? 'Starting the solver, then loading the board…'
                : 'Loading board…'}
            </span>
          ) : (
            <>
              <span className="drop-main">Drop a .kicad_pcb file here</span>
              <span className="muted">
                or <span className="drop-link">choose a file</span>
              </span>
            </>
          )}
        </label>
        {IN_BROWSER && (
          <div className="home-examples small">
            <span className="muted">No board at hand? Try an example:</span>
            {EXAMPLES.map((x) => (
              <button key={x.name} disabled={loading} title={x.text} onClick={() => openExample(x.name)}>
                {x.name}
              </button>
            ))}
          </div>
        )}
        {IN_BROWSER && eng.state !== 'ready' && (
          <div className={'small home-engine ' + (eng.state === 'failed' ? 'err' : 'muted')}>
            {eng.state === 'failed'
              ? eng.text
              : `${eng.text || 'Starting…'} The first visit downloads about 32 MB; your browser keeps it for next time.`}
          </div>
        )}
        {(localError || error) && <div className="err home-err">{localError || error}</div>}

        <ul className="home-notes muted small">
          <li>KiCad 6 to 10 boards. Refill zones (B) in KiCad before saving: loopviz reads the stored fills.</li>
          <li>
            {IN_BROWSER
              ? 'Runs in your browser: loopviz is Python code running here (Pyodide). Your board is not uploaded anywhere.'
              : 'Runs on this computer: the file goes only to the loopviz server you started (localhost), nowhere else.'}
          </li>
          <li>Every number is an estimate with its assumptions listed next to it, not a field-solver result.</li>
        </ul>
      </main>
    </div>
  )
}
