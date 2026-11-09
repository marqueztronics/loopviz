// Start page: the user opens a KiCad board before anything else is shown.

import { useState } from 'react'

interface Props {
  loading: boolean
  error: string | null
  onFile: (f: File) => void
}

export function Home({ loading, error, onFile }: Props) {
  const [over, setOver] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)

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
        <h1 className="home-title">loopviz</h1>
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
            <span className="drop-main">Loading board…</span>
          ) : (
            <>
              <span className="drop-main">Drop a .kicad_pcb file here</span>
              <span className="muted">
                or <span className="drop-link">choose a file</span>
              </span>
            </>
          )}
        </label>
        {(localError || error) && <div className="err home-err">{localError || error}</div>}

        <ul className="home-notes muted small">
          <li>KiCad 6 to 10 boards. Refill zones (B) in KiCad before saving: loopviz reads the stored fills.</li>
          <li>
            Runs on this computer: the file goes only to the loopviz server you started (localhost), nowhere else.
          </li>
          <li>Every number is an estimate with its assumptions listed next to it, not a field-solver result.</li>
        </ul>
      </main>
    </div>
  )
}
