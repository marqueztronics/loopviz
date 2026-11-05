// Canvas 2D board renderer with zoom/pan, layer visibility, net highlight, hit testing
// and the loop-pick overlay. Geometry is kept in board millimetres (KiCad frame, y down)
// inside cached Path2D objects; only the view transform changes while navigating.

import { codeToJ, ramp, type DecodedLayer } from './heatmap'
import type { BoardJ, GeometryJ, PadJ, Rings, SolveResult } from './types'

const LAYER_COLORS: Record<string, string> = {
  'F.Cu': '#c83434',
  'B.Cu': '#4d7fc4',
  'In1.Cu': '#c2c200',
  'In2.Cu': '#c261c2',
  'In3.Cu': '#4dc2c2',
  'In4.Cu': '#c28f4d',
  'In5.Cu': '#7fc24d',
  'In6.Cu': '#8a6fd0',
}
const FALLBACK_COLORS = ['#d0a060', '#60d0a0', '#a060d0', '#d06090', '#90d060']

export function layerColor(name: string, i = 0): string {
  return LAYER_COLORS[name] ?? FALLBACK_COLORS[i % FALLBACK_COLORS.length]
}

export interface Hit {
  kind: 'pad' | 'via' | 'track' | 'zone'
  net: string
  layer?: string
  pad?: PadJ
  ref?: string
}

export interface LoopOverlay {
  // one entry per loop node; each node has one or more branch terminals (pad id lists)
  nodes: { label: string; pads: string[][] }[]
}

interface LayerPaths {
  zones: Map<string, Path2D>
  tracks: { net: string; w: number; path: Path2D }[]
  pads: Map<string, Path2D>
}

function ringsPath(rings: Rings, into = new Path2D()): Path2D {
  for (const r of rings) {
    if (r.length < 6) continue
    into.moveTo(r[0], r[1])
    for (let i = 2; i < r.length; i += 2) into.lineTo(r[i], r[i + 1])
    into.closePath()
  }
  return into
}

export interface OverlayPath {
  geometry: GeometryJ
  components: Set<number> // segment indices that run through a component (drawn dashed)
  color: string | null
}

export class BoardView {
  private ctx: CanvasRenderingContext2D
  private board: BoardJ | null = null
  private layerPaths = new Map<string, LayerPaths>()
  private padPaths = new Map<string, Path2D>()
  private padById = new Map<string, { pad: PadJ; ref: string }>()
  private viaPaths = new Map<string, Path2D>()
  private drillPath = new Path2D()
  private edgePath = new Path2D()

  // view transform: screen = (mm - offset) * scale   (CSS pixels)
  private scale = 10
  private ox = 0
  private oy = 0
  private raf = 0
  private userMoved = false

  visible = new Set<string>()
  active = 'F.Cu'
  highlightNet: string | null = null
  loop: LoopOverlay = { nodes: [] }
  heat: { result: SolveResult; layers: Map<string, DecodedLayer> } | null = null
  showHeat = true
  showArrows = true
  showPath = true
  /** solved current paths to draw; color null = colour by depth (single-loop view) */
  paths: OverlayPath[] = []
  pathHover: number | null = null // index into paths[0].geometry.path

  onHover: (mm: [number, number], hit: Hit | null) => void = () => {}
  onClick: (mm: [number, number], hit: Hit | null, ev: MouseEvent) => void = () => {}
  /** called after the user zooms or pans (used to keep a side-by-side view in step) */
  onViewChange: () => void = () => {}

  private canvas: HTMLCanvasElement

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas
    this.ctx = canvas.getContext('2d')!
    this.installInput()
    // until the user zooms/pans, keep the board fitted when the canvas size changes
    new ResizeObserver(() => (this.userMoved ? this.requestRender() : this.fit())).observe(canvas)
  }

  setBoard(b: BoardJ) {
    this.board = b
    this.layerPaths.clear()
    this.padPaths.clear()
    this.padById.clear()
    this.viaPaths.clear()
    this.drillPath = new Path2D()
    this.edgePath = new Path2D()
    for (const l of b.layers) {
      const lp: LayerPaths = { zones: new Map(), tracks: [], pads: new Map() }
      const c = b.copper[l]
      for (const z of c.zones) {
        lp.zones.set(z.net, ringsPath(z.rings, lp.zones.get(z.net)))
      }
      for (const t of c.tracks) {
        const p = new Path2D()
        p.moveTo(t.pts[0], t.pts[1])
        for (let i = 2; i < t.pts.length; i += 2) p.lineTo(t.pts[i], t.pts[i + 1])
        lp.tracks.push({ net: t.net, w: t.w, path: p })
      }
      this.layerPaths.set(l, lp)
    }
    for (const fp of b.footprints) {
      for (const pad of fp.pads) {
        const p = ringsPath(pad.rings)
        this.padPaths.set(pad.id + '@' + pad.x + ',' + pad.y, p)
        if (!this.padById.has(pad.id)) this.padById.set(pad.id, { pad, ref: fp.ref })
        for (const l of pad.layers) {
          const lp = this.layerPaths.get(l)
          if (lp) lp.pads.set(pad.net, ringsPath(pad.rings, lp.pads.get(pad.net)))
        }
        if (pad.drill) {
          this.drillPath.moveTo(pad.x + pad.drill / 2, pad.y)
          this.drillPath.arc(pad.x, pad.y, pad.drill / 2, 0, Math.PI * 2)
        }
      }
    }
    for (const v of b.vias) {
      const p = this.viaPaths.get(v.net) ?? new Path2D()
      p.moveTo(v.x + v.d / 2, v.y)
      p.arc(v.x, v.y, v.d / 2, 0, Math.PI * 2)
      this.viaPaths.set(v.net, p)
      this.drillPath.moveTo(v.x + v.drill / 2, v.y)
      this.drillPath.arc(v.x, v.y, v.drill / 2, 0, Math.PI * 2)
    }
    for (const e of b.edge) {
      this.edgePath.moveTo(e[0], e[1])
      for (let i = 2; i < e.length; i += 2) this.edgePath.lineTo(e[i], e[i + 1])
    }
    this.fit()
  }

  viewState(): { scale: number; ox: number; oy: number; moved: boolean } {
    return { scale: this.scale, ox: this.ox, oy: this.oy, moved: this.userMoved }
  }

  setViewState(v: { scale: number; ox: number; oy: number; moved: boolean }) {
    if (this.scale === v.scale && this.ox === v.ox && this.oy === v.oy) return
    this.scale = v.scale
    this.ox = v.ox
    this.oy = v.oy
    this.userMoved = v.moved
    this.requestRender()
  }

  fit() {
    if (!this.board) return
    const [x0, y0, x1, y1] = this.board.bounds
    const w = this.canvas.clientWidth || 800
    const h = this.canvas.clientHeight || 600
    const m = 0.06
    this.scale = Math.min(w / ((x1 - x0) * (1 + 2 * m)), h / ((y1 - y0) * (1 + 2 * m)))
    this.ox = (x0 + x1) / 2 - w / 2 / this.scale
    this.oy = (y0 + y1) / 2 - h / 2 / this.scale
    this.userMoved = false
    this.requestRender()
    this.onViewChange()
  }

  toMM(sx: number, sy: number): [number, number] {
    return [sx / this.scale + this.ox, sy / this.scale + this.oy]
  }

  requestRender() {
    if (this.raf) return
    this.raf = requestAnimationFrame(() => {
      this.raf = 0
      this.render()
    })
  }

  padCenter(id: string): [number, number] | null {
    const e = this.padById.get(id)
    return e ? [e.pad.x, e.pad.y] : null
  }

  // ---- drawing ------------------------------------------------------------------------

  private render() {
    const c = this.canvas
    const dpr = window.devicePixelRatio || 1
    const w = c.clientWidth
    const h = c.clientHeight
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr)
      c.height = Math.round(h * dpr)
    }
    const ctx = this.ctx
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.fillStyle = '#101418'
    ctx.fillRect(0, 0, c.width, c.height)
    const b = this.board
    if (!b) return
    const s = this.scale * dpr
    ctx.setTransform(s, 0, 0, s, -this.ox * s, -this.oy * s)

    // bottom layer first, active layer last
    const order = [...b.layers].reverse().filter((l) => this.visible.has(l) && l !== this.active)
    if (this.visible.has(this.active)) order.push(this.active)
    const hl = this.highlightNet
    for (const l of order) {
      const lp = this.layerPaths.get(l)!
      const color = layerColor(l, b.layers.indexOf(l))
      const heatOn = this.heatVisible()
      const base = heatOn ? (l === this.active ? 0.28 : 0.1) : l === this.active ? 0.85 : 0.45
      const alphaFor = (net: string) => (hl === null ? base : net === hl ? 1 : base * 0.18)
      ctx.fillStyle = color
      ctx.strokeStyle = color
      for (const [net, p] of lp.zones) {
        ctx.globalAlpha = alphaFor(net) * 0.8
        ctx.fill(p, 'evenodd')
      }
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      for (const t of lp.tracks) {
        ctx.globalAlpha = alphaFor(t.net)
        ctx.lineWidth = t.w
        ctx.stroke(t.path)
      }
      ctx.lineWidth = 1 / this.scale
      ctx.strokeStyle = 'rgba(255,255,255,0.55)'
      for (const [net, p] of lp.pads) {
        ctx.globalAlpha = alphaFor(net)
        ctx.fill(p, 'nonzero')
        if (l === this.active) ctx.stroke(p) // pads stand out from pours of the same net
      }
      ctx.strokeStyle = color
      if (hl !== null) {
        // outline the highlighted net so it stands out on every layer
        ctx.globalAlpha = 1
        ctx.strokeStyle = '#ffffff'
        ctx.lineWidth = 1.5 / this.scale
        const z = lp.zones.get(hl)
        if (z) ctx.stroke(z)
        const p = lp.pads.get(hl)
        if (p) ctx.stroke(p)
      }
    }
    // vias
    for (const [net, p] of this.viaPaths) {
      ctx.globalAlpha = hl === null || net === hl ? 0.95 : 0.25
      ctx.fillStyle = '#b8b8b8'
      ctx.fill(p, 'nonzero')
    }
    ctx.globalAlpha = 1
    ctx.fillStyle = '#101418'
    ctx.fill(this.drillPath, 'nonzero')
    ctx.strokeStyle = '#e0d040'
    ctx.lineWidth = 1.2 / this.scale
    ctx.stroke(this.edgePath)

    if (this.heatVisible()) this.drawHeat(ctx)
    if (this.showPath) this.paths.forEach((op, i) => this.drawPath(ctx, op, i === 0))
    this.drawLoop(ctx)
  }

  /** Current-centroid loop path (top view): shaded enclosed area, line coloured by depth
   *  (or in the path's own colour), dashed through components. */
  private drawPath(ctx: CanvasRenderingContext2D, op: OverlayPath, primary: boolean) {
    const g = op.geometry
    const pts = g.path
    if (pts.length < 2) return
    const b = this.board!
    const px = 1 / this.scale
    const zTop = Math.max(...g.layers.map((l) => l.z_mm))
    const comp = op.components
    // enclosed area
    ctx.globalAlpha = op.color ? 0.1 : 0.16
    ctx.fillStyle = op.color ?? '#00ffd0'
    ctx.beginPath()
    pts.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
    ctx.closePath()
    ctx.fill('nonzero')
    // path: halo + line; colour = layer nearest to the path's height, dashed through components
    ctx.globalAlpha = 1
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    const nearest = (z: number) => {
      let best = 0
      g.layers.forEach((l, i) => {
        if (Math.abs(l.z_mm - z) < Math.abs(g.layers[best].z_mm - z)) best = i
      })
      return best
    }
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i]
      const c = pts[(i + 1) % pts.length]
      const through = comp.has(a.seg)
      ctx.setLineDash(through ? [5 * px, 4 * px] : [])
      ctx.strokeStyle = 'rgba(0,0,0,0.75)'
      ctx.lineWidth = 5 * px
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(c.x, c.y)
      ctx.stroke()
      const li = nearest((a.z + c.z) / 2)
      ctx.strokeStyle = op.color
        ? op.color
        : through
          ? '#ffd27f'
          : a.z >= zTop - 1e-3
            ? '#ffffff'
            : layerColor(g.layers[li].name, b.layers.indexOf(g.layers[li].name))
      ctx.lineWidth = 2.5 * px
      ctx.stroke()
    }
    ctx.setLineDash([])
    // direction chevrons every ~1/12 of the length
    const total = pts[pts.length - 1].s
    const step = total / 12
    ctx.fillStyle = op.color ?? '#00ffd0'
    for (let i = 1, next = step / 2; i < pts.length; i++) {
      const a = pts[i - 1]
      const c = pts[i]
      while (c.s >= next && c.s > a.s) {
        const t = (next - a.s) / (c.s - a.s)
        const x = a.x + t * (c.x - a.x)
        const y = a.y + t * (c.y - a.y)
        const ang = Math.atan2(c.y - a.y, c.x - a.x)
        ctx.save()
        ctx.translate(x, y)
        ctx.rotate(ang)
        ctx.beginPath()
        ctx.moveTo(5 * px, 0)
        ctx.lineTo(-4 * px, 4 * px)
        ctx.lineTo(-4 * px, -4 * px)
        ctx.closePath()
        ctx.fill()
        ctx.restore()
        next += step
      }
    }
    if (primary && this.pathHover !== null && pts[this.pathHover]) {
      const p = pts[this.pathHover]
      ctx.strokeStyle = '#ff4fd8'
      ctx.lineWidth = 2.5 * px
      ctx.beginPath()
      ctx.arc(p.x, p.y, 7 * px, 0, Math.PI * 2)
      ctx.stroke()
      if (p.w > 0) {
        ctx.globalAlpha = 0.5
        ctx.beginPath()
        ctx.arc(p.x, p.y, p.w / 2, 0, Math.PI * 2)
        ctx.stroke()
        ctx.globalAlpha = 1
      }
    }
  }

  private drawLoop(ctx: CanvasRenderingContext2D) {
    const nodes = this.loop.nodes
    if (!nodes.length) return
    const px = 1 / this.scale
    // centroid of each node (all its pads)
    const centers: [number, number][] = []
    for (const n of nodes) {
      let sx = 0
      let sy = 0
      let k = 0
      for (const br of n.pads)
        for (const id of br) {
          const c = this.padCenter(id)
          if (c) {
            sx += c[0]
            sy += c[1]
            k++
          }
        }
      centers.push(k ? [sx / k, sy / k] : [NaN, NaN])
    }
    // picked pads
    ctx.globalAlpha = 1
    ctx.lineWidth = 2.5 * px
    ctx.strokeStyle = '#00ffd0'
    for (const n of nodes)
      for (const br of n.pads)
        for (const id of br) {
          const e = this.padById.get(id)
          if (!e) continue
          // all pads sharing this id (e.g. multiple "S" pins)
          for (const [key, p] of this.padPaths) if (key.startsWith(id + '@')) ctx.stroke(p)
        }
    // pick-order preview (straight lines between picked pads; NOT the current path) — hidden once
    // the solved current path is drawn, so the two are not confused
    const solvedPath = this.showPath && this.paths.length > 0
    if (this.heatVisible()) ctx.globalAlpha = 0.25
    if (solvedPath) ctx.globalAlpha = 0
    ctx.setLineDash([6 * px, 4 * px])
    ctx.strokeStyle = 'rgba(0,255,208,0.8)'
    ctx.lineWidth = 1.5 * px
    ctx.beginPath()
    centers.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)))
    if (centers.length > 2) ctx.closePath()
    ctx.stroke()
    ctx.setLineDash([])
    ctx.globalAlpha = 1
    // numbered markers
    const r = 9 * px
    ctx.font = `${11 * px}px system-ui, sans-serif`
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    centers.forEach(([x, y], i) => {
      ctx.fillStyle = '#00ffd0'
      ctx.beginPath()
      ctx.arc(x, y - 1.6 * r, r, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = '#002820'
      ctx.fillText(String(i + 1), x, y - 1.6 * r)
    })
  }

  heatVisible(): boolean {
    return !!this.heat && this.showHeat
  }

  private drawHeat(ctx: CanvasRenderingContext2D) {
    const h = this.heat!
    const g = h.result.grid
    const L = h.layers.get(this.active)
    const px = 1 / this.scale
    if (L) {
      ctx.imageSmoothingEnabled = false
      ctx.globalAlpha = 1
      ctx.drawImage(L.canvas, g.x0, g.y0, g.nx * g.h, g.ny * g.h)
      if (this.showArrows && L.arrows.length) {
        const a = L.arrows
        // arrow spacing in mm from the first two distinct x positions
        let spacing = 0
        for (let i = 5; i < a.length && !spacing; i += 5) if (a[i] !== a[0]) spacing = Math.abs(a[i] - a[0])
        spacing = spacing || 1
        const stride = Math.max(1, Math.ceil(14 / (spacing * this.scale))) // keep >= 14 px apart
        const lo = Math.log10(h.result.scale.j_lo)
        const len = spacing * stride * 0.7
        ctx.lineWidth = 1.3 * px
        for (let i = 0; i < a.length; i += 5) {
          const x = a[i]
          const y = a[i + 1]
          const kx = Math.round((x - g.x0) / spacing)
          const ky = Math.round((y - g.y0) / spacing)
          if (kx % stride || ky % stride) continue
          const t = (Math.log10(Math.max(a[i + 4], 1e-30)) - lo) / h.result.scale.decades
          if (t < 0.5) continue // hide arrows below 1 % of the peak density (4-decade scale)
          ctx.globalAlpha = Math.min(1, 0.25 + t)
          ctx.strokeStyle = '#ffffff'
          const ux = a[i + 2]
          const uy = a[i + 3]
          const x0 = x - (ux * len) / 2
          const y0 = y - (uy * len) / 2
          const x1 = x + (ux * len) / 2
          const y1 = y + (uy * len) / 2
          const hl = Math.min(len * 0.35, 6 * px)
          ctx.beginPath()
          ctx.moveTo(x0, y0)
          ctx.lineTo(x1, y1)
          ctx.moveTo(x1 - hl * (ux - 0.5 * uy), y1 - hl * (uy + 0.5 * ux))
          ctx.lineTo(x1, y1)
          ctx.lineTo(x1 - hl * (ux + 0.5 * uy), y1 - hl * (uy - 0.5 * ux))
          ctx.stroke()
        }
      }
    }
    // vias carrying loop current, coloured by share, labelled when zoomed in
    ctx.globalAlpha = 1
    ctx.font = `${10 * px}px system-ui, sans-serif`
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    for (const v of h.result.vias) {
      if (v.share < 0.005) continue
      const [r, gg, b] = ramp(0.35 + 0.65 * Math.min(1, v.share))
      ctx.strokeStyle = `rgb(${r},${gg},${b})`
      ctx.lineWidth = 2.5 * px
      ctx.beginPath()
      ctx.arc(v.x, v.y, 0.45 + 6 * px, 0, Math.PI * 2)
      ctx.stroke()
      if (this.scale > 12 && v.share >= 0.02) {
        ctx.fillStyle = '#ffffff'
        ctx.fillText(`${(v.share * 100).toFixed(0)}%`, v.x + 0.45 + 9 * px, v.y)
      }
    }
  }

  /** |J| (A/mm²) at a board position on the active layer, or null outside loop copper. */
  heatAt(x: number, y: number): { j: number; terminal: boolean } | null {
    if (!this.heat) return null
    const L = this.heat.layers.get(this.active)
    if (!L) return null
    const g = this.heat.result.grid
    const c = Math.floor((x - g.x0) / g.h)
    const r = Math.floor((y - g.y0) / g.h)
    if (c < 0 || r < 0 || c >= g.nx || r >= g.ny) return null
    const code = L.codes[r * g.nx + c]
    if (code === 0) return null
    return { j: codeToJ(code, this.heat.result.scale), terminal: code === 1 }
  }

  // ---- hit testing --------------------------------------------------------------------

  hitTest(x: number, y: number): Hit | null {
    const b = this.board
    if (!b) return null
    const ctx = this.ctx
    ctx.save()
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    try {
      const order = [this.active, ...b.layers.filter((l) => l !== this.active)].filter((l) => this.visible.has(l))
      // pads first (what the user picks), on visible layers, active layer preferred
      for (const l of order) {
        for (const fp of b.footprints)
          for (const pad of fp.pads) {
            if (!pad.layers.includes(l)) continue
            const p = this.padPaths.get(pad.id + '@' + pad.x + ',' + pad.y)
            if (p && ctx.isPointInPath(p, x, y, 'nonzero'))
              return { kind: 'pad', net: pad.net, layer: l, pad, ref: fp.ref }
          }
      }
      for (const v of b.vias) {
        if (Math.hypot(v.x - x, v.y - y) <= v.d / 2) return { kind: 'via', net: v.net }
      }
      ctx.lineCap = 'round'
      for (const l of order) {
        const lp = this.layerPaths.get(l)!
        for (const t of lp.tracks) {
          ctx.lineWidth = t.w
          if (ctx.isPointInStroke(t.path, x, y)) return { kind: 'track', net: t.net, layer: l }
        }
        for (const [net, p] of lp.zones)
          if (ctx.isPointInPath(p, x, y, 'evenodd')) return { kind: 'zone', net, layer: l }
      }
      return null
    } finally {
      ctx.restore()
    }
  }

  // ---- input --------------------------------------------------------------------------

  private installInput() {
    const c = this.canvas
    let drag: {
      x: number
      y: number
      ox: number
      oy: number
      moved: boolean
    } | null = null
    c.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault()
        const r = c.getBoundingClientRect()
        const [mx, my] = this.toMM(e.clientX - r.left, e.clientY - r.top)
        const f = Math.exp(-e.deltaY * 0.0015)
        this.scale = Math.min(Math.max(this.scale * f, 0.5), 2000)
        this.userMoved = true
        this.ox = mx - (e.clientX - r.left) / this.scale
        this.oy = my - (e.clientY - r.top) / this.scale
        this.requestRender()
        this.onViewChange()
      },
      { passive: false },
    )
    c.addEventListener('mousedown', (e) => {
      drag = {
        x: e.clientX,
        y: e.clientY,
        ox: this.ox,
        oy: this.oy,
        moved: false,
      }
    })
    window.addEventListener('mousemove', (e) => {
      const r = c.getBoundingClientRect()
      if (drag) {
        const dx = e.clientX - drag.x
        const dy = e.clientY - drag.y
        if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true
        if (drag.moved) {
          this.ox = drag.ox - dx / this.scale
          this.oy = drag.oy - dy / this.scale
          this.userMoved = true
          this.requestRender()
          this.onViewChange()
        }
        return
      }
      if (e.target !== c) return
      const mm = this.toMM(e.clientX - r.left, e.clientY - r.top)
      this.onHover(mm, this.hitTest(mm[0], mm[1]))
    })
    window.addEventListener('mouseup', (e) => {
      if (!drag) return
      const wasDrag = drag.moved
      drag = null
      if (wasDrag || e.target !== c || e.button !== 0) return
      const r = c.getBoundingClientRect()
      const mm = this.toMM(e.clientX - r.left, e.clientY - r.top)
      this.onClick(mm, this.hitTest(mm[0], mm[1]), e)
    })
  }
}
