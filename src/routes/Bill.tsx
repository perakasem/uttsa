import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Unavailable, Waiting } from '../components/Status'
import { useAuth } from '../auth/AuthProvider'
import { deleteSelfReport, getRedemption, listHistory, reportBill, undoSelfReport, type Redemption } from '../lib/api/redemptions'
import { fetchInto, historyKey } from '../lib/cache'
import { parseAmount } from '../lib/money'
import { offer } from '../lib/offer'
import styles from './Bill.module.css'

/* `/bill/:id` — the bill prompt after a scan or a self-report (L4, M6; design: BillPrompt,
 * BillSelfReport). Skip and Submit are the same size: skipping must be as easy as
 * answering. A skipped prompt stays in history. */

/* undo_self_report refuses after this; the button goes with it. */
const UNDO_WINDOW_MS = 10 * 60 * 1000

export default function Bill() {
  const { id } = useParams<{ id: string }>()
  // The card hands over the redemption it fetched during the scan transition, so the
  // prompt shows at once instead of loading.
  const handed = (useLocation().state as { redemption?: Redemption } | null)?.redemption
  const [redemption, setRedemption] = useState<Redemption | null | 'loading' | 'error'>(
    handed && handed.id === id ? handed : 'loading',
  )

  useEffect(() => {
    if (handed?.id === id) return
    let cancelled = false
    getRedemption(id!)
      .then((r) => !cancelled && setRedemption(r))
      .catch(() => !cancelled && setRedemption('error'))
    return () => {
      cancelled = true
    }
  }, [id, handed])

  if (redemption === 'loading') return <Waiting />
  if (redemption === 'error') return <Unavailable />
  if (redemption === null) return <NotFound />
  return <BillForm redemption={redemption} />
}

function BillForm({ redemption: r }: { redemption: Redemption }) {
  const navigate = useNavigate()
  const location = useLocation()
  const back = (location.state as { from?: string } | null)?.from ?? '/'
  const [typed, setTyped] = useState(r.billAmount === null ? '' : r.billAmount.toFixed(2))
  const [busy, setBusy] = useState<'saving' | 'undoing' | 'removing' | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Opened from history on a bill already given: the same screen, worded as a correction.
  const editing = r.billAmount !== null
  const selfReported = r.method === 'self_reported'
  // Opened from history, a self-report can be removed at any age (delete_self_report).
  // Straight after logging it, it is the 10-minute Undo (undo_self_report), as before.
  const fromHistory = back === '/profile'
  const canRemove = selfReported && fromHistory
  const canUndo = selfReported && !fromHistory && Date.now() - Date.parse(r.createdAt) < UNDO_WINDOW_MS
  const { state: auth } = useAuth()
  const memberId = auth.status === 'signed-in' ? auth.member?.id : undefined
  const reward = rewardLabel(r)
  const time = new Intl.DateTimeFormat('en-GB', { hour: 'numeric', minute: '2-digit', hour12: true }).format(
    new Date(r.createdAt),
  )

  async function submit(event: FormEvent) {
    event.preventDefault()
    const amount = parseAmount(typed)
    if (!amount) {
      setError('Enter the total in dollars, like 24.50.')
      return
    }
    setBusy('saving')
    setError(null)
    try {
      await reportBill(r.id, amount)
      navigate(back, { replace: true })
    } catch {
      setBusy(null)
      setError('Couldn’t save the bill. Check your connection and try again.')
    }
  }

  async function undo() {
    setBusy('undoing')
    setError(null)
    try {
      await undoSelfReport(r.id)
      navigate('/', { replace: true })
    } catch {
      setBusy(null)
      setError('Couldn’t undo. Self-reports can be undone for 10 minutes.')
    }
  }

  async function remove() {
    setBusy('removing')
    setError(null)
    try {
      await deleteSelfReport(r.id)
      // Refresh history before going back to it, so the removed entry is not shown again.
      if (memberId) await fetchInto(historyKey(memberId), () => listHistory(memberId)).catch(() => {})
      navigate(back, { replace: true })
    } catch {
      setBusy(null)
      setError('Couldn’t remove it. Check your connection and try again.')
    }
  }

  return (
    <main className={styles.screen}>
      {/* Not designed: the stacked lines, the time then the reward on the second, and a
       * self-report set the same way as a scan (its own design had a card with smaller
       * text), with Undo on the right. The tick spans the two lines' lettering. */}
      <div className={styles.redeemed}>
        <svg className={styles.tick} viewBox="0 0 18 18" aria-hidden="true">
          <circle cx="9" cy="9" r="8.25" />
          <path d="M5.2 9.3l2.5 2.4 5-5.2" />
        </svg>
        <span className={styles.redeemedText}>
          <span className={styles.redeemedAt}>
            {selfReported ? 'Logged' : 'Redeemed'} at {r.partnerName}
          </span>
          <span className={styles.redeemedMeta}>
            {selfReported && 'Self-reported · '}
            {time}
            {reward && ` · ${reward}`}
          </span>
        </span>
        {canUndo && (
          <button type="button" className={styles.undo} onClick={() => void undo()} disabled={busy !== null}>
            {busy === 'undoing' ? 'Undoing…' : 'Undo'}
          </button>
        )}
        {canRemove && (
          <button type="button" className={styles.undo} onClick={() => void remove()} disabled={busy !== null}>
            {busy === 'removing' ? 'Removing…' : 'Remove'}
          </button>
        )}
      </div>

      <form id="bill" className={styles.form} onSubmit={submit}>
        <h1 className={styles.title}>{editing ? 'Edit the bill' : 'What was the bill?'}</h1>

        <div className={styles.field}>
          <label htmlFor="bill-amount" className={styles.label}>
            Total before discount, CAD
          </label>
          <div className={styles.amountRow}>
            <span className={styles.dollar} aria-hidden="true">
              $
            </span>
            <input
              id="bill-amount"
              className={styles.amount}
              type="text"
              inputMode="decimal"
              autoComplete="off"
              placeholder="0.00"
              value={typed}
              onChange={(e) => {
                setTyped(e.target.value)
                setError(null)
              }}
              aria-invalid={error !== null}
              aria-describedby={error ? 'bill-error' : undefined}
            />
          </div>
          {/* Not designed: errors. One line under the field. */}
          {error && (
            <span id="bill-error" role="alert" className={styles.error}>
              {error}
            </span>
          )}
        </div>

        <p className={styles.why}>
          Reported spend shows partners what members bring in, and{' '}
          <b>helps us keep these discounts possible.</b>
        </p>
      </form>

      <div className={styles.actions}>
        <button type="button" className={styles.skip} onClick={() => navigate(back, { replace: true })} disabled={busy !== null}>
          {editing ? 'Cancel' : 'Skip'}
        </button>
        <button type="submit" form="bill" className={styles.submit} disabled={busy !== null}>
          {busy === 'saving' ? 'Saving…' : editing ? 'Save' : 'Submit'}
        </button>
      </div>
    </main>
  )
}

/* Not designed: an id that is not one of the member's valid redemptions (undone, someone
 * else's, or mistyped). */
function NotFound() {
  return (
    <main>
      <h1 className={styles.title}>Nothing to add here</h1>
      <p>This redemption isn’t in your history. It may have been undone.</p>
      <Link to="/profile">Go to your history</Link>
    </main>
  )
}

function rewardLabel(r: Redemption): string | null {
  const { headline } = offer(r.tiers)
  return headline ? `${headline} off` : r.rewardTitle
}
