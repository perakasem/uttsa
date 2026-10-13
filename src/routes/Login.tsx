import { useEffect, useId, useLayoutEffect, useRef, useState, type PointerEvent } from 'react'
import { Link } from 'react-router-dom'

import { noticeOf, useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideLogin } from '../auth/routing'
import { BrandMark, Wordmark } from '../components/BrandMark'
import { GoogleButton } from '../components/GoogleButton'
import { useRevealFlip } from '../components/revealFlip'
import { SparkleBursts } from '../components/SparkleBursts'
import { Sparkles } from '../components/Sparkles'
import { Alert } from '../components/Status'
import { signInWithGoogle } from '../lib/api/auth'
import card from './Card.module.css'
import styles from './Login.module.css'

/* `/login` (design: SignIn). Google only: every active member has it, since setup cannot
 * finish without it (ARCHITECTURE "Auth"). */
export default function Login() {
  return (
    <Guard decide={decideLogin}>{(view) => (view === 'not-a-member' ? <NotAMember /> : <SignIn />)}</Guard>
  )
}

function SignIn() {
  const { state } = useAuth()
  const [busy, setBusy] = useState(false)
  const failed = noticeOf(state) === 'failed' || noticeOf(state) === 'link-expired'

  async function google() {
    setBusy(true)
    try {
      await signInWithGoogle('/')
    } catch {
      setBusy(false)
    }
  }

  return (
    <main className={styles.screen}>
      <div className={styles.heading}>
        {/* Not designed: the logo, on the title's line and the title's height. */}
        <div className={styles.titleRow}>
          <h1>UTTSA Rewards</h1>
          <BrandMark size="title" />
        </div>
        <p className={styles.lede}>Sign in to access your membership</p>
      </div>
      {/* The sparkles stay in the card's band, clear of the heading and the buttons. */}
      <SparkleBursts as="div" className={styles.previewArea} burstsClassName={styles.sparkles}>
        <Sparkles count={26} className={styles.sparkles} />
        <CardPreview />
      </SparkleBursts>
      <div className={styles.actions}>
        {failed && (
          <Alert title={noticeOf(state) === 'link-expired' ? 'That link has expired' : 'Sign-in didn’t finish'}>
            Try again below.
          </Alert>
        )}
        <GoogleButton onClick={google} disabled={busy} />
        <p className={styles.footnote}>
          Not a member yet?{' '}
          <Link to="/join" className={styles.footnoteLink}>
            Register <span aria-hidden="true">→</span>
          </Link>
        </p>
      </div>
    </main>
  )
}

/* Not designed: a small picture of the member card, so the page shows what signing in
 * opens. Built from the real card's own styles (Card.module.css) at full size and zoomed
 * down, so its layout and proportions are the card's. "Member Card" stands where the name
 * goes and plain pills stand for the ID and expiry. Decorative and hidden from screen
 * readers.
 *
 * The code is a drawing, not a QR: the three corner squares and modules re-scattered at
 * random many times a second, like noise, with no format or data, so it cannot be scanned
 * or taken for anyone's card.
 *
 * It tilts toward the pointer (or a finger dragging over it) with a soft highlight that
 * follows, and sways gently on its own otherwise. A tap turns it over to a back like the
 * member card's, and another turns it back. It opens on its back and turns over (useRevealFlip).
 * Reduced motion: still, on the front, and the faces swap. */
function CardPreview() {
  const [tilt, setTilt] = useState<{ x: number; y: number } | null>(null)
  const { flipped, setFlipped, round } = useRevealFlip()
  const noise = useNoise()
  const grain = useId()

  // The card is shrunk by a transform, which leaves its full-size box in the layout; the
  // sizer around it takes its height times the shrink instead (.previewSize).
  const full = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState<number>()
  useLayoutEffect(() => {
    const el = full.current
    if (!el) return
    const measure = () => {
      const shrink = parseFloat(getComputedStyle(el).getPropertyValue('--zoom-card-preview'))
      setHeight(el.offsetHeight * shrink)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  function follow(event: PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    setTilt({ x: (event.clientX - box.left) / box.width, y: (event.clientY - box.top) / box.height })
  }

  const pose = tilt
    ? { transform: `rotateX(${((0.5 - tilt.y) * 14).toFixed(2)}deg) rotateY(${((tilt.x - 0.5) * 18).toFixed(2)}deg)` }
    : undefined
  const glare = tilt
    ? {
        background: `radial-gradient(circle at ${(tilt.x * 100).toFixed(1)}% ${(tilt.y * 100).toFixed(1)}%, var(--color-shine), var(--color-shine-clear) 60%)`,
        animation: 'none',
      }
    : undefined

  return (
    <div
      aria-hidden="true"
      className={styles.preview}
      data-flipped={flipped || undefined}
      onClick={() => setFlipped((f) => !f)}
      onPointerMove={follow}
      onPointerDown={follow}
      onPointerLeave={() => setTilt(null)}
      onPointerCancel={() => setTilt(null)}
    >
      <div className={styles.previewSize} style={{ height }}>
        <div ref={full} className={styles.previewShrink}>
          <div className={`${styles.previewTilt} ${tilt ? '' : styles.previewIdle}`} style={pose}>
            <div key={round} className={styles.previewFlipper}>
              <div className={`${styles.previewFront} ${card.card} ${card.active} ${styles.previewCard}`}>
                <div className={card.header}>
                  <div className={card.brand}>
                    <BrandMark size="xl" onDark />
                    <div className={card.brandText}>
                      <span className={card.brandName}>UTTSA</span>
                      <span lang="th" className={card.brandSub}>
                        UofT Thai Student Association
                      </span>
                    </div>
                  </div>
                  <span className={card.state}>
                    <span className={card.dot} />
                    Active
                  </span>
                </div>

                <div className={card.codeArea}>
                  <div className={card.qrFrame}>
                    <svg className={styles.previewQr} viewBox="0 0 21 21" shapeRendering="crispEdges">
                      {[
                        [0, 0],
                        [14, 0],
                        [0, 14],
                      ].map(([x = 0, y = 0]) => (
                        <g key={`${x}-${y}`}>
                          <rect x={x} y={y} width="7" height="7" />
                          <rect x={x + 1} y={y + 1} width="5" height="5" className={styles.previewQrGap} />
                          <rect x={x + 2} y={y + 2} width="3" height="3" />
                        </g>
                      ))}
                      <path d={noise} />
                    </svg>
                  </div>
                </div>

                <div className={card.details}>
                  <div className={card.field}>
                    <span className={card.label}>Member</span>
                    <span className={card.name}>Your UTTSA Card</span>
                  </div>
                  <div className={card.pair}>
                    <div className={card.field}>
                      <span className={card.label}>Member ID</span>
                      <span className={styles.previewPill} />
                    </div>
                    <div className={card.field}>
                      <span className={card.label}>Valid to</span>
                      <span className={`${styles.previewPill} ${styles.previewPillShort}`} />
                    </div>
                  </div>
                </div>

                <div className={styles.previewGlare} style={glare} />
              </div>
              <div className={styles.previewBack}>
                <BrandMark size="card" />
                <div className={styles.previewBackShade} />
                <div className={styles.previewBackGlare} />
                <svg className={styles.previewBackGrain}>
                  <filter id={grain} x="0" y="0" width="100%" height="100%">
                    <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves={3} />
                    <feColorMatrix values="2 0 0 0 -0.5 2 0 0 0 -0.5 2 0 0 0 -0.5 0 0 0 0 1" />
                  </filter>
                  <rect width="100%" height="100%" filter={`url(#${CSS.escape(grain)})`} />
                </svg>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

/* The preview's QR modules: a fresh random scatter every NOISE_MS, outside the three
 * corner squares. One still scatter under reduced motion. */
const NOISE_MS = 160
const QR_CELLS = 21

function scatter(): string {
  let d = ''
  for (let y = 0; y < QR_CELLS; y++) {
    for (let x = 0; x < QR_CELLS; x++) {
      const corner = (x < 8 && y < 8) || (x >= QR_CELLS - 8 && y < 8) || (x < 8 && y >= QR_CELLS - 8)
      if (!corner && Math.random() < 0.45) d += `M${x} ${y}h1v1h-1z`
    }
  }
  return d
}

function useNoise(): string {
  const [d, setD] = useState(scatter)
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const timer = setInterval(() => setD(scatter()), NOISE_MS)
    return () => clearInterval(timer)
  }, [])
  return d
}

function NotAMember() {
  const { state, signOut, clearNotice } = useAuth()

  async function another() {
    if (state.status === 'signed-in') await signOut()
    clearNotice()
  }

  return (
    <main className={styles.screen}>
      <Wordmark />
      <div className={styles.heading}>
        <h1>Account not recognised</h1>
        <p className={styles.lede}>
          That Google account is not on the UTTSA member list. Register for a membership or sign in with a different Google account.
        </p>
      </div>
      <div className={styles.actions}>
        <button type="button" className={styles.secondary} onClick={another}>
          Use a different account
        </button>
        <p className={styles.footnote}>
          <Link to="/join" className={styles.footnoteLink}>
            Register <span aria-hidden="true">→</span>
          </Link>
        </p>
      </div>
    </main>
  )
}
