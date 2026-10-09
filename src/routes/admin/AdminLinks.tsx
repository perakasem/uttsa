import { useCallback, useEffect, useState, type FormEvent } from 'react'

import { Alert } from '../../components/Status'
import { createPartnerLink, listPartners, revokePartnerLink, scannerUrl, type AdminPartner } from '../../lib/api/partners'
import admin from './AdminMembers.module.css'
import styles from './AdminLinks.module.css'
import { linkStatus } from './linkStatus'

/* AdminStaff.dc.html (A3, P1): one private scanner link per partner.
 *
 * Only the hash of a link is stored, so a link can be copied only in the session that
 * generated it; after that the table shows its fingerprint. The design's "Devices" column
 * is left out: nothing records which devices hold a link. */
export default function AdminLinks() {
  const [partners, setPartners] = useState<AdminPartner[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  // Raw links generated in this session, by partner. Gone on reload, by design.
  const [fresh, setFresh] = useState<Record<string, string>>({})
  const [confirming, setConfirming] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)

  const load = useCallback(() => {
    listPartners()
      .then((rows) => {
        setPartners(rows)
        setLoadError(false)
      })
      .catch(() => setLoadError(true))
  }, [])

  useEffect(load, [load])

  // Revoke asks twice: the first press arms it for a few seconds.
  useEffect(() => {
    if (!confirming) return
    const timer = setTimeout(() => setConfirming(null), 4000)
    return () => clearTimeout(timer)
  }, [confirming])

  async function revoke(partnerId: string) {
    if (confirming !== partnerId) {
      setConfirming(partnerId)
      return
    }
    setConfirming(null)
    setFailure(null)
    try {
      await revokePartnerLink(partnerId)
      setFresh(({ [partnerId]: _, ...rest }) => rest)
      load()
    } catch {
      setFailure('Couldn’t revoke the link. Try again.')
    }
  }

  return (
    <>
      <header className={admin.header}>
        <div className={admin.titleBlock}>
          <h1 className={admin.title}>Scanner links</h1>
          <span className={admin.summary}>One private link per partner. No accounts, no passwords.</span>
        </div>
      </header>

      <div className={admin.body}>
        <section aria-label="Links" className={admin.roster}>
          {loadError && <Alert title="Couldn’t load partners">Reload the page to try again.</Alert>}
          {failure && <Alert title={failure} />}
          <div className={admin.tableScroll}>
            <table className={`${admin.table} ${styles.table}`}>
              <thead>
                <tr>
                  <th scope="col">Partner</th>
                  <th scope="col">Link</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last scan</th>
                  <th scope="col">
                    <span className={styles.visuallyHidden}>Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {partners?.map((p) => {
                  const status = linkStatus(p)
                  return (
                    <tr key={p.id}>
                      <th scope="row" className={styles.partner}>
                        {p.name}
                      </th>
                      <td className={admin.small}>{p.linkFingerprint ? `…/scan#••••${p.linkFingerprint.slice(-4)}` : '—'}</td>
                      <td className={`${admin.status} ${admin[status.tone]}`}>{status.label}</td>
                      <td className={admin.small}>{p.lastScanAt ? formatWhen(p.lastScanAt) : '—'}</td>
                      <td className={styles.actionsCell}>
                        <div className={styles.actions}>
                          {fresh[p.id] && <CopyButton text={scannerUrl(fresh[p.id]!)} />}
                          {p.linkFingerprint && (
                            <button type="button" className={styles.revoke} onClick={() => void revoke(p.id)}>
                              {confirming === p.id ? 'Confirm revoke' : 'Revoke'}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>

        <Generate
          partners={partners ?? []}
          onGenerated={(partnerId, token) => {
            setFresh((f) => ({ ...f, [partnerId]: token }))
            load()
          }}
        />
      </div>
    </>
  )
}

function Generate({
  partners,
  onGenerated,
}: {
  partners: AdminPartner[]
  onGenerated: (partnerId: string, token: string) => void
}) {
  const [partnerId, setPartnerId] = useState('')
  const [generating, setGenerating] = useState(false)
  const [made, setMade] = useState<{ name: string; url: string } | null>(null)
  const [error, setError] = useState(false)
  const selected = partnerId || partners[0]?.id || ''

  async function submit(event: FormEvent) {
    event.preventDefault()
    const partner = partners.find((p) => p.id === selected)
    if (!partner) return
    setGenerating(true)
    setError(false)
    setMade(null)
    try {
      const token = await createPartnerLink(partner.id)
      setMade({ name: partner.name, url: scannerUrl(token) })
      onGenerated(partner.id, token)
    } catch {
      setError(true)
    } finally {
      setGenerating(false)
    }
  }

  return (
    <aside aria-label="Generate link" className={admin.add}>
      <div className={admin.addHeading}>
        <h2 className={admin.addTitle}>Generate a link</h2>
        <p className={admin.addLede}>Opening it on the till device starts the scanner. Camera permission is the only step.</p>
      </div>
      <form className={admin.addForm} onSubmit={submit}>
        <div className={admin.field}>
          <label htmlFor="gl-partner">Partner</label>
          <select id="gl-partner" className={styles.select} value={selected} onChange={(e) => setPartnerId(e.target.value)}>
            {partners.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <span className={admin.hint}>A partner that already has a link gets a new one, and the old one stops working.</span>
        </div>
        <button type="submit" className={admin.submit} disabled={generating || !selected}>
          {generating ? 'Generating…' : 'Generate link'}
        </button>
      </form>

      {/* Not designed: the new link itself. Shown once, because only its hash is kept. */}
      {made && (
        <div role="status" className={styles.made}>
          <span className={styles.madeTitle}>New link for {made.name}</span>
          <code className={styles.url}>{made.url}</code>
          <CopyButton text={made.url} wide />
          <span className={admin.hint}>Copy it now. It can’t be shown again after you leave this page.</span>
        </div>
      )}
      {error && <Alert title="Couldn’t generate a link">Try again.</Alert>}

      <p className={styles.footnote}>
        Anyone holding a link can scan for that partner. Revoke it if a till device is lost or staff change.
      </p>
    </aside>
  )
}

function CopyButton({ text, wide = false }: { text: string; wide?: boolean }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className={`${styles.copy} ${wide ? styles.copyWide : ''}`}
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => {
          setCopied(true)
          setTimeout(() => setCopied(false), 2000)
        })
      }}
    >
      {copied ? 'Copied' : 'Copy link'}
    </button>
  )
}

/* "Today, 19:42" or "4 Oct, 16:12", as in the design. */
function formatWhen(iso: string): string {
  const at = new Date(iso)
  const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' }).format(at)
  if (at.toDateString() === new Date().toDateString()) return `Today, ${time}`
  return `${new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(at)}, ${time}`
}
