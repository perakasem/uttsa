import { useState } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { SparkleBursts } from '../components/SparkleBursts'
import { Sparkles } from '../components/Sparkles'
import { Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { listHistory, type Redemption } from '../lib/api/redemptions'
import { historyKey, useCached } from '../lib/cache'
import { FEEDBACK_URL } from '../lib/feedback'
import { formatAmount } from '../lib/money'
import { offer } from '../lib/offer'
import { savedThisYear, type YearSavings } from '../lib/savings'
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
          {/* Not designed: the email, with the permanent feedback button opposite it, under
           * Sign out. */}
          <div className={styles.emailRow}>
            <p className={styles.email}>{member.email}</p>
            <a className={styles.feedbackButton} href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer">
              Feedback
            </a>
          </div>
        </div>
      </header>

      <FeedbackPrompt memberId={member.id} />

      <div className={styles.historyHead}>
        <h2>History</h2>
        {rows.length === 0 ? (
          <p className={styles.lede}>Nothing redeemed yet. Show your card at a partner.</p>
        ) : (
          <Figures savings={savedThisYear(rows, new Date())} />
        )}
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
                      // Not designed: the bill is a link back to the bill screen, to correct it.
                      <Link
                        to={`/bill/${r.id}`}
                        state={{ from: '/profile' }}
                        className={`${styles.bill} ${styles.billEdit}`}
                        aria-label={`Bill ${formatAmount(r.billAmount)}, edit`}
                      >
                        Bill {formatAmount(r.billAmount)}
                      </Link>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      {/* Not designed: the end of the page, as on Rewards. */}
      <SparkleBursts className={styles.end}>
        <Sparkles count={14} />
        <BrandMark size="xxl" />
      </SparkleBursts>
    </main>
  )
}

/* Not designed: a one-time prompt for feedback, as the bill explainer on the card: a warm
 * card with a close button, dismissed for good per member on this device. The button
 * beside the email stays after it is gone. */
const FEEDBACK_DISMISSED_KEY = 'uttsa.feedbackDismissed.'

function FeedbackPrompt({ memberId }: { memberId: string }) {
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem(FEEDBACK_DISMISSED_KEY + memberId) === null
    } catch {
      return false
    }
  })
  if (!open) return null

  function dismiss() {
    try {
      localStorage.setItem(FEEDBACK_DISMISSED_KEY + memberId, '1')
    } catch {
      // Not stored: it shows again next time, which is the lesser problem.
    }
    setOpen(false)
  }

  return (
    <section role="dialog" aria-labelledby="feedback-title" className={styles.prompt}>
      <h2 id="feedback-title" className={styles.promptTitle}>
        Tell us what you think
      </h2>
      <p className={styles.promptBody}>
        Something not working? A partner you would like to see? Take one minute to help us improve this platform.
      </p>
      <a className={styles.promptAction} href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer">
        Give us feedback
      </a>
      <button type="button" className={styles.promptClose} onClick={dismiss} aria-label="Dismiss" title="Dismiss">
        <svg className={styles.promptCloseIcon} viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 3l6 6M9 3l-6 6" />
        </svg>
      </button>
    </section>
  )
}

/* Not designed: the year in three figures, side by side on a ruled grid: redemptions, the
 * amount saved, and how many of those redemptions have a bill (only those count toward the
 * amount). The calendar year, as the month headings below. Saved is a dash until there is a
 * bill to count, rather than a $0.00 that reads as nothing saved. */
function Figures({ savings }: { savings: YearSavings }) {
  const { year, cents, missing, redemptions } = savings
  if (redemptions === 0) return <p className={styles.lede}>Nothing redeemed yet in {year}.</p>
  const counted = redemptions - missing
  return (
    <>
      <dl className={styles.figures}>
        <div className={styles.figure}>
          <dt className={styles.figureLabel}>Redemptions</dt>
          <dd className={styles.figureValue}>{redemptions}</dd>
        </div>
        <div className={styles.figure}>
          <dt className={styles.figureLabel}>Saved</dt>
          <dd className={styles.figureValue}>{counted === 0 ? '–' : formatAmount(cents / 100)}</dd>
        </div>
        <div className={styles.figure}>
          <dt className={styles.figureLabel}>Bills counted</dt>
          <dd className={styles.figureValue}>
            {counted}
            <span className={styles.figureOf}>/{redemptions}</span>
          </dd>
        </div>
      </dl>
    </>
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
