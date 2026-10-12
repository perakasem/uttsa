import { useEffect, useState, type ReactNode } from 'react'

import { Alert } from '../../components/Status'
import { ALL, allLogRows, deleteRedemption, logPage, partnerNames, type LogFilters, type LogRow } from '../../lib/api/dashboard'
import { download } from '../../lib/csv'
import { logCsv, METHOD_LABEL, RESULT_LABEL } from '../../lib/logExport'
import { formatAmount } from '../../lib/money'
import admin from './AdminMembers.module.css'
import styles from './AdminLog.module.css'

/* AdminLog.dc.html (L2): every scan, rejections included, with filters and the CSV
 * export. The design's "Flagged repeats" filter is left out: a repeat inside a minute
 * writes no row (ARCHITECTURE verify_scan rules), so there is nothing to filter. */

const PAGE_SIZE = 25

type Range = 'all' | '8w' | 'month'

function sinceFor(range: Range): string | null {
  const now = new Date()
  if (range === '8w') return new Date(now.getTime() - 56 * 86_400_000).toISOString()
  if (range === 'month') return new Date(now.getFullYear(), now.getMonth(), 1).toISOString()
  return null
}

export default function AdminLog() {
  const [range, setRange] = useState<Range>('all')
  const [filters, setFilters] = useState<Omit<LogFilters, 'since'>>(ALL)
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ rows: LogRow[]; total: number } | null>(null)
  const [partners, setPartners] = useState<{ id: string; name: string }[]>([])
  const [loadError, setLoadError] = useState(false)
  // Bumped after a delete, to read the page (and its total) again.
  const [reloads, setReloads] = useState(0)
  const query: LogFilters = { ...filters, since: sinceFor(range) }

  useEffect(() => {
    partnerNames()
      .then(setPartners)
      .catch(() => setLoadError(true))
  }, [])

  useEffect(() => {
    let cancelled = false
    logPage({ ...filters, since: sinceFor(range) }, offset, PAGE_SIZE)
      .then((p) => {
        if (cancelled) return
        setPage(p)
        setLoadError(false)
      })
      .catch(() => !cancelled && setLoadError(true))
    return () => {
      cancelled = true
    }
  }, [filters, range, offset, reloads])

  const set = (patch: Partial<Omit<LogFilters, 'since'>>) => {
    setFilters((f) => ({ ...f, ...patch }))
    setOffset(0)
  }

  return (
    <>
      <header className={admin.header}>
        <div className={admin.titleBlock}>
          <h1 className={admin.title}>Redemption log</h1>
          <span className={admin.summary}>
            Every scan, including rejections{page && ` · ${page.total} ${page.total === 1 ? 'row' : 'rows'} in range`}
          </span>
        </div>
        <ExportButton filters={query} className={admin.primary} />
      </header>

      <div role="group" aria-label="Filters" className={styles.filters}>
        <Filter id="lf-range" label="Dates" value={range} onChange={(v) => (setRange(v as Range), setOffset(0))}>
          <option value="all">All time</option>
          <option value="8w">Last 8 weeks</option>
          <option value="month">This month</option>
        </Filter>
        <Filter id="lf-partner" label="Partner" value={filters.partnerId ?? ''} onChange={(v) => set({ partnerId: v || null })}>
          <option value="">All partners</option>
          {partners.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Filter>
        <Filter
          id="lf-result"
          label="Result"
          value={filters.result ?? ''}
          onChange={(v) => set({ result: (v || null) as LogFilters['result'] })}
        >
          <option value="">All results</option>
          <option value="valid">Valid</option>
          <option value="rejected">Rejected</option>
        </Filter>
        <Filter
          id="lf-method"
          label="Method"
          value={filters.method ?? ''}
          onChange={(v) => set({ method: (v || null) as LogFilters['method'] })}
        >
          <option value="">All methods</option>
          <option value="scan">Scan</option>
          <option value="manual">Manual</option>
          <option value="self_reported">Self-reported</option>
        </Filter>
      </div>

      {loadError && <Alert title="Couldn’t load the log">Reload the page to try again.</Alert>}
      {page && (
        <LogTable
          rows={page.rows}
          onDeleted={() => {
            // The last row on a later page: step back a page rather than show an empty one.
            if (page.rows.length === 1 && offset > 0) setOffset(Math.max(0, offset - PAGE_SIZE))
            else setReloads((n) => n + 1)
          }}
        />
      )}

      {page && (
        <div className={styles.pager}>
          <span className={admin.summary}>
            {page.total === 0
              ? 'No rows match'
              : `Showing ${offset + 1}–${Math.min(offset + PAGE_SIZE, page.total)} of ${page.total}`}
          </span>
          <div className={styles.pagerButtons}>
            <button
              type="button"
              className={styles.pageButton}
              disabled={offset === 0}
              onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
            >
              Previous
            </button>
            <button
              type="button"
              className={styles.pageButton}
              disabled={offset + PAGE_SIZE >= page.total}
              onClick={() => setOffset((o) => o + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </div>
      )}
    </>
  )
}

function Filter({
  id,
  label,
  value,
  onChange,
  children,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  return (
    <div className={styles.filter}>
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    </div>
  )
}

/* Shared with the Overview. `compact` is the Overview's "Latest scans": no ID or link
 * columns. With `onDeleted` (the log page only), each row ends in Delete, confirmed in its
 * own cell. */
export function LogTable({
  rows,
  compact = false,
  onDeleted,
}: {
  rows: LogRow[]
  compact?: boolean
  onDeleted?: () => void
}) {
  const columns = (compact ? 6 : 7) + (onDeleted ? 1 : 0)
  return (
    <div className={admin.tableScroll}>
      <table className={`${admin.table} ${styles.table}`}>
        <thead>
          <tr>
            <th scope="col">Time</th>
            <th scope="col">Member</th>
            <th scope="col">{compact ? 'Partner' : 'Partner · reward'}</th>
            {!compact && <th scope="col">Scanner link</th>}
            <th scope="col">Method</th>
            <th scope="col">Result</th>
            <th scope="col" className={styles.num}>
              Bill
            </th>
            {onDeleted && <th scope="col" aria-label="Actions" />}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={columns} className={styles.empty}>
                No redemptions yet.
              </td>
            </tr>
          )}
          {rows.map((r) => (
            <tr key={r.id}>
              <td className={styles.time}>{formatTime(r.createdAt, compact)}</td>
              <td>
                <div className={styles.member}>
                  <span className={styles.memberName}>{r.memberName ?? (r.result === 'unrecognised' ? 'Unrecognised' : '—')}</span>
                  {!compact && r.memberCode && <span className={styles.memberCode}>{r.memberCode}</span>}
                </div>
              </td>
              <td>
                {r.partnerName}
                {!compact && r.rewardTitle && <span className={styles.reward}> · {r.rewardTitle}</span>}
              </td>
              {!compact && (
                <td className={styles.small}>{r.linkFingerprint ? `${r.partnerName} · ${r.linkFingerprint.slice(-4)}` : '— member'}</td>
              )}
              <td className={r.method === 'self_reported' ? styles.self : undefined}>{METHOD_LABEL[r.method]}</td>
              <td className={r.result === 'valid' ? styles.valid : styles.rejected}>{RESULT_LABEL[r.result]}</td>
              <td className={`${styles.num} ${styles.small}`}>{r.billAmount === null ? '—' : formatAmount(r.billAmount)}</td>
              {onDeleted && (
                <td>
                  <DeleteEntry row={r} onDeleted={onDeleted} />
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/* Not designed: Delete at the end of a log row, as the roster's: it asks in place first.
 * For an entry that should not count (a test scan, a mistaken lookup, a duplicate). */
function DeleteEntry({ row, onDeleted }: { row: LogRow; onDeleted: () => void }) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  async function remove() {
    setBusy(true)
    setFailed(false)
    try {
      await deleteRedemption(row.id)
      onDeleted()
    } catch {
      setFailed(true)
      setBusy(false)
    }
  }

  if (!confirming) {
    return (
      <div className={admin.rowActions}>
        <button type="button" className={admin.deleteButton} onClick={() => setConfirming(true)}>
          Delete
        </button>
      </div>
    )
  }
  return (
    <div className={admin.rowActions} role="group" aria-label="Delete this entry?">
      {failed && <span className={styles.small}>Couldn’t delete.</span>}
      <button type="button" className={admin.deleteButton} disabled={busy} onClick={remove}>
        {failed ? 'Try again' : 'Delete entry'}
      </button>
      <button type="button" className={admin.rowButton} disabled={busy} onClick={() => setConfirming(false)}>
        Cancel
      </button>
    </div>
  )
}

/* Exports every row matching the filters (the Overview passes none: the whole log). */
export function ExportButton({ filters, className }: { filters: LogFilters; className?: string }) {
  const [state, setState] = useState<'idle' | 'working' | 'failed'>('idle')

  async function run() {
    setState('working')
    try {
      const rows = await allLogRows(filters)
      const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Toronto' }).format(new Date())
      download(`uttsa-redemptions-${today}.csv`, logCsv(rows))
      setState('idle')
    } catch {
      setState('failed')
    }
  }

  return (
    <button type="button" className={className} onClick={() => void run()} disabled={state === 'working'}>
      {state === 'working' ? 'Exporting…' : state === 'failed' ? 'Export failed, retry' : 'Export CSV'}
    </button>
  )
}

/* "8 Oct 19:42:08" in the log; "19:42:08" (today) in the Overview's latest scans. */
function formatTime(iso: string, compact: boolean): string {
  const at = new Date(iso)
  const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(at)
  if (compact && at.toDateString() === new Date().toDateString()) return time
  return `${new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(at)} ${time}`
}
