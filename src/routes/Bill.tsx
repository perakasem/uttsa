import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Unavailable, Waiting } from '../components/Status'
import { getRedemption, reportBill, undoSelfReport, type Redemption } from '../lib/api/redemptions'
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
  const [redemption, setRedemption] = useState<Redemption | null | 'loading' | 'error'>('loading')

  useEffect(() => {
    let cancelled = false
    getRedemption(id!)
      .then((r) => !cancelled && setRedemption(r))
      .catch(() => !cancelled && setRedemption('error'))
    return () => {
      cancelled = true
    }
  }, [id])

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
  const [busy, setBusy] = useState<'saving' | 'undoing' | null>(null)
  const [error, setError] = useState<string | null>(null)

  const selfReported = r.method === 'self_reported'
  const canUndo = selfReported && Date.now() - Date.parse(r.createdAt) < UNDO_WINDOW_MS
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

  return (
    <main className={`${styles.screen} ${selfReported ? styles.selfReported : ''}`}>
      {selfReported ? (
        <div className={styles.logged}>
          <div className={styles.loggedText}>
            <span className={styles.loggedTitle}>
              Logged at {r.partnerName}
              {reward && ` · ${reward}`}
            </span>
            <span className={styles.loggedMeta}>Self-reported · {time}</span>
          </div>
          {canUndo && (
            <button type="button" className={styles.undo} onClick={() => void undo()} disabled={busy !== null}>
              {busy === 'undoing' ? 'Undoing…' : 'Undo'}
            </button>
          )}
        </div>
      ) : (
        <div className={styles.redeemed}>
          <svg className={styles.tick} viewBox="0 0 18 18" aria-hidden="true">
            <circle cx="9" cy="9" r="8.25" />
            <path d="M5.2 9.3l2.5 2.4 5-5.2" />
          </svg>
          <span className={styles.redeemedText}>
            <span className={styles.redeemedAt}>Redeemed at {r.partnerName}</span>
            {reward && ` · ${reward}`}
          </span>
          <span className={styles.time}>{time}</span>
        </div>
      )}

      <form id="bill" className={styles.form} onSubmit={submit}>
        <h1 className={styles.title}>What was the bill?</h1>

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
          {selfReported ? 'that is what keeps these discounts possible.' : <b>that is what keeps these discounts possible.</b>}
        </p>
      </form>

      <div className={styles.actions}>
        <button type="button" className={styles.skip} onClick={() => navigate(back, { replace: true })} disabled={busy !== null}>
          Skip
        </button>
        <button type="submit" form="bill" className={styles.submit} disabled={busy !== null}>
          {busy === 'saving' ? 'Saving…' : 'Submit'}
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
      <Link to="/history">Go to history</Link>
    </main>
  )
}

function rewardLabel(r: Redemption): string | null {
  const { headline } = offer(r.tiers)
  return headline ? `${headline} off` : r.rewardTitle
}
