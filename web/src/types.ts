// Mirrors src/loopviz/server/serialize.py

export type Rings = number[][] // each ring: flat [x0, y0, x1, y1, ...] in mm

export interface PadJ {
  id: string
  number: string
  net: string
  kind: string
  layers: string[]
  x: number
  y: number
  drill: number | null
  rings: Rings
  pinfunction: string
}

export interface FootprintJ {
  ref: string
  value: string
  side: 'top' | 'bottom'
  x: number
  y: number
  pads: PadJ[]
}

export interface TrackJ {
  net: string
  w: number
  pts: number[]
}

export interface ZoneJ {
  net: string
  rings: Rings
}

export interface ViaJ {
  x: number
  y: number
  d: number
  drill: number
  net: string
  layers: string[]
  type: string
}

export interface CopperLayerJ {
  name: string
  index: number
  thickness_mm: number
  z_mm: number
}

export interface BoardJ {
  id: string
  source: string
  format: string
  version: string
  warnings: string[]
  bounds: [number, number, number, number]
  stackup: {
    board_thickness_mm: number
    copper: CopperLayerJ[]
    dielectrics: { name: string; thickness_mm: number; epsilon_r: number | null; above: string; below: string }[]
    defaults_used: string[]
  }
  layers: string[]
  nets: string[]
  copper: Record<string, { zones: ZoneJ[]; tracks: TrackJ[]; pads: never[] }>
  footprints: FootprintJ[]
  vias: ViaJ[]
  edge: number[][]
}

export interface SegmentJ {
  index: number
  kind: 'copper' | 'component' | 'invalid'
  net: string | null
  refs: string[]
  problem: string | null
}

export interface LoopValidation {
  ok: boolean
  pads?: string
  segments: SegmentJ[]
  error?: string
}
