import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent } from 'react'

import { Alert } from '../../components/Status'
import { deleteMember, inviteMember, listMembers, updateMember, type RosterMember } from '../../lib/api/members'
import { institutionLabel, levelLabel } from '../../lib/institutions'
import { expiresAtFromValidTo, formatValidTo, validToFromExpiresAt } from '../../lib/validTo'
import styles from './AdminMembers.module.css'
import { MemberImport } from './MemberImport'

/* AdminMembers.dc.html: the roster, "Add member" and "Import CSV" (A1), and per-row
 * actions: Deactivate / Reactivate (A4) as designed, plus Renew, Edit (rename, valid to)
 * and Delete, which are not designed and built plain. Not yet built: search and status
 * filters, Resend link, and the redemptions column. */
export default function AdminMembers() {
  const [members, setMembers] = useState<RosterMember[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const fileField = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState<{ name: string; text: string } | null>(null)
  const [editing, setEditing] = useState<{ id: string; renew: boolean } | null>(null)
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)

  const load = useCallback(() => {
    listMembers()
      .then((rows) => {
        setMembers(rows)
        setLoadError(false)
      })
      .catch(() => setLoadError(true))
  }, [])

  useEffect(load, [load])

  const counts = summarise(members ?? [])

  function replace(member: RosterMember) {
    setMembers((rows) => rows?.map((row) => (row.id === member.id ? member : row)) ?? rows)
  }

  return (
    <>
      <header className={`${styles.header} ${styles.besideAdd}`}>
        <div className={styles.titleBlock}>
          <h1 className={styles.title}>Members</h1>
          {members && (
            <span className={styles.summary}>
              {counts.total} members · {counts.active} active · {counts.inactive} inactive
              {counts.invited > 0 && ` · ${counts.invited} setup pending`}
            </span>
          )}
        </div>
        <div className={styles.headerActions}>
          <input
            ref={fileField}
            type="file"
            accept=".csv,text/csv"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) void file.text().then((text) => setImporting({ name: file.name, text }))
            }}
          />
          <button type="button" className={styles.secondary} onClick={() => fileField.current?.click()} disabled={!members}>
            Import CSV
          </button>
        </div>
      </header>

      <div className={`${styles.body} ${styles.besideAdd}`}>
        <section className={styles.roster} aria-label="Roster">
          {loadError && <Alert title="Couldn’t load the roster">Reload the page to try again.</Alert>}
          {notice?.ok && (
            <p role="status" className={styles.sent}>
              {notice.text}
            </p>
          )}
          {notice && !notice.ok && <Alert title={notice.text}>Try again.</Alert>}
          {importing && members && (
            <MemberImport
              file={importing}
              roster={new Set(members.map((m) => m.email))}
              onClose={() => setImporting(null)}
              onSent={load}
            />
          )}
          <div className={styles.tableScroll}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Member</th>
                  <th scope="col">Details</th>
                  <th scope="col">Marketing</th>
                  <th scope="col">ID</th>
                  <th scope="col">Status</th>
                  <th scope="col">Valid to</th>
                  <th scope="col">Setup</th>
                  <th scope="col" aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {members?.map((m) => {
                  const status = statusOf(m)
                  return (
                    <Fragment key={m.id}>
                      <tr>
                        <th scope="row">
                          <span className={styles.memberName}>{m.full_name}</span>
                          {m.preferred_name && <span className={styles.memberEmail}>Goes by {m.preferred_name}</span>}
                          <span className={styles.memberEmail}>{m.email}</span>
                        </th>
                        {/* Not designed: what they gave when they asked to join or set up.
                         * Members from before those questions have none. */}
                        <td className={styles.small}>
                          {m.level && m.institution ? (
                            <span className={styles.stack}>
                              <span>
                                {levelLabel(m.level)} · {institutionLabel(m.institution, m.institution_other)}
                              </span>
                              {m.major && <span className={styles.memberEmail}>{m.major}</span>}
                            </span>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className={styles.small}>
                          {m.marketing_consent_at ? (
                            <span className={styles.stack}>
                              <span>Opted in</span>
                              <span className={styles.memberEmail}>{formatConsent(m.marketing_consent_at)}</span>
                            </span>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className={styles.small}>{m.member_code}</td>
                        <td className={`${styles.status} ${styles[status.tone]}`}>{status.label}</td>
                        <td className={styles.small}>{formatValidTo(m.expires_at)}</td>
                        <td>{m.status === 'invited' ? 'Link sent' : 'Done'}</td>
                        <td>
                          <RowActions
                            member={m}
                            editing={editing?.id === m.id}
                            onEdit={(renew) => {
                              setNotice(null)
                              setEditing({ id: m.id, renew })
                            }}
                            onChanged={(member) => {
                              setNotice(null)
                              replace(member)
                            }}
                            onError={(text) => setNotice({ ok: false, text })}
                          />
                        </td>
                      </tr>
                      {editing?.id === m.id && (
                        <tr className={styles.editRow}>
                          <td colSpan={8}>
                            <MemberEditor
                              member={m}
                              renew={editing.renew}
                              onCancel={() => setEditing(null)}
                              onSaved={(member) => {
                                setEditing(null)
                                replace(member)
                                setNotice({ ok: true, text: `Saved ${member.full_name}.` })
                              }}
                              onDeleted={(outcome) => {
                                setEditing(null)
                                setNotice({
                                  ok: true,
                                  text:
                                    outcome === 'deleted'
                                      ? `Deleted ${m.full_name}.`
                                      : `${m.full_name} has redemptions, so they were kept for the log and their membership ended today. Renew brings them back.`,
                                })
                                load()
                              }}
                            />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
          {members && <span className={styles.summary}>{members.length} members</span>}
        </section>

        <AddMember onAdded={load} />
      </div>
    </>
  )
}

function AddMember({ onAdded }: { onAdded: () => void }) {
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [validTo, setValidTo] = useState('')
  const [sending, setSending] = useState(false)
  const [result, setResult] = useState<{ ok: true; email: string } | { ok: false; title: string; detail: string } | null>(
    null,
  )

  async function submit(event: FormEvent) {
    event.preventDefault()
    setSending(true)
    setResult(null)
    const outcome = await inviteMember({ fullName, email, expiresAt: expiresAtFromValidTo(validTo) })
    setSending(false)
    if (outcome.ok) {
      setResult({ ok: true, email: outcome.member.email })
      setFullName('')
      setEmail('')
      setValidTo('')
      onAdded()
      return
    }
    setResult({ ok: false, ...describeFailure(outcome.reason, outcome.message) })
  }

  return (
    <aside aria-label="Add member" className={styles.add}>
      <div className={styles.addHeading}>
        <h2 className={styles.addTitle}>Add member</h2>
        <p className={styles.addLede}>Adding emails their setup link straight away.</p>
      </div>
      <form className={styles.addForm} onSubmit={submit}>
        <div className={styles.field}>
          <label htmlFor="am-name">Full name</label>
          <input
            id="am-name"
            type="text"
            required
            maxLength={200}
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />
        </div>
        <div className={styles.field}>
          <label htmlFor="am-email">Email</label>
          <input id="am-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className={styles.field}>
          <label htmlFor="am-exp">
            Valid to <span className={styles.optional}>(optional)</span>
          </label>
          <input id="am-exp" type="date" value={validTo} onChange={(e) => setValidTo(e.target.value)} />
          <span className={styles.hint}>Leave empty to keep active until deactivated.</span>
        </div>
        <button type="submit" className={styles.submit} disabled={sending}>
          {sending ? 'Sending…' : 'Add and send link'}
        </button>
      </form>
      {result?.ok && (
        <p role="status" className={styles.sent}>
          Setup link sent to {result.email}.
        </p>
      )}
      {result && !result.ok && <Alert title={result.title}>{result.detail}</Alert>}
      <div className={styles.importNote}>
        <span className={styles.importTitle}>Adding many?</span>
        <span className={styles.addLede}>
          Import a CSV with columns <span className={styles.columns}>name, email, valid_to</span>. You’ll see a preview
          before any links go out.
        </span>
      </div>
    </aside>
  )
}

/* The design's one action per row (Deactivate / Reactivate), with Renew in its place for
 * an expired member, then Edit. Invited members have no status action: setup decides it. */
function RowActions({
  member,
  editing,
  onEdit,
  onChanged,
  onError,
}: {
  member: RosterMember
  editing: boolean
  onEdit: (renew: boolean) => void
  onChanged: (member: RosterMember) => void
  onError: (text: string) => void
}) {
  const [busy, setBusy] = useState(false)

  async function setStatus(status: 'active' | 'inactive') {
    setBusy(true)
    try {
      onChanged(await updateMember(member.id, { status }))
    } catch {
      onError(status === 'inactive' ? `Couldn’t deactivate ${member.full_name}` : `Couldn’t reactivate ${member.full_name}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={styles.rowActions}>
      {member.status === 'inactive' && (
        <button type="button" className={styles.rowButton} disabled={busy} onClick={() => setStatus('active')}>
          Reactivate
        </button>
      )}
      {member.status === 'active' && isExpired(member) && (
        <button type="button" className={styles.rowButton} disabled={editing} onClick={() => onEdit(true)}>
          Renew
        </button>
      )}
      {member.status === 'active' && !isExpired(member) && (
        <button type="button" className={styles.rowButton} disabled={busy} onClick={() => setStatus('inactive')}>
          Deactivate
        </button>
      )}
      <button type="button" className={styles.rowButton} disabled={editing} onClick={() => onEdit(false)}>
        Edit
      </button>
    </div>
  )
}

/* Not designed: the inline editor under a row. Name and valid to, Save, and Delete with a
 * confirm step that says what will happen. Renew opens it with valid to focused. */
function MemberEditor({
  member,
  renew,
  onCancel,
  onSaved,
  onDeleted,
}: {
  member: RosterMember
  renew: boolean
  onCancel: () => void
  onSaved: (member: RosterMember) => void
  onDeleted: (outcome: 'deleted' | 'expired') => void
}) {
  const initialValidTo = member.expires_at ? validToFromExpiresAt(member.expires_at) : ''
  const [name, setName] = useState(member.full_name)
  const [validTo, setValidTo] = useState(initialValidTo)
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = `edit-${member.id}`

  async function save(event: FormEvent) {
    event.preventDefault()
    setError(null)
    const changes: { fullName?: string; expiresAt?: string | null } = {}
    if (name.trim() !== member.full_name) changes.fullName = name
    if (validTo !== initialValidTo) {
      const expiresAt = expiresAtFromValidTo(validTo)
      if (expiresAt && Date.parse(expiresAt) <= Date.now()) {
        setError('Valid to has passed. Pick a later date, or leave it empty for no end date.')
        return
      }
      changes.expiresAt = expiresAt
    }
    if (Object.keys(changes).length === 0) {
      onCancel()
      return
    }
    setBusy(true)
    try {
      onSaved(await updateMember(member.id, changes))
    } catch {
      setBusy(false)
      setError('Couldn’t save. Try again.')
    }
  }

  async function remove() {
    setError(null)
    setBusy(true)
    try {
      onDeleted(await deleteMember(member.id))
    } catch {
      setBusy(false)
      setConfirming(false)
      setError('Couldn’t delete. Try again.')
    }
  }

  if (confirming) {
    return (
      <div className={styles.editor}>
        <p className={styles.confirmText}>
          Delete {member.full_name}? If they have any redemptions they’re kept for the log instead, and their
          membership ends today.
        </p>
        <div className={styles.editorActions}>
          <button type="button" className={styles.deleteButton} disabled={busy} onClick={remove}>
            {busy ? 'Deleting…' : 'Delete'}
          </button>
          <button type="button" className={styles.rowButton} disabled={busy} onClick={() => setConfirming(false)}>
            Keep
          </button>
        </div>
      </div>
    )
  }

  return (
    <form className={styles.editor} onSubmit={save}>
      <div className={styles.editorFields}>
        <div className={styles.field}>
          <label htmlFor={`${id}-name`}>Full name</label>
          <input
            id={`${id}-name`}
            type="text"
            required
            maxLength={200}
            value={name}
            autoFocus={!renew}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className={styles.field}>
          <label htmlFor={`${id}-valid`}>Valid to</label>
          <input
            id={`${id}-valid`}
            type="date"
            value={validTo}
            autoFocus={renew}
            onChange={(e) => setValidTo(e.target.value)}
          />
          <span className={styles.hint}>
            {renew ? 'The new last day of membership. Empty for no end date.' : 'Empty for no end date.'}
          </span>
        </div>
      </div>
      {error && <Alert title={error} />}
      <div className={styles.editorActions}>
        <button type="submit" className={styles.submit} disabled={busy || !name.trim()}>
          {renew ? 'Renew' : 'Save'}
        </button>
        <button type="button" className={styles.rowButton} disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className={`${styles.deleteButton} ${styles.editorDelete}`} disabled={busy} onClick={() => setConfirming(true)}>
          Delete member
        </button>
      </div>
    </form>
  )
}

function describeFailure(reason: string, message: string): { title: string; detail: string } {
  switch (reason) {
    case 'already-on-roster':
      return { title: 'Already on the roster', detail: 'That email belongs to an existing member.' }
    case 'invalid':
      return { title: 'Check the details', detail: message }
    case 'not-sent':
      return { title: 'The setup email didn’t send', detail: 'Nobody was added. Try again in a minute.' }
    case 'forbidden':
      return { title: 'Admins only', detail: 'Your account can’t add members.' }
    default:
      return { title: 'Couldn’t add member', detail: 'Try again.' }
  }
}

type Tone = 'ok' | 'off' | 'pending'

function isExpired(m: RosterMember): boolean {
  return m.expires_at !== null && Date.parse(m.expires_at) <= Date.now()
}

function statusOf(m: RosterMember): { label: string; tone: Tone } {
  if (m.status === 'invited') return { label: 'Invited', tone: 'pending' }
  if (m.status === 'inactive') return { label: 'Inactive', tone: 'off' }
  if (isExpired(m)) return { label: 'Expired', tone: 'off' }
  return { label: 'Active', tone: 'ok' }
}

function summarise(members: RosterMember[]) {
  const tones = members.map((m) => statusOf(m).tone)
  return {
    total: members.length,
    active: tones.filter((t) => t === 'ok').length,
    inactive: tones.filter((t) => t === 'off').length,
    invited: tones.filter((t) => t === 'pending').length,
  }
}

/* When they opted in to marketing email (the consent record), e.g. "12 Oct 2026". */
function formatConsent(iso: string): string {
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'America/Toronto' }).format(
    new Date(iso),
  )
}
