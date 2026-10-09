import { useCallback, useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'

import { Alert } from '../../components/Status'
import { inviteMember, listMembers, type RosterMember } from '../../lib/api/members'
import { expiresAtFromValidTo, formatValidTo } from '../../lib/validTo'
import styles from './AdminMembers.module.css'
import { MemberImport } from './MemberImport'

/* AdminMembers.dc.html: the roster, "Add member" and "Import CSV" (A1). Not yet built:
 * search and status filters, per-row actions (deactivate, resend), and the redemptions
 * column. */
export default function AdminMembers() {
  const [members, setMembers] = useState<RosterMember[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const nameField = useRef<HTMLInputElement>(null)
  const fileField = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState<{ name: string; text: string } | null>(null)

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

  return (
    <>
      <header className={styles.header}>
        <div className={styles.titleBlock}>
          <h1 className={styles.title}>Members</h1>
          {members && (
            <span className={styles.summary}>
              {counts.total} on the roster · {counts.active} active · {counts.inactive} inactive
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
          <button type="button" className={styles.primary} onClick={() => nameField.current?.focus()}>
            Add member
          </button>
        </div>
      </header>

      <div className={styles.body}>
        <section className={styles.roster} aria-label="Roster">
          {loadError && <Alert title="Couldn’t load the roster">Reload the page to try again.</Alert>}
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
                  <th scope="col">ID</th>
                  <th scope="col">Status</th>
                  <th scope="col">Valid to</th>
                  <th scope="col">Setup</th>
                </tr>
              </thead>
              <tbody>
                {members?.map((m) => {
                  const status = statusOf(m)
                  return (
                    <tr key={m.id}>
                      <th scope="row">
                        <span className={styles.memberName}>{m.full_name}</span>
                        <span className={styles.memberEmail}>{m.email}</span>
                      </th>
                      <td className={styles.small}>{m.member_code}</td>
                      <td className={`${styles.status} ${styles[status.tone]}`}>{status.label}</td>
                      <td className={styles.small}>{formatValidTo(m.expires_at)}</td>
                      <td>{m.status === 'invited' ? 'Link sent' : 'Done'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {members && <span className={styles.summary}>{members.length} members</span>}
        </section>

        <AddMember nameField={nameField} onAdded={load} />
      </div>
    </>
  )
}

function AddMember({ nameField, onAdded }: { nameField: RefObject<HTMLInputElement | null>; onAdded: () => void }) {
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
            ref={nameField}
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

function statusOf(m: RosterMember): { label: string; tone: Tone } {
  if (m.status === 'invited') return { label: 'Invited', tone: 'pending' }
  if (m.status === 'inactive') return { label: 'Inactive', tone: 'off' }
  if (m.expires_at && Date.parse(m.expires_at) <= Date.now()) return { label: 'Expired', tone: 'off' }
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
