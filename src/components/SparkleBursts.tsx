import { useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'

import { StarburstPixels } from './Sparkles'
import styles from './SparkleBursts.module.css'

/* Not designed: a burst of pixel sparkles wherever the end of Rewards or Profile is tapped,
 * flying out from the finger and blinking away. A small reward for scrolling to the bottom;
 * it takes no taps from anything (the bursts ignore the pointer) and does nothing under
 * reduced motion.
 *
 * Renders the area itself (a <footer>, or the element `as` names) with `className`, around
 * `children`; the class must position it. `burstsClassName` can widen the field the bursts
 * fly in past the area, as the sign-in sparkles reach past main's gutter. */

const PER_BURST = 12
// Matches --duration-burst, after which a burst is removed.
const BURST_MS = 800
// Older bursts are dropped past this, so fast tapping cannot pile up hundreds.
const MAX_BURSTS = 6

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
  children,
}: {
  as?: 'footer' | 'div'
  className?: string
  burstsClassName?: string
  children: ReactNode
}) {
  const [bursts, setBursts] = useState<Burst[]>([])
  const nextId = useRef(0)
  const field = useRef<HTMLDivElement>(null)

  function burst(event: PointerEvent<HTMLElement>) {
    if (reducedMotion() || !field.current) return
    // Placed in percent of the field, which may reach past the area.
    const box = field.current.getBoundingClientRect()
    const added: Burst = {
      id: nextId.current++,
      left: ((event.clientX - box.left) / box.width) * 100,
      top: ((event.clientY - box.top) / box.height) * 100,
      sparks: makeSparks(),
    }
    setBursts((current) => [...current.slice(-(MAX_BURSTS - 1)), added])
    setTimeout(() => setBursts((current) => current.filter((b) => b.id !== added.id)), BURST_MS)
  }

  return (
    <Area className={className} onPointerDown={burst}>
      {children}
      <div ref={field} aria-hidden="true" className={`${styles.bursts} ${burstsClassName}`}>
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
