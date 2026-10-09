import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { MemberNav } from '../components/MemberNav'
import { Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { listHistory, type Redemption } from '../lib/api/redemptions'
import { formatAmount } from '../lib/money'
import { initials, offer } from '../lib/offer'
import styles from './History.module.css'

/* `/history` — own redemptions, with a prompt on any that lack a bill (M4, L4; design:
 * History). */
export default function History() {
  const { state } = useAuth()
  const member = (state as Extract<typeof state, { status: 'signed-in' }>).member as Member
  const [rows, setRows] = useState<Redemption[] | 'loading' | 'error'>('loading')

  useEffect(() => {
    let cancelled = false
    listHistory(member.id)
      .then((list) => !cancelled && setRows(list))
      .catch(() => !cancelled && setRows('error'))
    return () => {
      cancelled = true
    }
  }, [member.id])

  if (rows === 'loading') return <Waiting />
  if (rows === 'error') return <Unavailable />

  const pending = rows.filter((r) => r.billAmount === null)
  const tiles = tileColours(rows)

  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <h1>History</h1>
        <p className={styles.lede}>
          {rows.length === 0
            ? 'Nothing redeemed yet. Show your card at a partner.'
            : `${rows.length} ${rows.length === 1 ? 'redemption' : 'redemptions'} since you joined.`}
        </p>
      </header>

      <div className={styles.body}>
        {pending.length > 0 && (
          <Link to={`/bill/${pending[0]!.id}`} state={{ from: '/history' }} className={styles.banner}>
            <div className={styles.bannerText}>
              <span className={styles.bannerTitle}>
                {pending.length} {pending.length === 1 ? 'bill' : 'bills'} to add
              </span>
              <span className={styles.bannerBody}>Takes a few seconds each. Helps keep discounts.</span>
            </div>
            <svg className={styles.chevron} viewBox="0 0 12 12" aria-hidden="true">
              <path d="M4.5 2.5L8 6l-3.5 3.5" />
            </svg>
          </Link>
        )}

        {byMonth(rows).map(({ label, items }) => (
          <section key={label} className={styles.month}>
            <h2 className={styles.monthLabel}>{label}</h2>
            <ul className={styles.list}>
              {items.map((r) => (
                <li key={r.id} className={styles.item}>
                  <div aria-hidden="true" className={`${styles.tile} ${tiles.get(r.partnerId) ? styles.tileRed : ''}`}>
                    {initials(r.partnerName)}
                  </div>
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
                      <Link to={`/bill/${r.id}`} state={{ from: '/history' }} className={styles.addBill}>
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

      <MemberNav />
    </main>
  )
}

/* "10% off", or the range for a tiered reward; the title if it has no tiers. */
function rewardLabel(r: Redemption): string {
  const { headline } = offer(r.tiers)
  return headline ? `${headline} off` : (r.rewardTitle ?? '')
}

/* The design alternates blue and red tiles by partner. Kept per partner, in order of first
 * appearance, so one partner keeps one colour down the list. */
function tileColours(rows: Redemption[]): Map<string, boolean> {
  const colours = new Map<string, boolean>()
  for (const r of rows) if (!colours.has(r.partnerId)) colours.set(r.partnerId, colours.size % 2 === 1)
  return colours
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
