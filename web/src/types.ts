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

export interface SolveLayerJ {
  name: string
  png: string | null // 8-bit codes: 0 none, 1 pad/via, 2..255 log|J|
  max_j_a_mm2: number
  has_current: boolean
  arrows: number[] // flat [x, y, ux, uy, |J| A/mm², ...]
}

export interface PathPointJ {
  s: number // arc length, mm
  x: number
  y: number
  z: number // height above the board bottom, mm
  w: number // effective conductor width, mm
  seg: number
  shares: number[] // per copper layer (top first): fraction of the current here
}

export interface GeometryJ {
  length_mm: number
  area_top_mm2: number
  area_vertical_mm2: number
  area_vector_mm2: number
  l_geom_nh: number
  l_pkg_nh: number
  l_total_nh: number
  segments: { index: number; length_mm: number; l_nh: number; l_pkg_nh: number }[]
  layers: { name: string; z_mm: number }[]
  path: PathPointJ[] // closed
  warnings: string[]
}

export type ViewKey = 'on' | 'off' | 'hot'

export interface SwitchingResult {
  kind: 'switching'
  on: SolveResult
  off: SolveResult
  hot: SolveResult // geometry null; segments empty
  summary: {
    l_hot_nh: number
    l_hot_geom_nh: number
    l_hot_pkg_nh: number
    l_on_nh: number
    l_off_nh: number
    m_on_off_nh: number
    area_hot_top_mm2: number
    area_hot_vertical_mm2: number
    r_on_mohm: number
    r_off_mohm: number
    hot_components: string[]
    shared_components: string[]
  }
  assumptions: { name: string; text: string }[]
  warnings: string[]
}

export interface HFResultJ {
  kind: 'loop' | 'switching'
  mode: string
  freq_hz: number
  ports: string[]
  z_ohm: [number, number][][]
  r_mohm: number
  l_nh: number // copper only (packages not included)
  r_dc_model_mohm: number
  port_l_nh: number[]
  m_nh: number | null
  cell_mm: number
  nhinc: number
  n_segments: number
  n_filaments: number
  seconds: number
  executable: string
  warnings: string[]
  assumptions: { name: string; text: string }[]
  views?: HFViewsJ | null // HF current field and path per excitation (absent: FastHenry wrote no currents)
}

/** FastHenry's current distribution, drawn like a DC result: 'loop', or 'on' / 'off' / 'hot'. */
export interface HFViewsJ {
  views: Partial<Record<'loop' | ViewKey, SolveResult>>
  warnings: string[]
  area_hot_top_mm2?: number
  area_hot_vertical_mm2?: number
}

/** Which current the board view shows: the DC solve, or FastHenry's at its frequency. */
export type FieldKind = 'dc' | 'hf'

/** Progress of a FastHenry run: the step FastHenry is in (read from its log). */
export interface HFProgressJ {
  steps: string[]
  step: number
  detail: string
  elapsed_s: number
  eta_s: number | null // seconds left, once one port's solve has been timed
}

export interface HFJobJ {
  id: string
  state: 'running' | 'done' | 'error' | 'cancelled'
  progress: HFProgressJ | null
  result: HFResultJ | null
  error: string | null
}

export interface SolveResult {
  mode: 'dc' | 'hf'
  l_hf_nh?: number // 'hf' views: FastHenry's L for this excitation (copper only)
  loop: { name: string; pads: string }
  geometry: GeometryJ | null
  settings: Record<string, unknown>
  assumptions: { name: string; text: string }[]
  warnings: string[]
  stats: { method: string; unknowns: number; seconds: number; residual: number; cell_mm: number }
  current_a: number
  total_copper_r_mohm: number
  copper_loss_mw: number
  segments: {
    index: number
    kind: 'copper' | 'component'
    net: string | null
    refs: string[]
    label: string
    r_mohm: number | null
    is_source: boolean
    branches: { ref: string; current_a: number; share: number }[]
  }[]
  vias: { label: string; kind: string; x: number; y: number; net: string; current_a: number; share: number }[]
  grid: { x0: number; y0: number; h: number; nx: number; ny: number }
  scale: { j_lo: number; j_hi: number; decades: number; unit: string }
  layers: SolveLayerJ[]
}
