import type { BoardJ, HFResultJ, LoopValidation, SolveResult, SwitchingResult } from './types'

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

export const api = {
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
  solveHF: (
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
    }).then((r) => json<HFResultJ>(r)),
}
