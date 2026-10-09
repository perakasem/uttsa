import { useEffect, useState, type ReactNode } from 'react'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { MemberNav } from '../components/MemberNav'
import { QrCode } from '../components/QrCode'
import type { Member } from '../lib/api/auth'
import { forgetSecret, loadSecret } from '../lib/api/card'
import { cardState, type CardState } from '../lib/cardState'
import { codeAt, onEachWindow, WINDOW_SECONDS, windowAt } from '../lib/code'
import { formatValidTo } from '../lib/validTo'
import styles from './Card.module.css'

/* `/` — the member card (M2; design: Main, CardInactive). The landing screen: a returning
 * member sees it with zero taps. The "Redeemed" button (M6) arrives with gate 5. */
export default function Card() {
  const { state, signOut } = useAuth()
  // The member-area guard renders this only for a signed-in member.
  const member = (state as Extract<typeof state, { status: 'signed-in' }>).member as Member
  const card = cardState(member, Date.now())

  return (
    <main className={styles.screen}>
      {card.kind === 'active' ? <ActiveCard member={member} /> : <InactiveCard member={member} card={card} />}

      {/* Not designed: sign-out. Plain text, out of the way of the card. */}
      <button type="button" className={styles.signOut} onClick={() => void signOut()}>
        Sign out
      </button>

      <MemberNav />
    </main>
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
