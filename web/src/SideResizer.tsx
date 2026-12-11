// Drag handle on the sidebar's right edge: drag it (or focus it and use the arrow keys) to change
// the sidebar's width; double-click resets it. The width is remembered in this browser only, and
// applied through the --side-w CSS variable that .side's width reads.

import { useEffect, useState } from 'react'

const KEY = 'loopviz.sideWidth'
const SIDE_DEFAULT = 320
const MIN = 260
const maxWidth = () => Math.max(MIN, Math.min(900, Math.round(window.innerWidth * 0.6)))
const clamp = (w: number) => Math.min(maxWidth(), Math.max(MIN, Math.round(w)))

function stored(): number {
  try {
    const v = Number(localStorage.getItem(KEY))
    return v ? clamp(v) : SIDE_DEFAULT
  } catch {
    return SIDE_DEFAULT // storage blocked (private window): not remembered
  }
}

function save(w: number) {
  try {
    localStorage.setItem(KEY, String(w))
  } catch {
    // not remembered
  }
}

export function SideResizer() {
  const [width, setWidth] = useState(stored)
  const [drag, setDrag] = useState(false)
  useEffect(() => {
    document.documentElement.style.setProperty('--side-w', `${width}px`)
  }, [width])
  // a narrower window can make the stored width too wide
  useEffect(() => {
    const f = () => setWidth((w) => clamp(w))
    window.addEventListener('resize', f)
    return () => window.removeEventListener('resize', f)
  }, [])
  const set = (w: number) => {
    const c = clamp(w)
    setWidth(c)
    save(c)
  }
  // the sidebar starts at the window's left edge, so the pointer's x is the new width
  return (
    <div
      className={'side-resize' + (drag ? ' drag' : '')}
      role="separator"
      aria-orientation="vertical"
      aria-label="panel width"
      aria-valuenow={width}
      aria-valuemin={MIN}
      aria-valuemax={maxWidth()}
      tabIndex={0}
      title="drag to resize the panel; double-click to reset"
      onPointerDown={(e) => {
        e.preventDefault()
        e.currentTarget.setPointerCapture(e.pointerId)
        setDrag(true)
      }}
      onPointerMove={(e) => {
        if (drag) setWidth(clamp(e.clientX))
      }}
      onPointerUp={(e) => {
        if (!drag) return
        setDrag(false)
        set(e.clientX)
      }}
      onDoubleClick={() => set(SIDE_DEFAULT)}
      onKeyDown={(e) => {
        const d = e.key === 'ArrowLeft' ? -20 : e.key === 'ArrowRight' ? 20 : 0
        if (d) {
          e.preventDefault()
          set(width + d)
        }
      }}
    />
  )
}
