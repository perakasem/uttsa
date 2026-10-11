import { useEffect, useState } from 'react'

import { Alert } from '../../components/Status'
import { createPartnerLink, revokePartnerLink, scannerUrl, type AdminPartner } from '../../lib/api/partners'
import admin from './AdminMembers.module.css'
import { linkStatus } from './linkStatus'
import styles from './PartnerLink.module.css'

/* One partner's scanner link (A3, P1), inside its panel on Partners and rewards. From
 * AdminStaff.dc.html: status, generate, copy, revoke.
 *
 * Only the hash of a link is stored, so a link can be copied only on the page that
 * generated it (`token`); after that it shows by its fingerprint. Generating again
 * replaces the link: the old one stops working at once. */
export function PartnerLink({
  partner,
  token,
  onGenerated,
  onRevoked,
}: {
  partner: AdminPartner
  token: string | null
  onGenerated: (token: string) => void
  onRevoked: () => void
}) {
  const [busy, setBusy] = useState<'generating' | 'revoking' | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const status = linkStatus(partner)
  const hasLink = partner.linkFingerprint !== null

  // Revoke asks twice: the first press arms it for a few seconds.
  useEffect(() => {
    if (!confirming) return
    const timer = setTimeout(() => setConfirming(false), 4000)
    return () => clearTimeout(timer)
  }, [confirming])

  async function generate() {
    setBusy('generating')
    setError(null)
    try {
      onGenerated(await createPartnerLink(partner.id))
    } catch {
      setError('Couldn’t generate a link. Try again.')
    } finally {
      setBusy(null)
    }
  }

  async function revoke() {
    if (!confirming) {
      setConfirming(true)
      return
    }
    setConfirming(false)
    setBusy('revoking')
    setError(null)
    try {
      await revokePartnerLink(partner.id)
      onRevoked()
    } catch {
      setError('Couldn’t revoke the link. Try again.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className={styles.column}>
      <h3 className={styles.title}>Scanner link</h3>
      <p className={admin.hint}>Opening it on the till device starts the scanner. Camera permission is the only step.</p>

      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt>Status</dt>
          <dd className={`${styles.status} ${styles[status.tone]}`}>{status.label}</dd>
        </div>
        <div className={styles.fact}>
          <dt>Link</dt>
          <dd>{hasLink ? `…/scan#••••${partner.linkFingerprint!.slice(-4)}` : '—'}</dd>
        </div>
        <div className={styles.fact}>
          <dt>Last scan</dt>
          <dd>{partner.lastScanAt ? formatWhen(partner.lastScanAt) : '—'}</dd>
        </div>
      </dl>

      {/* Not designed: the new link itself. Shown once, because only its hash is kept. */}
      {token && hasLink && (
        <div role="status" className={styles.made}>
          <span className={styles.madeTitle}>New link</span>
          <span className={styles.url}>{scannerUrl(token)}</span>
          <CopyButton text={scannerUrl(token)} />
          <span className={admin.hint}>Copy it now. It can’t be shown again after you leave this page.</span>
        </div>
      )}

      <div className={styles.actions}>
        <button type="button" className={styles.generate} onClick={() => void generate()} disabled={busy !== null}>
          {busy === 'generating' ? 'Generating…' : hasLink ? 'Generate new link' : 'Generate link'}
        </button>
        {hasLink && (
          <button type="button" className={styles.revoke} onClick={() => void revoke()} disabled={busy !== null}>
            {busy === 'revoking' ? 'Revoking…' : confirming ? 'Confirm revoke' : 'Revoke'}
          </button>
        )}
      </div>
      {hasLink && <span className={admin.hint}>A new link replaces this one, and the old one stops working.</span>}

      {error && <Alert title={error} />}

      <p className={styles.footnote}>
        Anyone holding a link can scan for this partner. Revoke it if a till device is lost or staff change.
      </p>
    </div>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className={styles.copy}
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

/* "Today, 19:42" or "4 Oct, 16:12", as in AdminStaff.dc.html. */
function formatWhen(iso: string): string {
  const at = new Date(iso)
  const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' }).format(at)
  if (at.toDateString() === new Date().toDateString()) return `Today, ${time}`
  return `${new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(at)}, ${time}`
}
