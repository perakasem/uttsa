import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { Alert } from '../../components/Status'
import { ALL, logPage, partnerSummary, weekly, type LogRow, type PartnerSummary, type WeekRow } from '../../lib/api/dashboard'
import admin from './AdminMembers.module.css'
import styles from './AdminOverview.module.css'
import { ExportButton, LogTable } from './AdminLog'

/* Dashboard.dc.html (A5, L1). Counts come from v_partner_summary and v_weekly.
 *
 * Departures from the design, each forced by the docs:
 *   * All time, not "last 8 weeks": the views take no date range. The weekly chart is the
 *     last 8 weeks.
 *   * Manual lookups are their own column and figure (BUILD_PLAN gate 6), not folded into
 *     "scanned".
 *   * No "Est. spend" or average bill: the spend estimate is P1 (PRD L4). v_partner_summary
 *     already carries mean_bill for it.
 *   * No repeat-scan count: a repeat inside a minute writes no row (ARCHITECTURE). */

const WEEKS = 8

export default function AdminOverview() {
  const [summary, setSummary] = useState<{ partners: PartnerSummary[]; totals: PartnerSummary | null } | null>(null)
  const [weeks, setWeeks] = useState<WeekRow[] | null>(null)
  const [latest, setLatest] = useState<LogRow[] | null>(null)
  const [loadError, setLoadError] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.all([partnerSummary(), weekly(weekStarts()[0]!), logPage(ALL, 0, 7)])
      .then(([s, w, l]) => {
        if (cancelled) return
        setSummary(s)
        setWeeks(w)
        setLatest(l.rows)
      })
      .catch(() => !cancelled && setLoadError(true))
    return () => {
      cancelled = true
    }
  }, [])

  const t = summary?.totals
  const valid = t ? t.scanned! + t.manual! + t.self_reported! : 0

  return (
    <>
      <header className={admin.header}>
        <div className={admin.titleBlock}>
          <h1 className={admin.title}>Overview</h1>
          <span className={admin.summary}>All time · weekly chart shows the last {WEEKS} weeks</span>
        </div>
        <div className={admin.headerActions}>
          <ExportButton filters={ALL} className={styles.outline} />
          <Link to="/admin/members" className={`${admin.primary} ${styles.linkButton}`}>
            Add members
          </Link>
        </div>
      </header>

      {loadError && <Alert title="Couldn’t load the numbers">Reload the page to try again.</Alert>}

      {t && (
        <section aria-label="Totals" className={styles.kpis}>
          <Kpi label="Scanned" value={t.scanned!} note="Valid scans at the till" />
          <Kpi label="Manual lookups" value={t.manual!} note="Valid lookups by member ID" />
          <Kpi label="Self-reported" value={t.self_reported!} note="Member tapped Redeemed, no scan" />
          <Kpi label="Members redeeming" value={t.members!} note="Unique members with 1+ valid redemption" />
          <Kpi label="Rejected scans" value={t.rejected!} note={`${percent(t.rejected!, t.attempts!)} of all scans and lookups`} />
          <Kpi
            label="Bills reported"
            value={percent(t.bills_reported!, valid)}
            note={`${t.bills_reported} of ${valid} redemptions`}
          />
        </section>
      )}

      {t && weeks && (
        <section className={styles.charts}>
          <WeeklyChart rows={weeks} />
          <Rejections totals={t} />
        </section>
      )}

      {summary && <ByPartner partners={summary.partners} />}

      {latest && (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2>Latest scans</h2>
            <Link to="/admin/log" className={styles.more}>
              Open full log
            </Link>
          </div>
          <LogTable rows={latest} compact />
        </section>
      )}
    </>
  )
}

function Kpi({ label, value, note }: { label: string; value: number | string; note: string }) {
  return (
    <div className={styles.kpi}>
      <span className={styles.kpiLabel}>{label}</span>
      <data className={styles.kpiValue} value={String(value)}>
        {value}
      </data>
      <span className={styles.kpiNote}>{note}</span>
    </div>
  )
}

/* Valid redemptions per week, all methods. One series, so no legend: the heading names
 * it. Every bar is labelled with its value (eight bars, no crowding); hovering shows the
 * split by method; the hidden table is the same data for screen readers. */
function WeeklyChart({ rows }: { rows: WeekRow[] }) {
  const weeks = weekStarts().map((start) => {
    const inWeek = rows.filter((r) => r.week_start === start)
    const sum = (key: 'scanned' | 'manual' | 'self_reported') => inWeek.reduce((n, r) => n + (r[key] ?? 0), 0)
    const scanned = sum('scanned')
    const manual = sum('manual')
    const selfReported = sum('self_reported')
    return { start, label: shortDate(start), scanned, manual, selfReported, total: scanned + manual + selfReported }
  })
  const max = Math.max(1, ...weeks.map((w) => w.total))
  const peak = Math.max(...weeks.map((w) => w.total))

  return (
    <div className={styles.chartBlock}>
      <h2>Redemptions per week</h2>
      <div
        role="img"
        aria-label={`Valid redemptions per week for the last ${WEEKS} weeks, from ${weeks[0]!.total} to ${weeks[WEEKS - 1]!.total}, peak ${peak}`}
        className={styles.bars}
      >
        {weeks.map((w) => (
          <div
            key={w.start}
            className={styles.barColumn}
            title={`Week of ${w.label}: ${w.total} (scanned ${w.scanned}, manual ${w.manual}, self-reported ${w.selfReported})`}
          >
            <span className={styles.barValue}>{w.total}</span>
            <div className={styles.bar} style={{ height: `${(w.total / max) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className={styles.barLabels} aria-hidden="true">
        {weeks.map((w) => (
          <span key={w.start}>{w.label}</span>
        ))}
      </div>
      <table className={styles.visuallyHidden}>
        <caption>Valid redemptions per week</caption>
        <thead>
          <tr>
            <th scope="col">Week of</th>
            <th scope="col">Scanned</th>
            <th scope="col">Manual</th>
            <th scope="col">Self-reported</th>
            <th scope="col">Total</th>
          </tr>
        </thead>
        <tbody>
          {weeks.map((w) => (
            <tr key={w.start}>
              <th scope="row">{w.label}</th>
              <td>{w.scanned}</td>
              <td>{w.manual}</td>
              <td>{w.selfReported}</td>
              <td>{w.total}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Rejections({ totals: t }: { totals: PartnerSummary }) {
  const reasons = [
    { label: 'Code expired', n: t.rejected_expired! },
    { label: 'Member inactive', n: t.rejected_inactive! },
    { label: 'Unrecognised code', n: t.rejected_unrecognised! },
  ]
  const max = Math.max(1, ...reasons.map((r) => r.n))
  return (
    <div className={styles.chartBlock}>
      <div className={styles.sectionHead}>
        <h2>Rejected scans</h2>
        <span className={styles.aside}>
          {t.rejected} of {t.attempts} scans and lookups
        </span>
      </div>
      <div className={styles.reasons}>
        {reasons.map((r) => (
          <div key={r.label} className={styles.reason}>
            <div className={styles.reasonHead}>
              <span>{r.label}</span>
              <data value={String(r.n)} className={styles.reasonN}>
                {r.n}
              </data>
            </div>
            <div className={styles.track}>
              <div className={styles.fillRed} style={{ width: `${(r.n / max) * 100}%` }} />
            </div>
          </div>
        ))}
      </div>
      <p className={styles.aside}>Every rejection is in the log, with the partner link that scanned it.</p>
    </div>
  )
}

function ByPartner({ partners }: { partners: PartnerSummary[] }) {
  const max = Math.max(1, ...partners.map((p) => p.scanned ?? 0))
  return (
    <section className={styles.section}>
      <div className={styles.sectionHead}>
        <h2>By partner</h2>
        <span className={styles.aside}>Self-reported redemptions are counted apart from scans.</span>
      </div>
      <div className={admin.tableScroll}>
        <table className={`${admin.table} ${styles.partnerTable}`}>
          <thead>
            <tr>
              <th scope="col">Partner</th>
              <th scope="col">Reward</th>
              <th scope="col" className={styles.scannedCol}>
                Scanned
              </th>
              <th scope="col" className={styles.num}>
                Manual
              </th>
              <th scope="col" className={styles.num}>
                Self-reported
              </th>
              <th scope="col" className={styles.num}>
                Members
              </th>
              <th scope="col" className={styles.num}>
                Bills reported
              </th>
              <th scope="col" className={styles.num}>
                Rejected
              </th>
            </tr>
          </thead>
          <tbody>
            {partners.map((p) => {
              const valid = p.scanned! + p.manual! + p.self_reported!
              return (
                <tr key={p.partner_id}>
                  <th scope="row" className={styles.partnerName}>
                    {p.partner_name}
                  </th>
                  <td>{p.reward_title ?? '—'}</td>
                  <td>
                    <div className={styles.scannedCell}>
                      <span className={styles.scannedN}>{p.scanned}</span>
                      <div className={styles.track}>
                        <div className={styles.fill} style={{ width: `${(p.scanned! / max) * 100}%` }} />
                      </div>
                    </div>
                  </td>
                  <td className={styles.num}>{p.manual}</td>
                  <td className={`${styles.num} ${styles.self}`}>{p.self_reported}</td>
                  <td className={styles.num}>{p.members}</td>
                  <td className={styles.num}>
                    {p.bills_reported} · {percent(p.bills_reported!, valid)}
                  </td>
                  <td className={styles.num}>{p.rejected}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function percent(n: number, of: number): string {
  return of === 0 ? '0%' : `${Math.round((n / of) * 100)}%`
}

/* The Monday starting each of the last WEEKS Toronto weeks, oldest first, as v_weekly
 * writes them ('YYYY-MM-DD'). */
function weekStarts(): string[] {
  const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Toronto' }).format(new Date())
  const day = new Date(`${today}T00:00:00Z`)
  const monday = day.getTime() - ((day.getUTCDay() + 6) % 7) * 86_400_000
  return Array.from({ length: WEEKS }, (_, i) =>
    new Date(monday - (WEEKS - 1 - i) * 7 * 86_400_000).toISOString().slice(0, 10),
  )
}

/* '2026-08-10' -> '10 Aug'. */
function shortDate(isoDate: string): string {
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(
    new Date(`${isoDate}T00:00:00Z`),
  )
}
