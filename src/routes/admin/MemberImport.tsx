import { useState } from 'react'

import { Alert } from '../../components/Status'
import { inviteMember } from '../../lib/api/members'
import { parseMemberImport, type ImportRow } from '../../lib/memberImport'
import admin from './AdminMembers.module.css'
import styles from './MemberImport.module.css'

/* The CSV import preview (A1). Not designed (HANDOFF "Not designed yet"): a plain table in
 * the roster's style. Nothing is sent until the admin presses Send; each invite then goes
 * through invite-member, one at a time, exactly as a single add does, so every member
 * gets the same row, secret and email. */

type Outcome = { kind: 'sent' } | { kind: 'failed'; message: string }

export function MemberImport({
  file,
  roster,
  onClose,
  onSent,
}: {
  file: { name: string; text: string }
  roster: ReadonlySet<string>
  onClose: () => void
  onSent: () => void
}) {
  const [parsed] = useState(() => parseMemberImport(file.text, roster))
  const [outcomes, setOutcomes] = useState<Record<number, Outcome>>({})
  const [sending, setSending] = useState(false)
  const [done, setDone] = useState(false)

  if (!parsed.ok) {
    return (
      <section aria-label="Import" className={styles.panel}>
        <Alert title={`Can’t import ${file.name}`}>{parsed.error}</Alert>
        <button type="button" className={styles.secondary} onClick={onClose}>
          Close
        </button>
      </section>
    )
  }

  const ready = parsed.rows.filter((r) => r.problem === null)
  const problems = parsed.rows.length - ready.length
  const sent = Object.values(outcomes).filter((o) => o.kind === 'sent').length
  const failed = Object.values(outcomes).filter((o) => o.kind === 'failed').length

  async function send() {
    setSending(true)
    for (const row of ready) {
      if (outcomes[row.line]?.kind === 'sent') continue
      const outcome = await inviteMember({ fullName: row.name, email: row.email, expiresAt: row.expiresAt })
      setOutcomes((o) => ({
        ...o,
        [row.line]: outcome.ok ? { kind: 'sent' } : { kind: 'failed', message: failureText(outcome.reason) },
      }))
    }
    setSending(false)
    setDone(true)
    onSent()
  }

  return (
    <section aria-label="Import preview" className={styles.panel}>
      <div className={styles.head}>
        <div className={admin.titleBlock}>
          <h2 className={admin.addTitle}>Import {file.name}</h2>
          <span className={admin.summary}>
            {done
              ? `${sent} invited${failed > 0 ? ` · ${failed} failed` : ''}${problems > 0 ? ` · ${problems} skipped` : ''}`
              : `${ready.length} ready to invite${problems > 0 ? ` · ${problems} with problems, which will be skipped` : ''}`}
          </span>
        </div>
        <div className={admin.headerActions}>
          <button type="button" className={styles.secondary} onClick={onClose} disabled={sending}>
            {done ? 'Close' : 'Cancel'}
          </button>
          {!done && (
            <button type="button" className={admin.primary} onClick={() => void send()} disabled={sending || ready.length === 0}>
              {sending
                ? `Sending ${sent + failed + 1} of ${ready.length}…`
                : `Send ${ready.length} ${ready.length === 1 ? 'invite' : 'invites'}`}
            </button>
          )}
        </div>
      </div>

      <div className={admin.tableScroll}>
        <table className={`${admin.table} ${styles.table}`}>
          <thead>
            <tr>
              <th scope="col">Line</th>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">Valid to</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {parsed.rows.map((row) => (
              <tr key={row.line}>
                <td className={admin.small}>{row.line}</td>
                <td className={styles.name}>{row.name || '—'}</td>
                <td>{row.email || '—'}</td>
                <td className={admin.small}>{row.validTo || '—'}</td>
                <Status row={row} outcome={outcomes[row.line]} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Status({ row, outcome }: { row: ImportRow; outcome: Outcome | undefined }) {
  if (row.problem) return <td className={`${admin.status} ${admin.off}`}>{row.problem}</td>
  if (!outcome) return <td className={admin.status}>Ready</td>
  if (outcome.kind === 'sent') return <td className={`${admin.status} ${admin.ok}`}>Invited</td>
  return <td className={`${admin.status} ${admin.off}`}>{outcome.message}</td>
}

function failureText(reason: string): string {
  switch (reason) {
    case 'already-on-roster':
      return 'Already on the roster'
    case 'invalid':
      return 'Rejected: check the details'
    case 'not-sent':
      return 'Email didn’t send; not added'
    case 'forbidden':
      return 'Admins only'
    default:
      return 'Failed; try again'
  }
}
