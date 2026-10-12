import { useEffect, useRef, useState, type CSSProperties, type MouseEvent, type PointerEvent, type ReactNode } from 'react'

import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { QrCode } from '../components/QrCode'
import { useRevealFlip } from '../components/revealFlip'
import { burstSchedule, burstsFadeMs, SparkleBursts } from '../components/SparkleBursts'
import { Sparkles } from '../components/Sparkles'
import { useSparkleTransition } from '../components/SparkleTransition'
import { Alert, Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { forgetSecret, loadSecret } from '../lib/api/card'
import { getRedemption, onTillRedemption, selfReport, type Redemption } from '../lib/api/redemptions'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { cardState, remedyFor, type CardState } from '../lib/cardState'
import { codeAt, onEachWindow, WINDOW_SECONDS, windowAt } from '../lib/code'
import { offer } from '../lib/offer'
import { matchesPartner } from '../lib/search'
import { formatValidTo } from '../lib/validTo'
import { takeRenewalWelcome, takeWelcome } from '../lib/welcome'
import styles from './Card.module.css'

/* `/` — the member card (M2, M6; design: Main, CardInactive). The landing screen: a
 * returning member sees it with zero taps.
 *
 * `/?redeem` is the "Redeem" partner picker (design: SelfReport). It lives on this route
 * rather than its own: the route table is ARCHITECTURE's, and the picker is a step of the
 * card, not a place. */
export default function Card() {
  const { state } = useAuth()
  // The member-area guard renders this only for a signed-in member.
  const member = (state as Extract<typeof state, { status: 'signed-in' }>).member as Member
  const card = cardState(member, Date.now())
  const [params] = useSearchParams()
  // Their first sight of the card after setup: a welcome, once (src/lib/welcome.ts). In
  // development, `/?welcome` plays it on any load, for seeing and tuning it without a new
  // member: `&waves=3,3,2,1&gap=300&ease=1.2` tries another show (the turn follows it).
  // Ignored in a production build.
  const [welcome] = useState(
    () =>
      takeWelcome() ||
      (card.kind === 'active' && takeRenewalWelcome(member)) ||
      (import.meta.env.DEV && params.has('welcome')),
  )
  const tuning = import.meta.env.DEV ? welcomeTuning(params) : {}
  const navigate = useNavigate()

  // A valid scan at the till moves the card to the bill prompt (ARCHITECTURE "Live
  // prompt"), through the sparkle transition (not designed). Only while the card is open,
  // and only for a card that can be scanned. A second scan mid-transition is ignored.
  const sparkleTo = useSparkleTransition()
  useEffect(() => {
    if (card.kind !== 'active') return
    return onTillRedemption(member.id, (id) => {
      // Fetched during the build-up and handed over, so the bill prompt is ready under the
      // sparkles at the peak rather than blank while it loads. If it is not back by then,
      // the prompt loads it as usual.
      let fetched: Redemption | null = null
      void getRedemption(id).then(
        (r) => (fetched = r),
        () => {},
      )
      sparkleTo(() => navigate(`/bill/${id}`, { state: fetched ? { redemption: fetched } : null }))
    })
  }, [card.kind, member.id, navigate, sparkleTo])

  if (card.kind === 'active' && params.has('redeem')) return <SelfReportPicker />

  return (
    <main className={styles.screen}>
      {card.kind === 'active' ? (
        <>
          <FlipCard welcome={welcome} {...tuning}>
            <ActiveCard member={member} />
          </FlipCard>
          <div className={styles.redeemRow}>
            <span className={styles.redeemPrompt}>Got the discount without a scan?</span>
            <Link to="/?redeem" className={styles.redeem}>
              Redeem
            </Link>
          </div>
          <BillExplainer memberId={member.id} />
        </>
      ) : (
        <InactiveCard member={member} card={card} />
      )}
    </main>
  )
}

/* SelfReport.dc.html. Tapping a partner logs the redemption at once; the bill screen that
 * follows offers Undo (HANDOFF "Self-report"). */
function SelfReportPicker() {
  const navigate = useNavigate()
  const [partners, setPartners] = useState<PartnerReward[] | 'loading' | 'error'>('loading')
  const [logging, setLogging] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const [query, setQuery] = useState('')

  useEffect(() => {
    let cancelled = false
    listRewards()
      .then((list) => !cancelled && setPartners(list))
      .catch(() => !cancelled && setPartners('error'))
    return () => {
      cancelled = true
    }
  }, [])

  async function log(partnerId: string) {
    setLogging(partnerId)
    setFailed(false)
    try {
      const id = await selfReport(partnerId)
      // Replaces the picker in history: Back from the bill screen goes to the card.
      navigate(`/bill/${id}`, { replace: true })
    } catch {
      setLogging(null)
      setFailed(true)
    }
  }

  if (partners === 'loading') return <Waiting />
  if (partners === 'error') return <Unavailable />

  const shown = partners.filter((p) => matchesPartner(p, query))
  return (
    <main className={styles.picker}>
      <div className={styles.pickerBar}>
        <Link to="/" replace className={styles.cancel}>
          Cancel
        </Link>
      </div>
      <header className={styles.pickerHeader}>
        <h1 className={styles.pickerTitle}>Where did you redeem?</h1>
        <p className={styles.pickerLede}>For when staff gave the discount without scanning.</p>
        {/* Not designed: search, as on Rewards. */}
        {partners.length > 0 && (
          <input
            type="search"
            className={styles.pickerSearch}
            placeholder="Search partners"
            aria-label="Search partners"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            enterKeyHint="search"
            autoComplete="off"
          />
        )}
      </header>

      {failed && (
        <div className={styles.pickerAlert}>
          <Alert title="Couldn’t log it">Check your connection and tap the partner again.</Alert>
        </div>
      )}

      {shown.length > 0 && (
        <ul className={styles.partners}>
          {shown.map((p) => (
            <li key={p.partnerId} className={styles.partnerItem}>
              <button
                type="button"
                className={styles.partnerButton}
                onClick={() => void log(p.partnerId)}
                disabled={logging !== null}
                aria-busy={logging === p.partnerId}
              >
                <span className={styles.partnerText}>
                  <span className={styles.partnerName}>{p.name}</span>
                  {p.category && <span className={styles.partnerCategory}>{p.category}</span>}
                </span>
                <span className={styles.partnerPct}>{logging === p.partnerId ? 'Logging…' : offer(p.tiers).headline}</span>
                <svg className={styles.chevron} viewBox="0 0 12 12" aria-hidden="true">
                  <path d="M4.5 2.5L8 6l-3.5 3.5" />
                </svg>
              </button>
            </li>
          ))}
        </ul>
      )}
      {partners.length > 0 && shown.length === 0 && (
        <p className={styles.pickerNoMatch}>No partners match “{query.trim()}”.</p>
      )}
    </main>
  )
}

/* The onboarding note on the bill prompt (L4), shown once per member on this device. Not
 * designed. A sheet at the foot of the screen rather than a modal: a member opening the
 * card for the first time may be at the till, and the QR must stay visible. */
const EXPLAINED_KEY = 'uttsa.billExplained.'

function BillExplainer({ memberId }: { memberId: string }) {
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem(EXPLAINED_KEY + memberId) === null
    } catch {
      return false
    }
  })
  if (!open) return null

  function dismiss() {
    try {
      localStorage.setItem(EXPLAINED_KEY + memberId, '1')
    } catch {
      // Not stored: it shows again next time, which is the lesser problem.
    }
    setOpen(false)
  }

  return (
    <section role="dialog" aria-labelledby="explainer-title" className={styles.explainer}>
      <h2 id="explainer-title" className={styles.explainerTitle}>
        Add your bill after each scan
      </h2>
      <p className={styles.explainerBody}>
        When you scan your card, we ask what the bill was.
        Adding your spend shows partners what we bring in and keeps these discounts possible!
      </p>
      <button type="button" className={styles.explainerClose} onClick={dismiss} aria-label="Dismiss" title="Dismiss">
        <svg className={styles.explainerCloseIcon} viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 3l6 6M9 3l-6 6" />
        </svg>
      </button>
    </section>
  )
}

/* Not designed: the card's back. Tapping the card (anywhere but the code) turns it over, as
 * a payment card in a banking app: the back is a metal card with the logo alone on it, the card
 * shrunk to the sign-in preview's size, and it moves as that preview does, more gently:
 * tilting toward a finger and swaying on its own, with a soft sheen and the sign-in
 * sparkles round it.
 *
 * It opens on the back and turns over to the code (useRevealFlip): when the app opens
 * (sign-in included) and each time it comes back into view, but not when the Card tab is
 * chosen again in the app. The back has no code, so the card
 * never stays turned: a tap, or FLIP_BACK_MS, brings the code back. A scan still moves to
 * the bill prompt either way. Tilt is written straight to the element, not
 * state, so moving a finger re-renders nothing (and makes no new QR). Reduced motion: the
 * faces swap without turning, and nothing sways. */
const FLIP_BACK_MS = 8000

/* Not designed: the welcome after setup. Fireworks: volleys of sparkle bursts across the
 * screen while the card shows its back, three at a time at first, easing to two, then one,
 * then none, the gaps stretching as they thin. The card turns over as all but the last
 * WELCOME_AFTER_FLIP volleys go (not after the usual half second), so the last fireworks are
 * still dying away over the code once it has turned. */
const WELCOME_WAVES = [3, 3, 3, 2, 2, 1, 1, 1]
const WELCOME_AFTER_FLIP = 1
const WELCOME_FIRST_GAP_MS = 240
const WELCOME_EASE = 1.15

type WelcomeShow = { waves?: number[]; gapMs?: number; ease?: number }

/* Dev only: `waves`, `gap` and `ease` from the URL, when they are sensible. */
function welcomeTuning(params: URLSearchParams): WelcomeShow {
  const waves = (params.get('waves') ?? '').split(',').map(Number)
  const gapMs = Number(params.get('gap'))
  const ease = Number(params.get('ease'))
  return {
    ...(waves.length > 0 && waves.every((n) => Number.isInteger(n) && n >= 1 && n <= 6) && { waves }),
    ...(Number.isFinite(gapMs) && gapMs >= 50 && gapMs <= 3000 && { gapMs }),
    ...(Number.isFinite(ease) && ease >= 0.5 && ease <= 3 && { ease }),
  }
}

function FlipCard({
  children,
  welcome = false,
  waves = WELCOME_WAVES,
  gapMs = WELCOME_FIRST_GAP_MS,
  ease = WELCOME_EASE,
}: { children: ReactNode; welcome?: boolean } & WelcomeShow) {
  // Drawn once, so the turn and the bursts follow the same show.
  const [volleys] = useState(() => (welcome ? burstSchedule(waves, gapMs, ease) : []))
  const beforeFlip = volleys.slice(0, Math.max(1, volleys.length - WELCOME_AFTER_FLIP)).flat()
  const windupMs = welcome ? burstsFadeMs(beforeFlip) : undefined
  const { flipped, setFlipped, round } = useRevealFlip('member-card', windupMs)
  // The welcome's first turn (Card.module.css): winding up while the back shows, then
  // turning from that angle, then the usual card from the moment the turn has settled.
  const [phase, setPhase] = useState<'windup' | 'turning' | 'done'>(welcome ? 'windup' : 'done')
  useEffect(() => {
    if (phase === 'windup' && !flipped) setPhase('turning')
  }, [phase, flipped])
  const tilt = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!flipped) {
      untilt()
      return
    }
    const timer = setTimeout(() => setFlipped(false), FLIP_BACK_MS)
    return () => clearTimeout(timer)
  }, [flipped, setFlipped])

  function untilt() {
    const el = tilt.current
    if (!el) return
    el.style.transform = ''
    delete el.dataset.tilting
  }

  function follow(event: PointerEvent<HTMLDivElement>) {
    const el = tilt.current
    if (!flipped || !el) return
    const box = event.currentTarget.getBoundingClientRect()
    const x = (event.clientX - box.left) / box.width
    const y = (event.clientY - box.top) / box.height
    el.style.transform = `rotateX(${((0.5 - y) * 10).toFixed(2)}deg) rotateY(${((x - 0.5) * 12).toFixed(2)}deg)`
    el.style.setProperty('--foil-x', x.toFixed(3))
    el.style.setProperty('--foil-y', y.toFixed(3))
    el.dataset.tilting = ''
  }

  function toggle(event: MouseEvent<HTMLDivElement>) {
    if ((event.target as Element).closest('[data-no-flip]') && !flipped) return
    setFlipped((f) => !f)
  }

  const scene = (
    <div
      className={styles.flipScene}
      data-flipped={flipped || undefined}
      // Turning from the render the card is told to turn in, not one later (the effect).
      data-welcome={phase === 'done' ? undefined : phase === 'windup' && !flipped ? 'turning' : phase}
      style={windupMs ? ({ '--welcome-windup': `${Math.round(windupMs)}ms` } as CSSProperties) : undefined}
      onAnimationEnd={(event) => {
        if (phase === 'turning' && event.animationName.includes('unwind')) setPhase('done')
      }}
      onClick={toggle}
      onPointerMove={follow}
      onPointerDown={follow}
      onPointerLeave={untilt}
      onPointerCancel={untilt}
    >
      {flipped && <Sparkles count={22} className={styles.flipSparkles} />}
      <div ref={tilt} className={styles.flipTilt}>
        <div key={round} className={styles.flipper}>
          <div className={styles.front} aria-hidden={flipped || undefined}>
            {children}
          </div>
          <div className={styles.back} aria-hidden="true">
            <BrandMark size="card" />
            <div className={styles.backShade} />
            <div className={styles.backGlare} />
          </div>
        </div>
      </div>
    </div>
  )
  if (!welcome) return scene
  return (
    <SparkleBursts
      as="div"
      className={styles.welcome}
      burstsClassName={styles.welcomeBursts}
      autoTimes={volleys.flat()}
      autoSpread
      withLight
      tapBursts={false}
    >
      {scene}
    </SparkleBursts>
  )
}

function ActiveCard({ member }: { member: Member }) {
  const live = useLiveCode(member)

  return (
    <section
      aria-label="Member card"
      className={`${styles.card} ${styles.active}`}
    >
      <CardHeader>
        <span className={styles.state}>
          <span className={styles.dot} aria-hidden="true" />
          Active
        </span>
      </CardHeader>

      <div className={styles.codeArea}>
        {/* A tap on the code never turns the card over (FlipCard). */}
        <div className={styles.qrFrame} data-no-flip>
          {live.kind === 'ready' ? (
            <QrCode text={live.code} label="Member QR code" />
          ) : (
            // Same footprint while loading, so nothing jumps when the code appears.
            <div className={styles.qrPending} role={live.kind === 'error' ? 'alert' : undefined}>
              {live.kind === 'error' && 'Can’t load your code. Check your connection and reopen the app.'}
            </div>
          )}
        </div>
        <div className={styles.refresh}>
          <div className={styles.track}>
            {live.kind === 'ready' && (
              // Keyed by window: a new bar per code, started part-way if the app opened
              // mid-window, so it empties exactly when the code changes.
              <div
                key={live.window}
                className={styles.drain}
                style={{ animationDelay: `-${live.elapsedMs}ms` }}
              />
            )}
          </div>
          <div className={styles.caption}>
            <span>Live code</span>
            <span>Valid for {WINDOW_SECONDS}s</span>
          </div>
        </div>
      </div>

      <Details member={member} last={{ label: 'Valid to', value: formatValidTo(member.expires_at) }} />
    </section>
  )
}

function InactiveCard({ member, card }: { member: Member; card: Exclude<CardState, { kind: 'active' }> }) {
  // An inactive card shows no code, so the device keeps no secret for it.
  useEffect(() => forgetSecret(member.id), [member.id])
  const organiser = import.meta.env.VITE_ORGANISER_EMAIL

  return (
    <>
      <section aria-label="Member card, inactive" className={`${styles.card} ${styles.inactive}`}>
        <CardHeader muted>
          <span className={styles.state}>
            <span className={styles.ring} aria-hidden="true" />
            Inactive
          </span>
        </CardHeader>

        <div className={styles.codeArea}>
          <div className={styles.paused}>
            <span className={styles.pausedTitle}>No active code</span>
            <span className={styles.pausedBody}>Your membership isn’t active, so partners can’t verify this card.</span>
          </div>
          <div className={`${styles.caption} ${styles.captionInactive}`}>
            <span>Code paused</span>
            {card.kind === 'lapsed' && <span>Lapsed {formatValidTo(card.expiresAt)}</span>}
          </div>
        </div>

        <Details member={member} last={{ label: 'Status', value: 'Inactive' }} />
      </section>

      {/* An expired membership asks for a renewal at /join; one an admin deactivated, expired
       * or not, can only be undone by an organiser (remedyFor). */}
      {remedyFor(member, Date.now()) === 'renew' ? (
        <Link className={styles.contact} to="/join">
          Renew membership
        </Link>
      ) : (
        organiser && (
          <a className={styles.contact} href={`mailto:${organiser}`}>
            Contact organisers
          </a>
        )
      )}
    </>
  )
}

function CardHeader({ muted = false, children }: { muted?: boolean; children: ReactNode }) {
  return (
    <div className={styles.header}>
      <div className={styles.brand}>
        <BrandMark size="xl" muted={muted} onDark={!muted} />
        <div className={styles.brandText}>
          <span className={styles.brandName}>UTTSA</span>
          <span lang="th" className={styles.brandSub}>
            UofT Thai Student Association
          </span>
        </div>
      </div>
      {children}
    </div>
  )
}

function Details({ member, last }: { member: Member; last: { label: string; value: string } }) {
  return (
    <div className={styles.details}>
      <div className={styles.field}>
        <span className={styles.label}>Member</span>
        <span className={styles.name}>{member.full_name}</span>
      </div>
      <div className={styles.pair}>
        <div className={styles.field}>
          <span className={styles.label}>Member ID</span>
          <data className={styles.value} value={member.member_code}>
            {member.member_code}
          </data>
        </div>
        <div className={styles.field}>
          <span className={styles.label}>{last.label}</span>
          <span className={styles.value}>{last.value}</span>
        </div>
      </div>
    </div>
  )
}

type LiveCode =
  | { kind: 'loading' }
  | { kind: 'error' }
  | { kind: 'ready'; code: string; window: number; elapsedMs: number }

/* The rotating code: the stored secret, signed for the current window, recomputed on every
 * boundary (src/lib/code.ts). Also recomputed when the app comes back to the foreground:
 * a phone that slept through boundaries must not show a stale code until the next one. */
function useLiveCode(member: Member): LiveCode {
  const [live, setLive] = useState<LiveCode>({ kind: 'loading' })

  useEffect(() => {
    let cancelled = false
    let secret: Uint8Array | null = null
    let stopTicks: (() => void) | null = null
    // Signing is async; a slow one must not overwrite a newer code that finished first.
    let latest = 0

    const show = async (at: number) => {
      const run = ++latest
      const code = await codeAt(secret!, member.member_code, at)
      if (cancelled || run !== latest) return
      setLive({ kind: 'ready', code, window: windowAt(at), elapsedMs: at % (WINDOW_SECONDS * 1000) })
    }
    const start = () => {
      if (cancelled || !secret) return
      stopTicks?.()
      void show(Date.now())
      stopTicks = onEachWindow((at) => void show(at))
    }
    const onVisible = () => {
      if (document.visibilityState === 'visible') start()
    }

    loadSecret(member.id)
      .then((s) => {
        secret = s
        start()
      })
      .catch(() => {
        if (!cancelled) setLive({ kind: 'error' })
      })
    document.addEventListener('visibilitychange', onVisible)

    return () => {
      cancelled = true
      stopTicks?.()
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [member.id, member.member_code])

  return live
}
