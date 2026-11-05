// Heatmap decoding and colouring. Codes come from src/loopviz/server/results.py:
// 0 = no loop copper, 1 = pad/via (equipotential), 2..255 = log10|J| over `decades` decades.

import type { SolveResult } from './types'

type Stops = [number, [number, number, number]][]

// Dark-to-bright ramps. "inferno" (inferno-like key points) for single loops and the hot loop;
// on-state and off-state currents get their own hue so the three views are never confused.
const PALETTES: Record<Palette, Stops> = {
  inferno: [
    [0.0, [20, 11, 52]],
    [0.2, [85, 15, 109]],
    [0.4, [158, 42, 99]],
    [0.6, [216, 69, 54]],
    [0.8, [250, 145, 20]],
    [1.0, [252, 255, 164]],
  ],
  blue: [
    [0.0, [8, 18, 52]],
    [0.3, [22, 64, 150]],
    [0.6, [40, 140, 225]],
    [0.85, [130, 210, 255]],
    [1.0, [235, 250, 255]],
  ],
  green: [
    [0.0, [8, 34, 20]],
    [0.3, [18, 96, 48]],
    [0.6, [60, 170, 70]],
    [0.85, [170, 225, 95]],
    [1.0, [245, 255, 205]],
  ],
}

export type Palette = 'inferno' | 'blue' | 'green'

export function ramp(t: number, palette: Palette = 'inferno'): [number, number, number] {
  const STOPS = PALETTES[palette]
  t = Math.min(1, Math.max(0, t))
  for (let i = 1; i < STOPS.length; i++) {
    const [t1, c1] = STOPS[i]
    const [t0, c0] = STOPS[i - 1]
    if (t <= t1) {
      const u = (t - t0) / (t1 - t0)
      return [0, 1, 2].map((k) => Math.round(c0[k] + u * (c1[k] - c0[k]))) as [number, number, number]
    }
  }
  return STOPS[STOPS.length - 1][1]
}

export type ScaleMode = 'log' | 'linear'

/** |J| (A/mm²) represented by a code */
export function codeToJ(code: number, s: SolveResult['scale']): number {
  if (code < 2) return 0
  const lo = Math.log10(s.j_lo)
  return Math.pow(10, lo + ((code - 2) / 253) * s.decades)
}

type Scale = SolveResult['scale']

/** colour table for codes encoded on scale `s`, displayed on scale `disp` (another result's, to compare) */
function lut(mode: ScaleMode, s: Scale, palette: Palette, disp: Scale = s): Uint8ClampedArray {
  const out = new Uint8ClampedArray(256 * 4)
  for (let c = 2; c < 256; c++) {
    const j = codeToJ(c, s)
    const t = Math.min(1, Math.max(0, mode === 'log' ? Math.log10(j / disp.j_lo) / disp.decades : j / disp.j_hi))
    const [r, g, b] = ramp(t, palette) // log: position in the decades; linear: fraction of max
    out.set([r, g, b, 235], c * 4)
  }
  out.set([215, 215, 215, 200], 4) // code 1: pads/vias
  return out
}

export interface DecodedLayer {
  codes: Uint8Array
  canvas: HTMLCanvasElement
  arrows: number[]
  maxJ: number
}

async function decodePng(b64: string): Promise<{ w: number; h: number; codes: Uint8Array }> {
  // createImageBitmap rather than <img>.decode(): the latter can stall while the page is in the background
  const bytes = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0))
  const img = await createImageBitmap(new Blob([bytes], { type: 'image/png' }), {
    premultiplyAlpha: 'none',
    colorSpaceConversion: 'none',
  })
  const c = document.createElement('canvas')
  c.width = img.width
  c.height = img.height
  const ctx = c.getContext('2d', { willReadFrequently: true })!
  ctx.drawImage(img, 0, 0)
  const d = ctx.getImageData(0, 0, c.width, c.height).data
  const codes = new Uint8Array(c.width * c.height)
  for (let i = 0; i < codes.length; i++) codes[i] = d[i * 4]
  img.close()
  return { w: c.width, h: c.height, codes }
}

export async function decodeResult(r: SolveResult): Promise<Map<string, DecodedLayer>> {
  const out = new Map<string, DecodedLayer>()
  for (const L of r.layers) {
    if (!L.png) continue
    const { w, h, codes } = await decodePng(L.png)
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    out.set(L.name, { codes, canvas, arrows: L.arrows, maxJ: L.max_j_a_mm2 })
  }
  return out
}

export function colorize(
  layers: Map<string, DecodedLayer>,
  r: SolveResult,
  mode: ScaleMode,
  palette: Palette = 'inferno',
  display?: Scale,
) {
  const table = lut(mode, r.scale, palette, display)
  for (const L of layers.values()) {
    const ctx = L.canvas.getContext('2d')!
    const img = ctx.createImageData(L.canvas.width, L.canvas.height)
    const d = img.data
    for (let i = 0; i < L.codes.length; i++) {
      const c = L.codes[i]
      if (c === 0) continue
      d[i * 4] = table[c * 4]
      d[i * 4 + 1] = table[c * 4 + 1]
      d[i * 4 + 2] = table[c * 4 + 2]
      d[i * 4 + 3] = table[c * 4 + 3]
    }
    ctx.putImageData(img, 0, 0)
  }
}
