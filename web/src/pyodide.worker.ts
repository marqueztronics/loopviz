// Browser-only backend: runs loopviz's Python code in this Web Worker with Pyodide (CPython
// compiled to WebAssembly), so the static site needs no server and boards never leave the
// visitor's computer. It answers the same requests as the local server, with the same code
// (loopviz.server.core.Session). Used by the GitHub Pages build (VITE_BACKEND=pyodide).

// Pyodide and its numpy / scipy / shapely / Pillow builds come from the jsDelivr CDN, pinned
// to one release. Its Python version must match what loopviz supports (>= 3.11).
const PYODIDE_URL = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/'
const PACKAGES = ['numpy', 'scipy', 'shapely', 'pillow']
// Session methods the UI may call (nothing else is reachable from a message)
const METHODS = new Set(['list_boards', 'board_json', 'upload', 'validate_loop', 'solve', 'solve_switching'])

// the small part of Pyodide's API used here (its types are not a dependency)
interface Pyodide {
  loadPackage(names: string[], opts?: { messageCallback?: (m: string) => void }): Promise<unknown>
  unpackArchive(buffer: ArrayBuffer, format: string, opts?: { extractDir?: string }): void
  runPython(code: string): unknown
  globals: { get(name: string): (...args: unknown[]) => string }
  FS: { writeFile(path: string, data: Uint8Array): void }
}

export type ToWorker =
  { type: 'init'; base: string } | { type: 'call'; id: number; method: string; args: unknown[]; file?: ArrayBuffer }
export type FromWorker =
  | { type: 'status'; state: 'loading' | 'ready' | 'failed'; text: string }
  // json: {"ok": true, "value": ...} or {"ok": false, "status": 4xx/5xx, "error": "..."}
  | { type: 'result'; id: number; json: string }

const post = (m: FromWorker) => self.postMessage(m)
const status = (state: 'loading' | 'ready' | 'failed', text: string) => post({ type: 'status', state, text })

// Python side of a call: JSON in, JSON out; ApiError becomes a status + message for the UI
const DISPATCH = `
import json, traceback
from loopviz.server.core import ApiError, Session

_session = Session()

def _call(method, args_json):
    args = json.loads(args_json)
    try:
        if method == "upload":  # the file was written to /tmp/upload by the worker
            with open("/tmp/upload", "rb") as f:
                value = _session.upload(f.read(), *args)
        else:
            value = getattr(_session, method)(*args)
        return json.dumps({"ok": True, "value": value})
    except ApiError as e:
        return json.dumps({"ok": False, "status": e.status, "error": e.detail})
    except Exception as e:
        traceback.print_exc()
        return json.dumps({"ok": False, "status": 500, "error": f"{type(e).__name__}: {e}"})
`

let ready: Promise<(method: string, args: string) => string> | null = null

async function init(base: string): Promise<(method: string, args: string) => string> {
  status('loading', 'Downloading Python (Pyodide)…')
  const { loadPyodide } = await import(/* @vite-ignore */ PYODIDE_URL + 'pyodide.mjs')
  const py: Pyodide = await loadPyodide({ indexURL: PYODIDE_URL })
  pyodide = py
  status('loading', 'Downloading numpy, scipy, shapely and Pillow…')
  await py.loadPackage(PACKAGES, { messageCallback: () => {} })
  status('loading', 'Loading loopviz…')
  // the loopviz package, zipped by scripts/pack_py.py; the manifest names the current zip
  const manifest = await fetch(new URL('py/manifest.json', base), { cache: 'no-cache' }).then((r) => r.json())
  const zip = await fetch(new URL('py/' + manifest.zip, base)).then((r) => {
    if (!r.ok) throw new Error(`could not download the loopviz package (${r.status})`)
    return r.arrayBuffer()
  })
  py.unpackArchive(zip, 'zip', { extractDir: '/home/pyodide' }) // the working directory, on sys.path
  py.runPython(DISPATCH)
  const call = py.globals.get('_call')
  status('ready', `Ready: loopviz ${manifest.version} running in your browser`)
  return (method, args) => call(method, args)
}

let pyodide: Pyodide | null = null // for writing uploaded files

self.onmessage = async (e: MessageEvent<ToWorker>) => {
  const m = e.data
  if (m.type === 'init') {
    ready ??= init(m.base)
    ready.catch((err) => status('failed', `Could not start the solver in this browser: ${err}`))
    return
  }
  const fail = (error: string) =>
    post({ type: 'result', id: m.id, json: JSON.stringify({ ok: false, status: 500, error }) })
  if (!ready) return fail('the solver was not started')
  try {
    const call = await ready
    if (!METHODS.has(m.method)) return fail(`unknown request ${m.method}`)
    if (m.file) pyodide!.FS.writeFile('/tmp/upload', new Uint8Array(m.file))
    post({ type: 'result', id: m.id, json: call(m.method, JSON.stringify(m.args)) })
  } catch (err) {
    fail(String(err))
  }
}
