// Layout-variant comparison: pinned results and their headline numbers.

import type { OverlayPath } from './BoardView'
import type { Palette } from './heatmap'
import type { HFResultJ, SolveResult, SwitchingResult } from './types'

export interface Headline {
  kind: 'loop' | 'switching'
  l_nh: number // the loop's L, or the hot loop's for switching
  area_top_mm2: number
  area_vertical_mm2: number
  r_mohm: number // loop copper R (switching: on-state)
  l_on_nh?: number
  l_off_nh?: number
  l_hf_nh?: number // FastHenry L (incl. packages), if it was run
  hf_freq_mhz?: number
}

/** One drawable view of a pinned result: its field, paths and colour map. */
export interface PinView {
  result: SolveResult
  paths: OverlayPath[]
  palette: Palette
}

/** Key of a view: field and loop view, e.g. "dc:hot", "hf:on", "dc:loop". */
export const viewKey = (field: 'dc' | 'hf', view: string) => `${field}:${view}`

export interface Pin {
  id: number
  label: string
  boardId: string
  headline: Headline
  // every view of the result (DC, and HF if FastHenry was run; hot/on/off for switching),
  // so the pinned pane can show the same view as the main one
  views: Record<string, PinView>
  shownKey: string // the view shown when pinned (fallback)
}

export function headlineOf(
  result: SolveResult | null,
  sw: SwitchingResult | null,
  hf: HFResultJ | null = null,
): Headline | null {
  const h = headlineDC(result, sw)
  if (h && hf) {
    h.l_hf_nh = hf.l_nh + (sw ? sw.summary.l_hot_pkg_nh : (result?.geometry?.l_pkg_nh ?? 0))
    h.hf_freq_mhz = hf.freq_hz / 1e6
  }
  return h
}

function headlineDC(result: SolveResult | null, sw: SwitchingResult | null): Headline | null {
  if (sw) {
    const s = sw.summary
    return {
      kind: 'switching',
      l_nh: s.l_hot_nh,
      area_top_mm2: s.area_hot_top_mm2,
      area_vertical_mm2: s.area_hot_vertical_mm2,
      r_mohm: s.r_on_mohm,
      l_on_nh: s.l_on_nh,
      l_off_nh: s.l_off_nh,
    }
  }
  const g = result?.geometry
  if (!result || !g) return null
  return {
    kind: 'loop',
    l_nh: g.l_total_nh,
    area_top_mm2: g.area_top_mm2,
    area_vertical_mm2: g.area_vertical_mm2,
    r_mohm: result.total_copper_r_mohm,
  }
}

export const METRICS: { key: keyof Headline; label: string; unit: string; digits: number }[] = [
  { key: 'l_nh', label: 'Loop L (hot if switching)', unit: 'nH', digits: 2 },
  { key: 'l_hf_nh', label: 'FastHenry L (same loop)', unit: 'nH', digits: 2 },
  { key: 'area_top_mm2', label: 'Area, top view', unit: 'mm²', digits: 1 },
  { key: 'area_vertical_mm2', label: 'Area, vertical', unit: 'mm²', digits: 2 },
  { key: 'r_mohm', label: 'Copper R (on-state)', unit: 'mΩ', digits: 3 },
  { key: 'l_on_nh', label: 'On-state L', unit: 'nH', digits: 2 },
  { key: 'l_off_nh', label: 'Off-state L', unit: 'nH', digits: 2 },
]
