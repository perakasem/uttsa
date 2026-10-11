import { useState } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { MemberNav } from '../components/MemberNav'
import { Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { listHistory, type Redemption } from '../lib/api/redemptions'
import { historyKey, useCached } from '../lib/cache'
import { formatAmount } from '../lib/money'
import { offer } from '../lib/offer'
import styles from './Profile.module.css'

/* `/profile` — who is signed in, sign-out, and own redemptions with a prompt on any that
 * lack a bill (M4, L4; design: History, below the header). Not designed: the header. */
export default function Profile() {
  const { state, signOut } = useAuth()
  const signedIn = state as Extract<typeof state, { status: 'signed-in' }>
  const member = signedIn.member as Member
  const rows = useCached(historyKey(member.id), () => listHistory(member.id))

  if (rows === 'loading') return <Waiting />
  if (rows === 'error') return <Unavailable />

  const pending = rows.filter((r) => r.billAmount === null)

  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <div className={styles.headerTop}>
          <Avatar url={signedIn.avatarUrl} />
          {/* An icon alone, so the name is on the button for screen readers and as a tooltip. */}
          <button
            type="button"
            className={styles.signOut}
            onClick={() => void signOut()}
            aria-label="Sign out"
            title="Sign out"
          >
            <svg className={styles.signOutIcon} viewBox="0 0 24 24" aria-hidden="true">
              <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
              <path d="M16 17l5-5-5-5" />
              <path d="M21 12H9" />
            </svg>
          </button>
        </div>
        <div className={styles.who}>
          <h1>{member.full_name}</h1>
          <p className={styles.email}>{member.email}</p>
        </div>
      </header>

      <div className={styles.historyHead}>
        <h2>History</h2>
        <p className={styles.lede}>
          {rows.length === 0
            ? 'Nothing redeemed yet. Show your card at a partner.'
            : `${rows.length} ${rows.length === 1 ? 'redemption' : 'redemptions'}.`}
        </p>
      </div>
      <div className={styles.body}>
        {pending.length > 0 && (
          <Link to={`/bill/${pending[0]!.id}`} state={{ from: '/profile' }} className={styles.banner}>
            <div className={styles.bannerText}>
              <span className={styles.bannerTitle}>
                {pending.length} {pending.length === 1 ? 'bill' : 'bills'} to add
              </span>
              <span className={styles.bannerBody}>Help us keep discounts possible.</span>
            </div>
            <svg className={styles.chevron} viewBox="0 0 12 12" aria-hidden="true">
              <path d="M4.5 2.5L8 6l-3.5 3.5" />
            </svg>
          </Link>
        )}

        {byMonth(rows).map(({ label, items }) => (
          <section key={label} className={styles.month}>
            <h3 className={styles.monthLabel}>{label}</h3>
            <ul className={styles.list}>
              {items.map((r) => (
                <li key={r.id} className={styles.item}>
                  <div className={styles.what}>
                    <span className={styles.partner}>{r.partnerName}</span>
                    <span className={styles.when}>
                      {formatWhen(r.createdAt)}
                      {r.method === 'self_reported' && ' · self-reported'}
                    </span>
                  </div>
                  <div className={styles.right}>
                    <span className={styles.reward}>{rewardLabel(r)}</span>
                    {r.billAmount === null ? (
                      <Link to={`/bill/${r.id}`} state={{ from: '/profile' }} className={styles.addBill}>
                        Add bill
                      </Link>
                    ) : (
                      <span className={styles.bill}>Bill {formatAmount(r.billAmount)}</span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      {/* Not designed: the end of the page, as on Rewards. */}
      <footer className={styles.end}>
        <BrandMark size="xxl" />
      </footer>

      <MemberNav />
    </main>
  )
}

/* The Google photo. Decorative: the name is right below it. Google's image host refuses
 * requests that carry a referrer, and the photo is not cached for offline, so a failed
 * load leaves nothing behind rather than a broken image. */
function Avatar({ url }: { url: string | null }) {
  const [failed, setFailed] = useState(false)
  if (!url || failed) return <span />
  return <img className={styles.avatar} src={url} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
}

/* "10% off", or the range for a tiered reward; the title if it has no tiers. */
function rewardLabel(r: Redemption): string {
  const { headline } = offer(r.tiers)
  return headline ? `${headline} off` : (r.rewardTitle ?? '')
}

function byMonth(rows: Redemption[]): { label: string; items: Redemption[] }[] {
  const thisYear = new Date().getFullYear()
  const groups: { label: string; items: Redemption[] }[] = []
  for (const r of rows) {
    const at = new Date(r.createdAt)
    const label = new Intl.DateTimeFormat('en-GB', {
      month: 'long',
      ...(at.getFullYear() === thisYear ? {} : { year: 'numeric' }),
    }).format(at)
    const last = groups[groups.length - 1]
    if (last?.label === label) last.items.push(r)
    else groups.push({ label, items: [r] })
  }
  return groups
}

/* "Today · 19:42", "7 Oct · 18:06". */
function formatWhen(iso: string): string {
  const at = new Date(iso)
  const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' }).format(at)
  if (at.toDateString() === new Date().toDateString()) return `Today · ${time}`
  return `${new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(at)} · ${time}`
}
