import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent } from 'react'

import { Alert } from '../../components/Status'
import { deleteMember, inviteMember, listMembers, updateMember, type RosterMember } from '../../lib/api/members'
import { institutionLabel, levelLabel } from '../../lib/institutions'
import { matchesMember } from '../../lib/search'
import { expiresAtFromValidTo, formatValidTo, validToFromExpiresAt } from '../../lib/validTo'
import styles from './AdminMembers.module.css'
import { MemberImport } from './MemberImport'

/* AdminMembers.dc.html: the roster, "Add member" and "Import CSV" (A1). Not designed: each
 * row opens a details panel (MemberPanel) in place of the design's per-row Deactivate /
 * Reactivate (A4): what they gave on joining, rename and valid to (Renew for an expired
 * member), the status action, and Delete, built plain. Not yet built: search and status
 * filters, Resend link, and the redemptions column. */
export default function AdminMembers() {
  const [members, setMembers] = useState<RosterMember[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const fileField = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState<{ name: string; text: string } | null>(null)
  // The member whose details panel is open; one at a time.
  const [openId, setOpenId] = useState<string | null>(null)
  // Not designed: search. Filters the loaded roster as you type (matchesMember).
  const [query, setQuery] = useState('')
  const shown = members?.filter((m) => matchesMember(m, query))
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
          {members && members.length > 0 && (
            <input
              type="search"
              className={styles.search}
              placeholder="Search name, email, ID, institution or major"
              aria-label="Search members"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              autoComplete="off"
            />
          )}
          <div className={styles.tableScroll}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Member</th>
                  <th scope="col">ID</th>
                  <th scope="col">Status</th>
                  <th scope="col">Valid to</th>
                  <th scope="col">Setup</th>
                  <th scope="col" aria-label="Details" />
                </tr>
              </thead>
              <tbody>
                {shown?.length === 0 && query.trim() !== '' && (
                  <tr>
                    <td colSpan={6} className={styles.noMatch}>
                      No members match “{query.trim()}”.
                    </td>
                  </tr>
                )}
                {shown?.map((m) => {
                  const status = statusOf(m)
                  const isOpen = openId === m.id
                  const panelId = `member-panel-${m.id}`
                  return (
                    <Fragment key={m.id}>
                      {/* The whole row opens its details. The chevron is the keyboard and
                       * screen-reader control; its click bubbles here rather than toggling
                       * twice. */}
                      <tr
                        className={`${styles.memberRow} ${isOpen ? styles.memberRowOpen : ''}`}
                        onClick={() => {
                          setNotice(null)
                          setOpenId(isOpen ? null : m.id)
                        }}
                      >
                        <th scope="row">
                          <span className={styles.who}>
                            <span className={styles.memberName}>{m.full_name}</span>
                            <span className={styles.memberEmail}>{m.email}</span>
                          </span>
                        </th>
                        <td className={styles.small}>{m.member_code}</td>
                        <td className={`${styles.status} ${styles[status.tone]}`}>{status.label}</td>
                        <td className={styles.small}>{formatValidTo(m.expires_at)}</td>
                        <td>{m.status === 'invited' ? 'Link sent' : 'Done'}</td>
                        <td>
                          <button
                            type="button"
                            className={styles.detailsToggle}
                            aria-expanded={isOpen}
                            aria-controls={panelId}
                            aria-label={`Details for ${m.full_name}`}
                          >
                            <svg
                              className={`${styles.chevron} ${isOpen ? styles.chevronOpen : ''}`}
                              viewBox="0 0 12 12"
                              aria-hidden="true"
                            >
                              <path d="M2.5 4.5L6 8l3.5-3.5" />
                            </svg>
                          </button>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr id={panelId} className={styles.editRow}>
                          <td colSpan={6}>
                            <MemberPanel
                              member={m}
                              onClose={() => setOpenId(null)}
                              onChanged={(member, text) => {
                                replace(member)
                                setNotice(text ? { ok: true, text } : null)
                              }}
                              onDeleted={(outcome) => {
                                setOpenId(null)
                                setNotice({
                                  ok: true,
                                  text:
                                    outcome === 'deleted'
                                      ? `Deleted ${m.full_name}.`
                                      : `${m.full_name} has redemptions, so they were kept for the log and their membership ended today. A later valid-to date brings them back.`,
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
          {members && shown && (
            <span className={styles.summary}>
              {shown.length === members.length ? `${members.length} members` : `${shown.length} of ${members.length} members`}
            </span>
          )}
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

/* Not designed: a member's details panel, opened from their row in place of the design's
 * per-row actions. What they gave when they asked to join or set up (none for members from
 * before those questions), then the editor: name and valid to, Save; the status action
 * (Deactivate, or Reactivate; none for an invited member, whose setup decides it); and
 * Delete, apart, with a confirm step that says what will happen. An expired member is
 * renewed by giving a later valid-to date, which the panel offers first. */
function MemberPanel({
  member,
  onClose,
  onChanged,
  onDeleted,
}: {
  member: RosterMember
  onClose: () => void
  onChanged: (member: RosterMember, notice: string | null) => void
  onDeleted: (outcome: 'deleted' | 'expired') => void
}) {
  const expired = member.status === 'active' && isExpired(member)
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
      onClose()
      return
    }
    setBusy(true)
    try {
      const saved = await updateMember(member.id, changes)
      onChanged(saved, `Saved ${saved.full_name}.`)
      onClose()
    } catch {
      setBusy(false)
      setError('Couldn’t save. Try again.')
    }
  }

  async function setStatus(status: 'active' | 'inactive') {
    setError(null)
    setBusy(true)
    try {
      const saved = await updateMember(member.id, { status })
      onChanged(saved, status === 'inactive' ? `Deactivated ${saved.full_name}.` : `Reactivated ${saved.full_name}.`)
    } catch {
      setError(status === 'inactive' ? 'Couldn’t deactivate. Try again.' : 'Couldn’t reactivate. Try again.')
    } finally {
      setBusy(false)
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

  const details: [string, string][] = [
    ['Preferred name', member.preferred_name ?? '—'],
    ['Status', member.level ? levelLabel(member.level) : '—'],
    ['Institution', member.institution ? institutionLabel(member.institution, member.institution_other) : '—'],
    ['Major or program', member.major ?? '—'],
    [
      'Marketing email',
      member.marketing_consent_at ? `Opted in ${formatConsent(member.marketing_consent_at)}` : 'Not opted in',
    ],
  ]

  return (
    <div className={styles.panel}>
      <dl className={styles.details}>
        {details.map(([label, value]) => (
          <div key={label} className={styles.detail}>
            <dt className={styles.detailLabel}>{label}</dt>
            <dd className={styles.detailValue}>{value}</dd>
          </div>
        ))}
      </dl>

      {confirming ? (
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
      ) : (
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
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <div className={styles.field}>
              <label htmlFor={`${id}-valid`}>Valid to</label>
              <input
                id={`${id}-valid`}
                type="date"
                value={validTo}
                autoFocus={expired}
                onChange={(e) => setValidTo(e.target.value)}
              />
              <span className={styles.hint}>
                {expired
                  ? 'Their membership has ended. A later date renews it; empty for no end date.'
                  : 'Empty for no end date.'}
              </span>
            </div>
          </div>
          {error && <Alert title={error} />}
          <div className={styles.editorActions}>
            <button type="submit" className={styles.submit} disabled={busy || !name.trim()}>
              {expired ? 'Renew' : 'Save'}
            </button>
            {member.status === 'active' && (
              <button type="button" className={styles.rowButton} disabled={busy} onClick={() => setStatus('inactive')}>
                Deactivate
              </button>
            )}
            {member.status === 'inactive' && (
              <button type="button" className={styles.rowButton} disabled={busy} onClick={() => setStatus('active')}>
                Reactivate
              </button>
            )}
            <button
              type="button"
              className={`${styles.deleteButton} ${styles.editorDelete}`}
              disabled={busy}
              onClick={() => setConfirming(true)}
            >
              Delete member
            </button>
          </div>
        </form>
      )}
    </div>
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
