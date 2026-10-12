import { useCallback, useEffect, useState } from 'react'

import { Alert } from '../../components/Status'
import { approveRequest, declineRequest, listRequests, type MembershipRequest } from '../../lib/api/requests'
import { institutionLabel, levelLabel } from '../../lib/institutions'
import { formatValidTo } from '../../lib/validTo'
import styles from './AdminMembers.module.css'

/* Not designed: membership requests (PRD A6), in the Members screen's table style. Pending
 * requests, oldest first, each with Approve (sends the setup email, as Add member does, and
 * makes them valid to the next 1 May, the end of the academic year) and
 * Decline (sends nothing; the applicant can ask again). A decided request leaves the list. */
export default function AdminRequests() {
  const [requests, setRequests] = useState<MembershipRequest[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)

  const load = useCallback(() => {
    listRequests()
      .then((rows) => {
        setRequests(rows)
        setLoadError(false)
      })
      .catch(() => setLoadError(true))
  }, [])

  useEffect(load, [load])

  function done(id: string, text: string) {
    setRequests((rows) => rows?.filter((row) => row.id !== id) ?? rows)
    setNotice({ ok: true, text })
  }

  return (
    <>
      <header className={styles.header}>
        <div className={styles.titleBlock}>
          <h1 className={styles.title}>Requests</h1>
          {requests && (
            <span className={styles.summary}>
              {requests.length === 0 ? 'No requests waiting' : `${requests.length} waiting`}
            </span>
          )}
        </div>
      </header>

      <section className={styles.roster} aria-label="Membership requests">
        {loadError && <Alert title="Couldn’t load the requests">Reload the page to try again.</Alert>}
        {notice?.ok && (
          <p role="status" className={styles.sent}>
            {notice.text}
          </p>
        )}
        {notice && !notice.ok && <Alert title={notice.text}>Try again.</Alert>}

        {requests && requests.length > 0 && (
          <div className={styles.tableScroll}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Applicant</th>
                  <th scope="col">Level</th>
                  <th scope="col">Institution</th>
                  <th scope="col">Major</th>
                  <th scope="col">Asked</th>
                  <th scope="col" aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {requests.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">
                      <span className={styles.who}>
                        <span className={styles.memberName}>{r.full_name}</span>
                        <span className={styles.memberEmail}>{r.email}</span>
                        {/* A member whose membership ended, asking again: approving renews them. */}
                        {r.renewal && <span className={styles.memberEmail}>Renewal · already a member</span>}
                      </span>
                    </th>
                    <td className={styles.small}>{levelLabel(r.level)}</td>
                    <td className={styles.small}>{institutionLabel(r.institution, r.institution_other)}</td>
                    <td className={styles.small}>{r.major}</td>
                    <td className={styles.small}>
                      <time dateTime={r.created_at}>{formatAsked(r.created_at)}</time>
                    </td>
                    <td>
                      <Decide request={r} onDone={done} onError={(text) => setNotice({ ok: false, text })} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}

function Decide({
  request,
  onDone,
  onError,
}: {
  request: MembershipRequest
  onDone: (id: string, text: string) => void
  onError: (text: string) => void
}) {
  const [busy, setBusy] = useState(false)

  async function approve() {
    setBusy(true)
    const outcome = await approveRequest(request.id)
    setBusy(false)
    if (outcome.ok) {
      const term = outcome.member?.expires_at ? `, valid to ${formatValidTo(outcome.member.expires_at)}` : ''
      return onDone(
        request.id,
        outcome.renewed
          ? `Renewed ${request.full_name}${term}. Their card works again; no email was sent.`
          : `Approved ${request.full_name}${term}. Their setup email is on its way.`,
      )
    }
    if (outcome.reason === 'not-pending') return onDone(request.id, `${request.full_name}’s request was already decided.`)
    onError(
      outcome.reason === 'already-on-roster'
        ? `${request.email} is already on the roster. Decline this request.`
        : outcome.reason === 'not-sent'
          ? `The setup email to ${request.email} couldn’t be sent, so nothing changed.`
          : `Couldn’t approve ${request.full_name}.`,
    )
  }

  async function decline() {
    setBusy(true)
    const outcome = await declineRequest(request.id)
    setBusy(false)
    if (outcome.ok) return onDone(request.id, `Declined ${request.full_name}. No email was sent.`)
    if (outcome.reason === 'not-pending') return onDone(request.id, `${request.full_name}’s request was already decided.`)
    onError(`Couldn’t decline ${request.full_name}.`)
  }

  return (
    <div className={styles.rowActions}>
      <button type="button" className={styles.rowButton} disabled={busy} onClick={approve}>
        Approve
      </button>
      <button type="button" className={styles.rowButton} disabled={busy} onClick={decline}>
        Decline
      </button>
    </div>
  )
}

/* "12 Oct", or with the year when it is not this one. */
function formatAsked(iso: string): string {
  const at = new Date(iso)
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }),
  }).format(at)
}
