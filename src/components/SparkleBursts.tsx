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
 * `autoBursts` also fires that many bursts on its own once mounted (or `autoTimes`, a show
 * from burstSchedule), a beat apart at random
 * spots inside the area, as Profile's saving card celebrates each visit. `onInk` draws the
 * sparks in the ground colour and red, for an area on Toronto blue. */

const PER_BURST = 12
// Matches --duration-burst, after which a burst is removed.
const BURST_MS = 800
// Older bursts are dropped past this, so fast tapping cannot pile up hundreds. Enough for a
// show of volleys (the card's welcome) to keep every burst to its end.
const MAX_BURSTS = 12
// How far (px) a finger may wander between press and release and still count as a tap.
const TAP_SLOP = 10
// The automatic bursts: the first after the page has settled in, the rest a beat apart.
const AUTO_FIRST_MS = 125
const AUTO_GAP_MS = 450

/** A show's schedule: when each burst goes off, in ms from mount, one list per volley.
 *  `waves` is how many go off together at each step (3, 3, 2, 2, 1: volleys easing to single
 *  bursts); the first step is after the page settles, and each gap is `ease` times the one
 *  before, so the show slows as it thins. A volley's bursts are a few ms apart, not quite in
 *  unison. Grouped, so something can follow part of the show (burstsFadeMs on the volleys
 *  before it); autoTimes takes them flattened. */
export function burstSchedule(waves: readonly number[], firstGapMs: number, ease: number): number[][] {
  const volleys: number[][] = []
  let at = AUTO_FIRST_MS
  let gap = firstGapMs
  for (const size of waves) {
    volleys.push(Array.from({ length: size }, (_, i) => Math.round(at + i * 60 + Math.random() * 40)))
    at += gap
    gap *= ease
  }
  return volleys
}

/** When a show starts to go: its last burst beginning to blink out (sparks hold full until
 *  70% of --duration-burst, SparkleBursts.module.css). For timing something to follow it, as
 *  the card's first turn after setup does. */
export function burstsFadeMs(times: readonly number[]): number {
  return Math.max(...times) + BURST_MS * 0.7
}

type Spark = { angle: number; reach: number; red: boolean; light: boolean; large: boolean; core: boolean }
type Burst = { id: number; left: number; top: number; sparks: Spark[] }

/* `withLight`: some sparks off-white too (a third of the ones that are not red). */
function makeSparks(withLight = false): Spark[] {
  return Array.from({ length: PER_BURST }, (_, i) => ({
    // Evenly round the circle, each nudged off its slot so the ring is not too neat.
    angle: (360 / PER_BURST) * i + (Math.random() - 0.5) * 24,
    reach: 0.45 + Math.random() * 0.55,
    red: Math.random() < 0.35,
    light: withLight && Math.random() < 0.35,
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
  autoTimes,
  autoSpread = false,
  withLight = false,
  tapBursts = true,
  onInk = false,
  children,
}: {
  as?: 'footer' | 'div' | 'section'
  className?: string
  burstsClassName?: string
  autoBursts?: number
  /** A show instead of `autoBursts`: when each burst goes off (burstSchedule). */
  autoTimes?: readonly number[]
  /** Automatic bursts land anywhere in the field, out to near its edges, not only its
   *  middle: for a field that is the whole screen. */
  autoSpread?: boolean
  /** Off-white sparks among the blue and red, as the card's welcome has. */
  withLight?: boolean
  /** False: only the automatic bursts, none where the area is tapped (the card's welcome,
   *  where a tap is for the card). */
  tapBursts?: boolean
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
    const added: Burst = { id: nextId.current++, left, top, sparks: makeSparks(withLight) }
    setBursts((current) => [...current.slice(-(MAX_BURSTS - 1)), added])
    setTimeout(() => setBursts((current) => current.filter((b) => b.id !== added.id)), BURST_MS)
  }

  useEffect(() => {
    const times = autoTimes ?? Array.from({ length: autoBursts }, (_, i) => AUTO_FIRST_MS + i * AUTO_GAP_MS)
    if (times.length === 0) return
    // Kept off the edges, so the whole burst shows: the middle of the field, or with
    // autoSpread nearly all of it.
    const place = autoSpread
      ? () => burstAt(6 + Math.random() * 88, 6 + Math.random() * 88)
      : () => burstAt(20 + Math.random() * 60, 25 + Math.random() * 50)
    const timers = times.map((at) => setTimeout(place, at))
    return () => timers.forEach(clearTimeout)
    // Once per mount: each visit to the page.
  }, [])

  return (
    <Area
      className={className}
      onPointerDown={tapBursts ? down : undefined}
      onPointerMove={tapBursts ? move : undefined}
      onPointerUp={tapBursts ? up : undefined}
      onPointerCancel={tapBursts ? cancel : undefined}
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
                className={`${styles.spark} ${s.red ? styles.red : s.light ? styles.light : ''} ${s.large ? styles.large : ''}`}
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
