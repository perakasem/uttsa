import { useEffect, useState, type ReactNode } from 'react'

import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { MemberNav } from '../components/MemberNav'
import { QrCode } from '../components/QrCode'
import { Alert, Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { forgetSecret, loadSecret } from '../lib/api/card'
import { onTillRedemption, selfReport } from '../lib/api/redemptions'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { cardState, type CardState } from '../lib/cardState'
import { codeAt, onEachWindow, WINDOW_SECONDS, windowAt } from '../lib/code'
import { initials, offer } from '../lib/offer'
import { formatValidTo } from '../lib/validTo'
import styles from './Card.module.css'

/* `/` — the member card (M2, M6; design: Main, CardInactive). The landing screen: a
 * returning member sees it with zero taps.
 *
 * `/?redeem` is the "Redeemed" partner picker (design: SelfReport). It lives on this route
 * rather than its own: the route table is ARCHITECTURE's, and the picker is a step of the
 * card, not a place. */
export default function Card() {
  const { state, signOut } = useAuth()
  // The member-area guard renders this only for a signed-in member.
  const member = (state as Extract<typeof state, { status: 'signed-in' }>).member as Member
  const card = cardState(member, Date.now())
  const [params] = useSearchParams()
  const navigate = useNavigate()

  // A valid scan at the till moves the card to the bill prompt (ARCHITECTURE "Live
  // prompt"). Only while the card is open, and only for a card that can be scanned.
  useEffect(() => {
    if (card.kind !== 'active') return
    return onTillRedemption(member.id, (id) => navigate(`/bill/${id}`))
  }, [card.kind, member.id, navigate])

  if (card.kind === 'active' && params.has('redeem')) return <SelfReportPicker />

  return (
    <main className={styles.screen}>
      {card.kind === 'active' ? (
        <>
          <ActiveCard member={member} />
          <div className={styles.redeemRow}>
            <span className={styles.redeemPrompt}>Got the discount without a scan?</span>
            <Link to="/?redeem" className={styles.redeem}>
              Redeemed
            </Link>
          </div>
          <BillExplainer memberId={member.id} />
        </>
      ) : (
        <InactiveCard member={member} card={card} />
      )}

      {/* Not designed: sign-out. Plain text, out of the way of the card. */}
      <button type="button" className={styles.signOut} onClick={() => void signOut()}>
        Sign out
      </button>

      <MemberNav />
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

  return (
    <main className={styles.picker}>
      <div className={styles.pickerBar}>
        <Link to="/" replace className={styles.cancel}>
          Cancel
        </Link>
      </div>
      <header className={styles.pickerHeader}>
        <h1 className={styles.pickerTitle}>Where did you redeem?</h1>
        <p className={styles.pickerLede}>For when staff gave the discount without scanning. Tap the partner to log it.</p>
      </header>

      {failed && (
        <div className={styles.pickerAlert}>
          <Alert title="Couldn’t log it">Check your connection and tap the partner again.</Alert>
        </div>
      )}

      <ul className={styles.partners}>
        {partners.map((p, index) => (
          <li key={p.partnerId} className={styles.partnerItem}>
            <button
              type="button"
              className={styles.partnerButton}
              onClick={() => void log(p.partnerId)}
              disabled={logging !== null}
              aria-busy={logging === p.partnerId}
            >
              <span aria-hidden="true" className={`${styles.tile} ${index % 2 === 1 ? styles.tileRed : ''}`}>
                {initials(p.name)}
              </span>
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

      <p className={styles.pickerFoot}>Logged as self-reported. You can undo on the next screen.</p>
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
        After each scan, add your bill
      </h2>
      <p className={styles.explainerBody}>
        When a partner scans your card, the app asks what the bill was. It takes a few seconds and you can always skip.
        Reported spend shows partners what members bring in, and that is what keeps these discounts possible.
      </p>
      <button type="button" className={styles.explainerButton} onClick={dismiss}>
        Got it
      </button>
    </section>
  )
}

function ActiveCard({ member }: { member: Member }) {
  const live = useLiveCode(member)

  return (
    <section aria-label="Member card" className={`${styles.card} ${styles.active}`}>
      <CardHeader>
        <span className={styles.state}>
          <span className={styles.dot} aria-hidden="true" />
          Active
        </span>
      </CardHeader>

      <div className={styles.codeArea}>
        <div className={styles.qrFrame}>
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
            <span>Refreshes every {WINDOW_SECONDS}s</span>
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

      {organiser && (
        <a className={styles.contact} href={`mailto:${organiser}`}>
          Contact organisers
        </a>
      )}
    </>
  )
}

function CardHeader({ muted = false, children }: { muted?: boolean; children: ReactNode }) {
  return (
    <div className={styles.header}>
      <div className={styles.brand}>
        <BrandMark muted={muted} />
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
