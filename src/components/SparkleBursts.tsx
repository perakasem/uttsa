import { useEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'

import { StarburstPixels } from './Sparkles'
import styles from './SparkleBursts.module.css'

/* Not designed: a burst of pixel sparkles wherever the end of Rewards or Profile (or the
 * sign-in card's band) is tapped, flying out from the finger and blinking away. A small
 * reward for scrolling to the bottom; it takes no taps from anything (the bursts ignore the
 * pointer) and does nothing under reduced motion. A tap only: it bursts on release, and not at all once the finger has
 * moved past TAP_SLOP or the browser has taken the touch for a scroll (pointercancel).
 *
 * Renders the area itself (a <footer>, or the element `as` names) with `className`, around
 * `children`; the class must position it. `burstsClassName` can widen the field the bursts
 * fly in past the area, as the sign-in sparkles reach past main's gutter.
 *
 * `autoBursts` also fires that many bursts on its own once mounted, a beat apart at random
 * spots inside the area, as Profile's saving card celebrates each visit. `onInk` draws the
 * sparks in the ground colour and red, for an area on Toronto blue. */

const PER_BURST = 12
// Matches --duration-burst, after which a burst is removed.
const BURST_MS = 800
// Older bursts are dropped past this, so fast tapping cannot pile up hundreds.
const MAX_BURSTS = 6
// How far (px) a finger may wander between press and release and still count as a tap.
const TAP_SLOP = 10
// The automatic bursts: the first after the page has settled in, the rest a beat apart.
const AUTO_FIRST_MS = 125
const AUTO_GAP_MS = 450

type Spark = { angle: number; reach: number; red: boolean; large: boolean; core: boolean }
type Burst = { id: number; left: number; top: number; sparks: Spark[] }

function makeSparks(): Spark[] {
  return Array.from({ length: PER_BURST }, (_, i) => ({
    // Evenly round the circle, each nudged off its slot so the ring is not too neat.
    angle: (360 / PER_BURST) * i + (Math.random() - 0.5) * 24,
    reach: 0.45 + Math.random() * 0.55,
    red: Math.random() < 0.35,
    large: Math.random() < 0.3,
    core: Math.random() < 0.4,
  }))
}

function reducedMotion(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches
}

export function SparkleBursts({
  as: Area = 'footer',
  className = '',
  burstsClassName = '',
  autoBursts = 0,
  onInk = false,
  children,
}: {
  as?: 'footer' | 'div' | 'section'
  className?: string
  burstsClassName?: string
  autoBursts?: number
  onInk?: boolean
  children: ReactNode
}) {
  const [bursts, setBursts] = useState<Burst[]>([])
  const nextId = useRef(0)
  const field = useRef<HTMLDivElement>(null)

  // The press that may become a tap, until it moves too far or is cancelled.
  const press = useRef<{ id: number; x: number; y: number } | null>(null)

  function down(event: PointerEvent<HTMLElement>) {
    if (!event.isPrimary) return
    press.current = { id: event.pointerId, x: event.clientX, y: event.clientY }
  }

  function move(event: PointerEvent<HTMLElement>) {
    const p = press.current
    if (p?.id === event.pointerId && Math.hypot(event.clientX - p.x, event.clientY - p.y) > TAP_SLOP) {
      press.current = null
    }
  }

  function up(event: PointerEvent<HTMLElement>) {
    const p = press.current
    press.current = null
    if (p?.id !== event.pointerId) return
    burst(event)
  }

  function cancel() {
    press.current = null
  }

  function burst(event: PointerEvent<HTMLElement>) {
    if (!field.current) return
    // Placed in percent of the field, which may reach past the area.
    const box = field.current.getBoundingClientRect()
    burstAt(((event.clientX - box.left) / box.width) * 100, ((event.clientY - box.top) / box.height) * 100)
  }

  function burstAt(left: number, top: number) {
    if (reducedMotion()) return
    const added: Burst = { id: nextId.current++, left, top, sparks: makeSparks() }
    setBursts((current) => [...current.slice(-(MAX_BURSTS - 1)), added])
    setTimeout(() => setBursts((current) => current.filter((b) => b.id !== added.id)), BURST_MS)
  }

  useEffect(() => {
    if (autoBursts === 0) return
    const timers = Array.from({ length: autoBursts }, (_, i) =>
      // Kept off the edges, so the whole burst shows.
      setTimeout(() => burstAt(20 + Math.random() * 60, 25 + Math.random() * 50), AUTO_FIRST_MS + i * AUTO_GAP_MS),
    )
    return () => timers.forEach(clearTimeout)
    // Once per mount: each visit to the page.
  }, [])

  return (
    <Area
      className={className}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={cancel}
    >
      {children}
      <div ref={field} aria-hidden="true" className={`${styles.bursts} ${onInk ? styles.onInk : ''} ${burstsClassName}`}>
        {bursts.map((b) => (
          <div key={b.id} className={styles.burst} style={{ left: `${b.left.toFixed(1)}%`, top: `${b.top.toFixed(1)}%` }}>
            {b.sparks.map((s, i) => (
              <svg
                key={i}
                viewBox="0 0 3 3"
                shapeRendering="crispEdges"
                className={`${styles.spark} ${s.red ? styles.red : ''} ${s.large ? styles.large : ''}`}
                style={{ '--angle': `${s.angle.toFixed(1)}deg`, '--reach': s.reach.toFixed(2) } as CSSProperties}
              >
                <StarburstPixels core={s.core} />
              </svg>
            ))}
          </div>
        ))}
      </div>
    </Area>
  )
}
