import { useState } from 'react'

import styles from './Sparkles.module.css'

/* Not designed: pixel sparkles, the sign-in background, also behind the logo at the end of
 * Rewards and Profile. Each is a four-pixel starburst (one pixel either side of an empty
 * centre, a few with the centre lit), in the brand's blue and red, blinking on its own
 * clock. Placed at random once per mount; decorative, and still and faint under reduced
 * motion. Fills its nearest positioned ancestor, behind that ancestor's content when the
 * ancestor isolates (z-index -1); `className` adjusts the extent. */
type Sparkle = { left: number; top: number; red: boolean; large: boolean; core: boolean; delay: number; period: number }

function placeSparkles(count: number): Sparkle[] {
  return Array.from({ length: count }, () => ({
    left: Math.random() * 100,
    top: Math.random() * 100,
    red: Math.random() < 0.35,
    large: Math.random() < 0.3,
    core: Math.random() < 0.25,
    delay: Math.random() * 4000,
    period: 2400 + Math.random() * 2600,
  }))
}

export function Sparkles({ count, className = '' }: { count: number; className?: string }) {
  const [sparkles] = useState(() => placeSparkles(count))
  return (
    <div aria-hidden="true" className={`${styles.sparkles} ${className}`}>
      {sparkles.map((s, i) => (
        <svg
          key={i}
          viewBox="0 0 3 3"
          shapeRendering="crispEdges"
          className={`${styles.sparkle} ${s.red ? styles.red : ''} ${s.large ? styles.large : ''}`}
          style={{
            left: `${s.left.toFixed(1)}%`,
            top: `${s.top.toFixed(1)}%`,
            // Pulled back by the same share of its own size, so one placed at 100% sits
            // flush inside the edge rather than hanging over it and being clipped.
            transform: `translate(-${s.left.toFixed(1)}%, -${s.top.toFixed(1)}%)`,
            animationDelay: `-${Math.round(s.delay)}ms`,
            animationDuration: `${Math.round(s.period)}ms`,
          }}
        >
          <StarburstPixels core={s.core} />
        </svg>
      ))}
    </div>
  )
}

/* The starburst itself, in a 3 × 3 viewBox: four pixels round the centre, which is lit
 * only when `core`. Shared with the scan transition (SparkleTransition.tsx). */
export function StarburstPixels({ core }: { core: boolean }) {
  return (
    <>
      <rect x="1" y="0" width="1" height="1" />
      <rect x="0" y="1" width="1" height="1" />
      <rect x="2" y="1" width="1" height="1" />
      <rect x="1" y="2" width="1" height="1" />
      {core && <rect x="1" y="1" width="1" height="1" />}
    </>
  )
}
