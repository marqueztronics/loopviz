import type { BoardJ, LoopValidation, SolveResult } from './types'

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
}
