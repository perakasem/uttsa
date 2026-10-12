import { useId, useState } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { BrandMark } from '../components/BrandMark'
import { SparkleBursts } from '../components/SparkleBursts'
import { Unavailable, Waiting } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { listRewards, type PartnerReward } from '../lib/api/rewards'
import { listHistory, type Redemption } from '../lib/api/redemptions'
import { historyKey, REWARDS_KEY, useCached } from '../lib/cache'
import { FEEDBACK_URL } from '../lib/feedback'
import { cardState, remedyFor, type Remedy } from '../lib/cardState'
import { formatAmount } from '../lib/money'
import { offer } from '../lib/offer'
import { savedThisYear, savingCents, type YearSavings } from '../lib/savings'
import { formatValidTo } from '../lib/validTo'
import styles from './Profile.module.css'

/* `/profile` — who is signed in, sign-out, and own redemptions with a prompt on any that
 * lack a bill (M4, L4; design: History, below the header). Not designed: the header. */
export default function Profile() {
  const { state, signOut } = useAuth()
  const signedIn = state as Extract<typeof state, { status: 'signed-in' }>
  const member = signedIn.member as Member
  const rows = useCached(historyKey(member.id), () => listHistory(member.id))
  // Shared with /rewards: the partners there now, for "partners visited" out of a total.
  const rewards = useCached(REWARDS_KEY, listRewards)
  const feedback = useFeedbackPrompt(member.id)
  // An expired or deactivated membership: what they can do about it, as the card says.
  const remedy = remedyFor(member, Date.now())
  const [remedyClosed, setRemedyClosed] = useState(false)
  const showRemedy = remedy !== null && !remedyClosed
  // One prompt at a time: the membership one, while it applies, before the feedback one.
  const showFeedback = feedback.open && remedy === null

  if (rows === 'loading') return <Waiting />
  if (rows === 'error') return <Unavailable />

  const pending = rows.filter((r) => r.billAmount === null)
  const savings = savedThisYear(rows, new Date())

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
          <Membership member={member} partners={partnersVisited(rows, rewards)} />
        </div>
        {/* Not designed: the permanent feedback link, a closing note under the membership,
         * once the one-time prompt below is gone (it asks the same). */}
        {!showFeedback && (
          <p className={styles.feedbackNote}>
            Something not working?{' '}
            <a className={styles.feedbackLink} href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer">
              Feedback <span aria-hidden="true">→</span>
            </a>
          </p>
        )}
      </header>

      {showRemedy && <RemedyPrompt remedy={remedy} member={member} onClose={() => setRemedyClosed(true)} />}
      {showFeedback && <FeedbackPrompt onDismiss={feedback.dismiss} />}

      <div className={styles.historyHead}>
        <h2>History</h2>
        {rows.length === 0 ? (
          <p className={styles.lede}>Nothing redeemed yet. Show your card at a partner.</p>
        ) : (
          <Saved savings={savings} pending={pending} />
        )}
      </div>
      <div className={styles.body}>
        {rows.length > 0 && (
          <div className={styles.months}>
            {byMonth(rows).map(({ label, items }, i) => (
              <Month key={label} label={label} items={items} defaultOpen={i === 0} />
            ))}
          </div>
        )}
      </div>

      {/* Not designed: the end of the page, as on Rewards. */}
      <SparkleBursts className={styles.end}>
        <BrandMark size="xxl" />
      </SparkleBursts>
    </main>
  )
}

/* Not designed: a one-time prompt for feedback, as the bill explainer on the card: a warm
 * card with a close button, dismissed for good per member on this device. The feedback
 * note under the membership takes its place once it is gone. */
const FEEDBACK_DISMISSED_KEY = 'uttsa.feedbackDismissed.'

function useFeedbackPrompt(memberId: string): { open: boolean; dismiss: () => void } {
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem(FEEDBACK_DISMISSED_KEY + memberId) === null
    } catch {
      return false
    }
  })

  function dismiss() {
    try {
      localStorage.setItem(FEEDBACK_DISMISSED_KEY + memberId, '1')
    } catch {
      // Not stored: it shows again next time, which is the lesser problem.
    }
    setOpen(false)
  }

  return { open, dismiss }
}

/* Not designed: what to do about a membership that is not active, in the feedback prompt's
 * card. Expired: ask to renew (/join, as a renewal). Deactivated: contact an organiser,
 * since only they can undo it. Closing it hides it for this visit only: unlike feedback,
 * it stays true until something is done about it. */
function RemedyPrompt({ remedy, member, onClose }: { remedy: Remedy; member: Member; onClose: () => void }) {
  const organiser = import.meta.env.VITE_ORGANISER_EMAIL
  return (
    <section role="dialog" aria-labelledby="remedy-title" className={styles.prompt}>
      <h2 id="remedy-title" className={styles.promptTitle}>
        {remedy === 'renew' ? 'Your membership has expired' : 'Your membership is inactive'}
      </h2>
      <p className={styles.promptBody}>
        {remedy === 'renew'
          ? `It ended on ${member.expires_at ? formatValidTo(member.expires_at) : 'its last valid day'}. Renew your membership to access rewards.`
          : 'Your membership has been deactivated. Contact the organizers if you think it’s a mistake.'}
      </p>
      {remedy === 'renew' ? (
        <Link className={styles.promptAction} to="/join">
          Renew membership <span aria-hidden="true">→</span>
        </Link>
      ) : (
        organiser && (
          <a className={styles.promptAction} href={`mailto:${organiser}`}>
            Contact organisers <span aria-hidden="true">→</span>
          </a>
        )
      )}
      <button type="button" className={styles.promptClose} onClick={onClose} aria-label="Close" title="Close">
        <svg className={styles.promptCloseIcon} viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 3l6 6M9 3l-6 6" />
        </svg>
      </button>
    </section>
  )
}

function FeedbackPrompt({ onDismiss }: { onDismiss: () => void }) {
  return (
    <section role="dialog" aria-labelledby="feedback-title" className={styles.prompt}>
      <h2 id="feedback-title" className={styles.promptTitle}>
        Tell us what you think
      </h2>
      <p className={styles.promptBody}>
        Something not working? A partner you would like to see? Take one minute to help us improve this platform.
      </p>
      <a className={styles.promptAction} href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer">
        Give us feedback <span aria-hidden="true">→</span>
      </a>
      <button type="button" className={styles.promptClose} onClick={onDismiss} aria-label="Dismiss" title="Dismiss">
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
/* Not designed: the year's saving, the screen's one hero card (HANDOFF.md "Containers").
 * While bills are missing, the card ends in a row that adds them: the action sits on the
 * number it completes, and adding the last bill only removes the row. */
function Saved({ savings, pending }: { savings: YearSavings; pending: Redemption[] }) {
  const { year, cents, missing, redemptions } = savings
  const counted = redemptions - missing
  return (
    // A couple of sparkle bursts on each visit, and on any tap, as the end of the page.
    <SparkleBursts as="section" className={styles.hero} autoBursts={2} onInk>
      <dl className={styles.heroFigure}>
        <dt className={styles.heroLabel}>Saved in {year}</dt>
        <dd className={styles.heroValue}>{counted === 0 ? '–' : formatAmount(cents / 100)}</dd>
        <dd className={styles.heroNote}>
          {redemptions === 0
            ? `Nothing redeemed yet in ${year}`
            : `Across ${redemptions} ${redemptions === 1 ? 'redemption' : 'redemptions'}`}
        </dd>
      </dl>
      {pending.length > 0 && (
        <Link to={`/bill/${pending[0]!.id}`} state={{ from: '/profile' }} className={styles.heroAction}>
          <span className={styles.heroActionTitle}>
            {pending.length} {pending.length === 1 ? 'bill' : 'bills'} to add
          </span>
          <svg className={styles.chevron} viewBox="0 0 12 12" aria-hidden="true">
            <path d="M4.5 2.5L8 6l-3.5 3.5" />
          </svg>
        </Link>
      )}
    </SparkleBursts>
  )
}

/* Not designed: the membership in three figures under the email, all about the membership
 * and none repeated from the card. A Swiss grid, as the figures elsewhere: a small
 * uppercase label over the value, hairlines between. The validity follows the card's
 * state (cardState): a lapsed or deactivated membership shows in the warning colour. */
function Membership({ member, partners }: { member: Member; partners: PartnersVisited }) {
  const card = cardState(member, Date.now())
  return (
    <dl className={styles.figures}>
      <div className={styles.figure}>
        <dt className={styles.figureLabel}>Member since</dt>
        <dd className={styles.figureValue}>
          {new Intl.DateTimeFormat('en-GB', { month: 'short', year: 'numeric' }).format(new Date(member.created_at))}
        </dd>
      </div>
      <div className={styles.figure}>
        <dt className={styles.figureLabel}>{card.kind === 'lapsed' ? 'Expired' : 'Valid to'}</dt>
        <dd
          className={`${styles.figureValue} ${
            card.kind === 'inactive' ? styles.figureInactive : card.kind === 'lapsed' ? styles.figureWarning : ''
          }`}
        >
          {card.kind === 'inactive' ? 'Inactive' : formatValidTo(member.expires_at)}
        </dd>
      </div>
      <div className={styles.figure}>
        <dt className={styles.figureLabel}>Partners visited</dt>
        <dd className={styles.figureValue}>
          {partners.visited}
          {partners.of !== null && <span className={styles.figureOf}>/{partners.of}</span>}
        </dd>
      </div>
    </dl>
  )
}

/* One month of history: the newest opens, the rest start closed. The heading is the toggle;
 * the entries open and close smoothly (.reveal) and, closed, are hidden from screen readers. */
function Month({ label, items, defaultOpen }: { label: string; items: Redemption[]; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  const listId = useId()
  // The month's saving, in cents, from the entries with a bill.
  const saved = items.reduce((sum, r) => sum + (r.billAmount === null ? 0 : savingCents(r.billAmount, r.tiers)), 0)
  return (
    <section className={styles.month}>
      <h3 className={styles.monthLabel}>
        <button
          type="button"
          className={styles.monthToggle}
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((o) => !o)}
        >
          {label}
          <span className={styles.monthEnd}>
            {saved > 0 && <span className={styles.monthSaved}>{formatAmount(saved / 100)} saved</span>}
            <svg className={`${styles.monthChevron} ${open ? styles.monthChevronOpen : ''}`} viewBox="0 0 12 12" aria-hidden="true">
              <path d="M2.5 4.5L6 8l3.5-3.5" />
            </svg>
          </span>
        </button>
      </h3>
      <div className={styles.reveal} data-open={open || undefined}>
        <ul id={listId} className={styles.list}>
          {items.map((r) => (
            <HistoryItem key={r.id} r={r} />
          ))}
        </ul>
      </div>
    </section>
  )
}

function HistoryItem({ r }: { r: Redemption }) {
  return (
    <li className={styles.item}>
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
            Add bill <span aria-hidden="true">→</span>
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

type PartnersVisited = { visited: number; of: number | null }

/* Partners redeemed at, out of the partners on /rewards now. Counted only among those, so
 * a partner since retired never makes it read 5/4. Until the list loads (or if it fails),
 * the plain count of partners redeemed at. */
function partnersVisited(rows: Redemption[], rewards: PartnerReward[] | 'loading' | 'error'): PartnersVisited {
  const visited = new Set(rows.map((r) => r.partnerId))
  if (typeof rewards === 'string') return { visited: visited.size, of: null }
  const current = new Set(rewards.map((r) => r.partnerId))
  return { visited: [...current].filter((id) => visited.has(id)).length, of: current.size }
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
