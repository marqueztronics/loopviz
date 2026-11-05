// Cross-section of the loop: x = distance along the current-centroid path, y = height in the
// stackup. Each copper layer is a band whose brightness is the share of the loop current flowing
// in that layer at that point; the white line is the path's height (where the current "is" on
// average), so a return through an inner plane shows as a dip and vias as steep steps.

import { useEffect, useRef } from 'react'
import { layerColor } from './BoardView'
import type { SolveResult } from './types'

interface Props {
  result: SolveResult
  boardLayers: string[]
  hover: number | null
  setHover: (i: number | null) => void
}

const PAD_L = 64
const PAD_R = 12
const PAD_T = 18
const PAD_B = 22

export function CrossSection({ result, boardLayers, hover, setHover }: Props) {
  const ref = useRef<HTMLCanvasElement>(null)
  const g = result.geometry

  useEffect(() => {
    const c = ref.current
    if (!c || !g) return
    const dpr = window.devicePixelRatio || 1
    const W = c.clientWidth
    const H = c.clientHeight
    c.width = Math.round(W * dpr)
    c.height = Math.round(H * dpr)
    const ctx = c.getContext('2d')!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, W, H)

    const pts = g.path
    const first = pts[0]
    const last = pts[pts.length - 1]
    const total = last.s + Math.hypot(first.x - last.x, first.y - last.y, first.z - last.z)
    const zs = g.layers.map((l) => l.z_mm)
    const zMax = Math.max(...zs)
    const zMin = Math.min(...zs)
    const span = Math.max(zMax - zMin, 0.1)
    const X = (s: number) => PAD_L + (s / total) * (W - PAD_L - PAD_R)
    const Y = (z: number) => PAD_T + ((zMax - z) / span) * (H - PAD_T - PAD_B)
    const band = Math.max(4, Math.min(12, (H - PAD_T - PAD_B) / (g.layers.length * 3)))

    // layer bands: dim base + per-point current share
    ctx.font = '11px system-ui, sans-serif'
    ctx.textBaseline = 'middle'
    g.layers.forEach((l, li) => {
      const col = layerColor(l.name, boardLayers.indexOf(l.name))
      const y = Y(l.z_mm)
      ctx.globalAlpha = 0.18
      ctx.fillStyle = col
      ctx.fillRect(PAD_L, y - band / 2, W - PAD_L - PAD_R, band)
      ctx.globalAlpha = 1
      ctx.fillStyle = '#c9d1d9'
      ctx.textAlign = 'right'
      ctx.fillText(l.name, PAD_L - 6, y)
      for (let i = 0; i < pts.length; i++) {
        const sh = pts[i].shares[li] ?? 0
        if (sh <= 0.01) continue
        const s0 = i ? (pts[i - 1].s + pts[i].s) / 2 : 0
        const s1 = i + 1 < pts.length ? (pts[i].s + pts[i + 1].s) / 2 : pts[i].s
        ctx.globalAlpha = Math.min(1, 0.15 + 0.85 * sh)
        ctx.fillStyle = col
        ctx.fillRect(X(s0), y - band / 2, Math.max(1, X(s1) - X(s0)), band)
      }
    })
    ctx.globalAlpha = 1

    // segment boundaries + labels
    ctx.textAlign = 'left'
    ctx.textBaseline = 'top'
    ctx.font = '10px system-ui, sans-serif'
    let prevSeg = -1
    pts.forEach((p) => {
      if (p.seg === prevSeg) return
      prevSeg = p.seg
      const x = X(p.s)
      ctx.strokeStyle = 'rgba(255,255,255,0.25)'
      ctx.setLineDash([3, 3])
      ctx.beginPath()
      ctx.moveTo(x, PAD_T - 6)
      ctx.lineTo(x, H - PAD_B + 4)
      ctx.stroke()
      ctx.setLineDash([])
      const seg = result.segments[p.seg]
      const label = seg ? (seg.kind === 'copper' ? (seg.net ?? '') : seg.refs.join('∥')) : ''
      ctx.fillStyle = seg?.kind === 'copper' ? '#9fd3ff' : '#ffd27f'
      ctx.fillText(label, x + 3, 2)
    })

    // path height
    ctx.strokeStyle = '#ffffff'
    ctx.lineWidth = 1.6
    ctx.beginPath()
    pts.forEach((p, i) => (i ? ctx.lineTo(X(p.s), Y(p.z)) : ctx.moveTo(X(p.s), Y(p.z))))
    ctx.lineTo(X(total), Y(first.z))
    ctx.stroke()

    // axis
    ctx.fillStyle = '#8592a0'
    ctx.textBaseline = 'alphabetic'
    ctx.textAlign = 'left'
    ctx.fillText('0', PAD_L, H - 6)
    ctx.textAlign = 'right'
    ctx.fillText(`${total.toFixed(1)} mm along the loop`, W - PAD_R, H - 6)

    if (hover !== null && pts[hover]) {
      const x = X(pts[hover].s)
      ctx.strokeStyle = '#ff4fd8'
      ctx.lineWidth = 1.5
      ctx.beginPath()
      ctx.moveTo(x, PAD_T - 6)
      ctx.lineTo(x, H - PAD_B + 4)
      ctx.stroke()
    }
  }, [g, result.segments, boardLayers, hover])

  if (!g) return null
  const onMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const c = ref.current!
    const r = c.getBoundingClientRect()
    const pts = g.path
    const last = pts[pts.length - 1]
    const total = last.s + Math.hypot(pts[0].x - last.x, pts[0].y - last.y, pts[0].z - last.z)
    const s = ((e.clientX - r.left - PAD_L) / (r.width - PAD_L - PAD_R)) * total
    let best = 0
    pts.forEach((p, i) => {
      if (Math.abs(p.s - s) < Math.abs(pts[best].s - s)) best = i
    })
    setHover(best)
  }
  const hp = hover !== null ? g.path[hover] : null
  return (
    <div className="xsec">
      <div className="xsec-head small">
        <b>Cross-section along the loop</b>
        <span className="muted"> · band brightness = share of the current in that layer · white = path height</span>
        {hp && (
          <span className="xsec-read">
            s {hp.s.toFixed(1)} mm · z {hp.z.toFixed(3)} mm · current width ≈ {hp.w.toFixed(2)} mm
          </span>
        )}
      </div>
      <canvas ref={ref} onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
    </div>
  )
}
