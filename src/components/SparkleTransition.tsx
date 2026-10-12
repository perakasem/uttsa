import { createContext, memo, useCallback, useContext, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import { StarburstPixels } from './Sparkles'
import styles from './SparkleTransition.module.css'

/* Not designed: the scan transition, card to bill prompt. Pixel sparkles crowd the screen,
 * blue, red and white, coming faster and faster until they all but cover it; at the peak
 * the screen underneath changes; then they thin out steadily, and a few stragglers keep
 * blinking in and out, less and less often, until the last one.
 *
 * It sits above the routes, so the same sparkles carry across the change: the card can
 * unmount at the peak while they stay. `play(onPeak)` starts it and calls `onPeak` at the
 * peak, where the caller navigates. Under reduced motion there is no transition: `onPeak`
 * runs at once. */

const CROWD = 800
const STRAGGLERS = 36
const RAMP_MS = 700
// The crowd thins over this long after the peak.
const DROP_MS = 1700
// The stragglers arrive over this long after the peak, each lit up to STRAGGLER_LIT_MS.
const TAIL_MS = 1800
const STRAGGLER_LIT_MS = 420
const TOTAL_MS = RAMP_MS + TAIL_MS + STRAGGLER_LIT_MS

type Play = (onPeak: () => void) => void

const SparkleTransitionContext = createContext<Play>((onPeak) => onPeak())

export function useSparkleTransition(): Play {
  return useContext(SparkleTransitionContext)
}

type Run = { key: number; onPeak: () => void; onDone: () => void }

export function SparkleTransitionProvider({ children }: { children: ReactNode }) {
  const [run, setRun] = useState<Run | null>(null)
  const playing = useRef(false)

  const play = useCallback<Play>((onPeak) => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      onPeak()
      return
    }
    // One at a time: a second call mid-run is ignored, its peak never comes.
    if (playing.current) return
    playing.current = true
    setRun({
      // A new key per run, so a second run places fresh sparkles.
      key: Date.now(),
      onPeak,
      onDone: () => {
        playing.current = false
        setRun(null)
      },
    })
  }, [])

  return (
    <SparkleTransitionContext.Provider value={play}>
      {children}
      {run && <Overlay key={run.key} onPeak={run.onPeak} onDone={run.onDone} />}
    </SparkleTransitionContext.Provider>
  )
}

type Sparkle = {
  left: number
  top: number
  colour: 'ink' | 'accent' | 'light'
  large: boolean
  core: boolean
  // When it comes on and goes out, in milliseconds from the start.
  on: number
  off: number
  flickerMs: number
  flickerDelayMs: number
}

// White shows on the card and on the other sparkles; blue and red on the light ground.
function pick(): Sparkle['colour'] {
  const r = Math.random()
  return r < 0.4 ? 'ink' : r < 0.7 ? 'accent' : 'light'
}

function placeSparkles(): Sparkle[] {
  const crowd = Array.from({ length: CROWD }, () => ({
    // A cube root bunches the arrivals hard against the peak, so the last few hundred
    // milliseconds flood the screen. Every one has arrived by the peak and none leaves
    // before it, so the peak is the densest moment. After it the crowd thins fast at
    // first and slower as it goes (the power bunches departures towards the peak): half
    // are gone in under a third of DROP_MS, and the rest ease out into the stragglers
    // over the remainder, with no sudden drop and no long even stretch.
    on: RAMP_MS * 0.97 * Math.cbrt(Math.random()),
    off: RAMP_MS + DROP_MS * Math.random() ** 1.8,
  }))
  const stragglers = Array.from({ length: STRAGGLERS }, () => {
    // Squaring puts most arrivals early in the tail and ever fewer towards its end, so
    // they come less and less often. Each is lit briefly, and more briefly later on.
    const t = Math.random() ** 2
    const on = RAMP_MS + TAIL_MS * t
    return { on, off: on + STRAGGLER_LIT_MS * (1 - 0.5 * t) * (0.5 + 0.5 * Math.random()) }
  })
  return [...crowd, ...stragglers].map(({ on, off }) => {
    const flickerMs = 400 + Math.random() * 500
    return {
      left: Math.random() * 100,
      top: Math.random() * 100,
      colour: pick(),
      large: Math.random() < 0.75,
      core: Math.random() < 0.5,
      on,
      off,
      flickerMs,
      flickerDelayMs: Math.random() * flickerMs,
    }
  })
}

// Memoised: its props are fixed for the run, so nothing above it re-renders it mid-run.
const Overlay = memo(function Overlay({ onPeak, onDone }: { onPeak: () => void; onDone: () => void }) {
  const [sparkles] = useState(placeSparkles)
  const root = useRef<HTMLDivElement>(null)

  // Every sparkle's on and off, started together, with the peak and the end timed from the
  // moment they actually start. Building several hundred sparkles takes a moment; a clock
  // started before that would change the screen ahead of the peak and remove the overlay
  // with sparkles still lit.
  useLayoutEffect(() => {
    const slots = Array.from(root.current!.children) as HTMLElement[]
    const animations = slots.map((slot, i) => {
      const { on, off } = sparkles[i]!
      // On and off in a single step each, like a pixel.
      return slot.animate(
        [
          { opacity: 0, offset: 0 },
          { opacity: 0, offset: on / TOTAL_MS },
          { opacity: 1, offset: on / TOTAL_MS + 0.0005 },
          { opacity: 1, offset: off / TOTAL_MS },
          { opacity: 0, offset: Math.min(off / TOTAL_MS + 0.0005, 1) },
          { opacity: 0, offset: 1 },
        ],
        { duration: TOTAL_MS, fill: 'forwards' },
      )
    })
    let peak: ReturnType<typeof setTimeout> | undefined
    let done: ReturnType<typeof setTimeout> | undefined
    let cancelled = false
    void animations[0]!.ready.then(() => {
      if (cancelled) return
      peak = setTimeout(onPeak, RAMP_MS)
      done = setTimeout(onDone, TOTAL_MS)
    })
    return () => {
      cancelled = true
      clearTimeout(peak)
      clearTimeout(done)
      animations.forEach((a) => a.cancel())
    }
  }, [sparkles, onPeak, onDone])

  return (
    <div ref={root} aria-hidden="true" className={styles.overlay}>
      {sparkles.map((s, i) => (
        <span
          key={i}
          className={styles.slot}
          style={{
            left: `${s.left.toFixed(1)}%`,
            top: `${s.top.toFixed(1)}%`,
            // As in Sparkles: one placed at 100% sits flush inside the edge.
            transform: `translate(-${s.left.toFixed(1)}%, -${s.top.toFixed(1)}%)`,
          }}
        >
          <svg
            viewBox="0 0 3 3"
            shapeRendering="crispEdges"
            className={`${styles.sparkle} ${styles[s.colour]} ${s.large ? styles.large : ''}`}
            style={{
              animationDuration: `${Math.round(s.flickerMs)}ms`,
              animationDelay: `-${Math.round(s.flickerDelayMs)}ms`,
            }}
          >
            <StarburstPixels core={s.core} />
          </svg>
        </span>
      ))}
    </div>
  )
})
