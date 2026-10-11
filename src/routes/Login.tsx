import { useEffect, useState, type FormEvent, type PointerEvent } from 'react'

import { noticeOf, useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideLogin } from '../auth/routing'
import { BrandMark, Wordmark } from '../components/BrandMark'
import { GoogleButton } from '../components/GoogleButton'
import { Alert } from '../components/Status'
import { sendSignInLink, signInWithGoogle } from '../lib/api/auth'
import card from './Card.module.css'
import styles from './Login.module.css'

/* `/login` (design: SignIn). Google, plus the emailed-link fallback (ARCHITECTURE "Auth"),
 * which the design does not show: built plain, listed under Needs design. */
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
        <p className={styles.lede}>Sign in to access your member card.</p>
      </div>
      {/* The sparkles stay in the card's band, clear of the heading and the buttons. */}
      <div className={styles.previewArea}>
        <Sparkles />
        <CardPreview />
      </div>
      <div className={styles.actions}>
        {failed && (
          <Alert title={noticeOf(state) === 'link-expired' ? 'That link has expired' : 'Sign-in didn’t finish'}>
            Try again below.
          </Alert>
        )}
        <GoogleButton onClick={google} disabled={busy} />
        <EmailFallback />
        <p className={styles.footnote}>Not registered yet? Ask a UTTSA organiser to add you.</p>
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
 * follows, and sways gently on its own otherwise. Reduced motion: still. */
function CardPreview() {
  const [tilt, setTilt] = useState<{ x: number; y: number } | null>(null)
  const noise = useNoise()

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
      onPointerMove={follow}
      onPointerDown={follow}
      onPointerLeave={() => setTilt(null)}
      onPointerCancel={() => setTilt(null)}
    >
      <div className={`${styles.previewTilt} ${tilt ? '' : styles.previewIdle}`} style={pose}>
        <div className={`${card.card} ${card.active} ${styles.previewCard}`}>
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
      </div>
    </div>
  )
}

/* Not designed: the sign-in background. Pixel sparkles, each a four-pixel starburst (one
 * pixel either side of an empty centre, a few with the centre lit), in the brand's blue
 * and red, blinking on their own clocks, in the band around the card preview. Placed at random once
 * per visit; decorative, behind the card, and still and faint under reduced motion. */
const SPARKLE_COUNT = 26

type Sparkle = { left: number; top: number; red: boolean; large: boolean; core: boolean; delay: number; period: number }

function placeSparkles(): Sparkle[] {
  return Array.from({ length: SPARKLE_COUNT }, () => ({
    left: Math.random() * 100,
    top: Math.random() * 100,
    red: Math.random() < 0.35,
    large: Math.random() < 0.3,
    core: Math.random() < 0.25,
    delay: Math.random() * 4000,
    period: 2400 + Math.random() * 2600,
  }))
}

function Sparkles() {
  const [sparkles] = useState(placeSparkles)
  return (
    <div aria-hidden="true" className={styles.sparkles}>
      {sparkles.map((s, i) => (
        <svg
          key={i}
          viewBox="0 0 3 3"
          shapeRendering="crispEdges"
          className={`${styles.sparkle} ${s.red ? styles.sparkleRed : ''} ${s.large ? styles.sparkleLarge : ''}`}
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
          <rect x="1" y="0" width="1" height="1" />
          <rect x="0" y="1" width="1" height="1" />
          <rect x="2" y="1" width="1" height="1" />
          <rect x="1" y="2" width="1" height="1" />
          {s.core && <rect x="1" y="1" width="1" height="1" />}
        </svg>
      ))}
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

function EmailFallback() {
  const [open, setOpen] = useState(false)
  const [email, setEmail] = useState('')
  const [result, setResult] = useState<'idle' | 'sending' | 'sent' | 'rate-limited'>('idle')

  async function submit(event: FormEvent) {
    event.preventDefault()
    setResult('sending')
    setResult(await sendSignInLink(email))
  }

  if (!open) {
    return (
      <button type="button" className={styles.textButton} onClick={() => setOpen(true)}>
        Email me a sign-in link instead
      </button>
    )
  }
  if (result === 'sent') {
    // Same words whether or not the address is on the roster: this form must not tell a
    // stranger who the members are.
    return (
      <p role="status" className={styles.sent}>
        If {email} has been approved, a sign-in link is on its way.
      </p>
    )
  }
  return (
    <form className={styles.emailForm} onSubmit={submit}>
      <label htmlFor="login-email" className={styles.label}>
        Email
      </label>
      <input
        id="login-email"
        type="email"
        autoComplete="email"
        required
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        className={styles.input}
      />
      {result === 'rate-limited' && <Alert title="Too many links requested">Wait a minute, then try again.</Alert>}
      <button type="submit" className={styles.secondary} disabled={result === 'sending'}>
        Send sign-in link
      </button>
    </form>
  )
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
        <h1>Not a member yet</h1>
        <p className={styles.lede}>That Google account isn’t on the UTTSA member list. Ask a UTTSA organiser to add you.</p>
      </div>
      <div className={styles.actions}>
        <button type="button" className={styles.secondary} onClick={another}>
          Use a different account
        </button>
      </div>
    </main>
  )
}
