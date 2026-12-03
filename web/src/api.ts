// The UI's backend. Two implementations of the same calls:
// * the local server (`loopviz serve`, FastAPI over HTTP), with FastHenry when installed;
// * the browser-only build for GitHub Pages (VITE_BACKEND=pyodide): the same Python code runs
//   in a Web Worker with Pyodide, so there is no server and boards stay on the visitor's computer.

import type { FromWorker, ToWorker } from './pyodide.worker'
import type { BoardJ, HFJobJ, LoopValidation, SolveResult, SwitchingResult } from './types'

/** True in the browser-only (Pyodide) build. */
export const IN_BROWSER = import.meta.env.VITE_BACKEND === 'pyodide'

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      msg = (await r.json()).detail ?? msg
    } catch {
      /* not json */
    }
    throw new Error(msg)
  }
  return r.json() as Promise<T>
}

const httpApi = {
  listBoards: () => fetch('/api/boards').then((r) => json<{ id: string; source: string }[]>(r)),
  getBoard: (id: string) => fetch(`/api/boards/${id}`).then((r) => json<BoardJ>(r)),
  uploadBoard: (file: File) =>
    fetch(`/api/boards?filename=${encodeURIComponent(file.name)}`, { method: 'POST', body: file }).then((r) =>
      json<{ id: string }>(r),
    ),
  validateLoop: (id: string, pads: string) =>
    fetch(`/api/boards/${id}/loop/validate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pads }),
    }).then((r) => json<LoopValidation>(r)),
  solve: (id: string, pads: string, settings: Record<string, unknown>) =>
    fetch(`/api/boards/${id}/solve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pads, settings }),
    }).then((r) => json<SolveResult>(r)),
  solveSwitching: (id: string, on: string, off: string, settings: Record<string, unknown>) =>
    fetch(`/api/boards/${id}/solve_switching`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ on: { pads: on, name: 'on' }, off: { pads: off, name: 'off' }, settings }),
    }).then((r) => json<SwitchingResult>(r)),
  capabilities: () => fetch('/api/capabilities').then((r) => json<{ fasthenry: string | null }>(r)),
  /** Starts a FastHenry run in the background; poll it with hfJob. */
  startHF: (
    id: string,
    loops: { pads: string; name: string }[],
    freq_hz: number,
    cell_mm: number,
    settings: Record<string, unknown>,
  ) =>
    fetch(`/api/boards/${id}/hf`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ loops, freq_hz, cell_mm, settings }),
    }).then((r) => json<{ job: string }>(r)),
  hfJob: (job: string) => fetch(`/api/hf/${job}`).then((r) => json<HFJobJ>(r)),
  cancelHF: (job: string) => fetch(`/api/hf/${job}/cancel`, { method: 'POST' }).then((r) => json<unknown>(r)),
}

// ---- browser-only backend (Pyodide in a Web Worker) ----------------------------------------

export interface EngineStatus {
  state: 'idle' | 'loading' | 'ready' | 'failed'
  text: string
}

let worker: Worker | null = null
let seq = 0
const pending = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>()
let engineStatus: EngineStatus = { state: 'idle', text: '' }
const listeners = new Set<(s: EngineStatus) => void>()

/** Starts loading Python and loopviz in the worker (once); later calls wait for it. */
function startEngine(): Worker {
  if (worker) return worker
  worker = new Worker(new URL('./pyodide.worker.ts', import.meta.url), { type: 'module' })
  worker.onmessage = (e: MessageEvent<FromWorker>) => {
    const m = e.data
    if (m.type === 'status') {
      engineStatus = { state: m.state, text: m.text }
      listeners.forEach((f) => f(engineStatus))
      return
    }
    const p = pending.get(m.id)
    if (!p) return
    pending.delete(m.id)
    const out = JSON.parse(m.json)
    if (out.ok) p.resolve(out.value)
    else p.reject(new Error(out.error))
  }
  const base = new URL(import.meta.env.BASE_URL, location.href).href
  worker.postMessage({ type: 'init', base } satisfies ToWorker)
  return worker
}

function call<T>(method: string, args: unknown[], file?: ArrayBuffer): Promise<T> {
  const w = startEngine()
  const id = ++seq
  return new Promise<T>((resolve, reject) => {
    pending.set(id, { resolve: resolve as (v: unknown) => void, reject })
    w.postMessage({ type: 'call', id, method, args, file } satisfies ToWorker, file ? [file] : [])
  })
}

/** The browser engine's loading state (the local server is always 'ready'). */
export const engine = {
  start: () => {
    if (IN_BROWSER) startEngine()
  },
  status: (): EngineStatus => (IN_BROWSER ? engineStatus : { state: 'ready', text: '' }),
  subscribe: (f: (s: EngineStatus) => void) => {
    listeners.add(f)
    return () => {
      listeners.delete(f)
    }
  },
}

const noHF = () => Promise.reject(new Error('FastHenry needs the local version of loopviz'))

const browserApi: typeof httpApi = {
  listBoards: () => call('list_boards', []),
  getBoard: (id) => call('board_json', [id]),
  uploadBoard: async (file) => call('upload', [file.name], await file.arrayBuffer()),
  validateLoop: (id, pads) => call('validate_loop', [id, pads]),
  solve: (id, pads, settings) => call('solve', [id, { pads, settings }]),
  solveSwitching: (id, on, off, settings) =>
    call('solve_switching', [id, { on: { pads: on, name: 'on' }, off: { pads: off, name: 'off' }, settings }]),
  capabilities: () => Promise.resolve({ fasthenry: null }),
  startHF: noHF,
  hfJob: noHF,
  cancelHF: noHF,
}

export const api = IN_BROWSER ? browserApi : httpApi
