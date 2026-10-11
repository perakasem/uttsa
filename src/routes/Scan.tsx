import QrScanner from 'qr-scanner'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'

import {
  captureToken,
  forgetToken,
  lookupMember,
  scannerPartner,
  verifyScan,
  type CheckOutcome,
  type Verdict,
} from '../lib/api/scanner'
import { parseCode } from '../lib/code'
import { normaliseMemberCode } from '../lib/memberCode'
import styles from './Scan.module.css'

/* `/scan` — the partner scanner (P1-P5; design: VerdictScanning, VerdictValid,
 * VerdictInvalid). Opening the link starts the camera; the only tap is the browser's
 * permission prompt (PRD "Friction budget"). The verdict fills the screen and returns to
 * the camera after a few seconds or a tap. The camera keeps running underneath, so going
 * back to scanning is instant. */

/* Long enough to read the name and the reward to apply at arm's length. */
const VERDICT_MS = 8000
/* After a verdict the same card is often still in front of the camera. Its code is ignored
 * for this long, so one card does not produce a second verdict as the first one closes. */
const SAME_CODE_MS = 10_000

type View =
  | { kind: 'scan' }
  | { kind: 'lookup' }
  | { kind: 'verdict'; verdict: Verdict; at: Date; memberCode: string | null; method: 'scan' | 'manual' }
  | { kind: 'problem'; title: string; body: string }

export default function Scan() {
  const [token] = useState(captureToken)
  const [partner, setPartner] = useState<{ kind: 'checking' } | { kind: 'ok'; name: string } | { kind: 'offline' }>({
    kind: 'checking',
  })
  const [revoked, setRevoked] = useState(false)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    void scannerPartner(token).then((check) => {
      if (cancelled) return
      if (check.kind === 'revoked') {
        forgetToken()
        setRevoked(true)
      } else {
        setPartner(check)
      }
    })
    return () => {
      cancelled = true
    }
  }, [token])

  if (!token || revoked) return <NoLink revoked={revoked} />
  return (
    <Scanner
      token={token}
      partnerName={partner.kind === 'ok' ? partner.name : null}
      onRevoked={() => {
        forgetToken()
        setRevoked(true)
      }}
    />
  )
}

function Scanner({ token, partnerName, onRevoked }: { token: string; partnerName: string | null; onRevoked: () => void }) {
  const [view, setView] = useState<View>({ kind: 'scan' })
  const [checking, setChecking] = useState(false)
  const online = useOnline()
  const viewRef = useRef(view)
  viewRef.current = view
  const busy = useRef(false)
  const lastCode = useRef<{ text: string; until: number } | null>(null)

  const show = useCallback(
    (outcome: CheckOutcome, memberCode: string | null, method: 'scan' | 'manual') => {
      switch (outcome.kind) {
        case 'verdict':
          setView({ kind: 'verdict', verdict: outcome.verdict, at: outcome.at, memberCode, method })
          return
        case 'revoked':
          onRevoked()
          return
        case 'rate-limited':
          setView({
            kind: 'problem',
            title: 'Too many lookups',
            body: 'Member ID lookups are limited to 10 a minute. Wait a minute, or scan the card.',
          })
          return
        case 'failed':
          setView({
            kind: 'problem',
            title: 'Couldn’t check',
            body: 'The scanner couldn’t reach UTTSA. Check the connection, then scan again.',
          })
          return
      }
    },
    [onRevoked],
  )

  const onCode = useCallback(
    async (text: string) => {
      if (busy.current || viewRef.current.kind !== 'scan') return
      if (lastCode.current && lastCode.current.text === text && Date.now() < lastCode.current.until) return
      busy.current = true
      setChecking(true)
      const outcome = await verifyScan(text, token)
      lastCode.current = { text, until: Date.now() + SAME_CODE_MS }
      busy.current = false
      setChecking(false)
      show(outcome, parseCode(text)?.memberCode ?? null, 'scan')
    },
    [token, show],
  )

  const lookup = useCallback(
    async (memberCode: string) => {
      show(await lookupMember(memberCode, token), memberCode, 'manual')
    },
    [token, show],
  )

  const backToScan = useCallback(() => {
    // Measured from the return to the camera, not from the scan: a verdict that stayed up
    // its full time must not let the same card straight back in.
    if (lastCode.current) lastCode.current.until = Date.now() + SAME_CODE_MS
    setView({ kind: 'scan' })
  }, [])

  return (
    <>
      <main className={`sans-titles ${styles.scanner}`} aria-hidden={view.kind !== 'scan'}>
        <header className={styles.header}>
          <div className={styles.who}>
            <span className={styles.partner}>{partnerName ?? ' '}</span>
            <span className={styles.muted}>UTTSA scanner</span>
          </div>
          <div className={styles.online}>
            <span className={online ? styles.dot : styles.ring} aria-hidden="true" />
            <span>{online ? 'Online' : 'Offline'}</span>
          </div>
        </header>

        <Camera onCode={onCode} checking={checking} />

        <button type="button" className={styles.outline} onClick={() => setView({ kind: 'lookup' })}>
          Enter member ID instead
        </button>
      </main>

      {view.kind === 'lookup' && <Lookup onLookup={lookup} onCancel={backToScan} />}
      {view.kind === 'verdict' && <VerdictScreen view={view} onDone={backToScan} onLookup={() => setView({ kind: 'lookup' })} />}
      {view.kind === 'problem' && <Problem title={view.title} body={view.body} onDone={backToScan} />}
    </>
  )
}

function Camera({ onCode, checking }: { onCode: (text: string) => void; checking: boolean }) {
  const video = useRef<HTMLVideoElement>(null)
  const onCodeRef = useRef(onCode)
  onCodeRef.current = onCode
  const [failure, setFailure] = useState<'blocked' | 'none' | null>(null)

  useEffect(() => {
    if (!video.current) return
    const scanner = new QrScanner(video.current, (result) => onCodeRef.current(result.data), {
      returnDetailedScanResult: true,
      preferredCamera: 'environment',
      maxScansPerSecond: 10,
    })
    scanner.start().catch(async () => {
      setFailure((await QrScanner.hasCamera()) ? 'blocked' : 'none')
    })
    return () => scanner.destroy()
  }, [])

  return (
    <div className={styles.stage}>
      <div className={styles.viewfinder} aria-label="Camera viewfinder">
        <video ref={video} className={styles.video} muted playsInline />
        <span className={`${styles.corner} ${styles.tl}`} />
        <span className={`${styles.corner} ${styles.tr}`} />
        <span className={`${styles.corner} ${styles.bl}`} />
        <span className={`${styles.corner} ${styles.br}`} />
        {!failure && <span className={styles.sweep} />}
      </div>
      <div className={styles.prompt} role="status">
        {/* Not designed: camera failures and the in-flight check. Same two lines. */}
        {failure === 'blocked' ? (
          <>
            <span className={styles.promptTitle}>Camera blocked</span>
            <span className={styles.muted}>Allow camera access for this site in the browser settings, then reload.</span>
          </>
        ) : failure === 'none' ? (
          <>
            <span className={styles.promptTitle}>No camera found</span>
            <span className={styles.muted}>Use the member ID instead.</span>
          </>
        ) : (
          <>
            <span className={styles.promptTitle}>{checking ? 'Checking…' : 'Scan member card'}</span>
            <span className={styles.muted}>Hold the phone about a hand’s width away.</span>
          </>
        )}
      </div>
    </div>
  )
}

const INVALID_COPY = {
  expired_code: { reason: 'Code expired', advice: 'Ask the member to reopen their card and scan the live code.' },
  inactive_member: { reason: 'Membership inactive', advice: 'This member isn’t current. The discount doesn’t apply.' },
  unrecognised: { reason: 'Not a UTTSA code', advice: 'This code isn’t from a UTTSA card. Try the member ID instead.' },
} as const

/* Not designed: a member ID that matches nobody. */
const UNKNOWN_ID = { reason: 'ID not found', advice: 'No member has that ID. Check it against their card and try again.' }

function VerdictScreen({
  view,
  onDone,
  onLookup,
}: {
  view: Extract<View, { kind: 'verdict' }>
  onDone: () => void
  onLookup: () => void
}) {
  useEffect(() => {
    const timer = setTimeout(onDone, VERDICT_MS)
    return () => clearTimeout(timer)
  }, [onDone])

  const { verdict, at, memberCode, method } = view
  const time = formatTime(at)

  if (verdict.result === 'valid') {
    return (
      // The whole screen is the "Scan next" target: a tap anywhere returns to the camera.
      <div role="status" className={`sans-titles ${styles.verdict} ${styles.valid}`} onClick={onDone}>
        <div className={styles.verdictHead}>
          <svg className={styles.icon} viewBox="0 0 72 72" aria-hidden="true">
            <circle cx="36" cy="36" r="34" />
            <path d="M21 37l10 10 20-22" />
          </svg>
          <h1 className={styles.word}>Valid</h1>
          <p className={styles.subject}>{verdict.member_name}</p>
        </div>

        <div className={styles.apply}>
          <span className={styles.applyLabel}>Apply</span>
          {/* No title means the partner has no current reward (Reward type: None), so there
           * is nothing for the till to apply. */}
          <span className={styles.applyValue}>{verdict.reward_title ?? 'No current reward'}</span>
        </div>

        <div className={styles.verdictFoot}>
          <div className={styles.footnote}>
            {/* Not designed: a repeat within a minute is flagged, not logged twice. */}
            <span>{verdict.repeat ? `Already logged · scanned in the last minute` : `Logged · ${time}`}</span>
            {memberCode && <span>ID {memberCode}</span>}
          </div>
          <button type="button" className={styles.primaryValid} onClick={onDone}>
            Scan next
          </button>
        </div>
      </div>
    )
  }

  const copy = method === 'manual' && verdict.result === 'unrecognised' ? UNKNOWN_ID : INVALID_COPY[verdict.result ?? 'unrecognised']
  return (
    <div role="alert" className={`sans-titles ${styles.verdict} ${styles.invalid}`}>
      <div className={styles.verdictHead}>
        <svg className={styles.icon} viewBox="0 0 72 72" aria-hidden="true">
          <circle cx="36" cy="36" r="34" />
          <path d="M25 25l22 22M47 25L25 47" />
        </svg>
        <h1 className={styles.word}>Invalid</h1>
        <p className={styles.subject}>{copy.reason}</p>
      </div>

      <div className={`${styles.apply} ${styles.adviceBlock}`}>
        <p className={styles.advice}>{copy.advice}</p>
      </div>

      <div className={styles.verdictFoot}>
        <div className={styles.footnoteInvalid}>No discount · Logged {time}</div>
        <button type="button" className={styles.primaryInvalid} onClick={onDone}>
          Scan again
        </button>
        <button type="button" className={styles.outline} onClick={onLookup}>
          Look up by member ID
        </button>
      </div>
    </div>
  )
}

/* Not designed: manual lookup (P5). The scanner's own layout and button styles. */
function Lookup({ onLookup, onCancel }: { onLookup: (memberCode: string) => Promise<void>; onCancel: () => void }) {
  const [typed, setTyped] = useState('')
  const [invalid, setInvalid] = useState(false)
  const [sending, setSending] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const code = normaliseMemberCode(typed)
    if (!code) {
      setInvalid(true)
      return
    }
    setSending(true)
    await onLookup(code)
  }

  return (
    <main className={`sans-titles ${styles.scanner} ${styles.overlay}`}>
      <form className={styles.lookup} onSubmit={submit}>
        <div className={styles.lookupHead}>
          <h1 className={styles.lookupTitle}>Enter member ID</h1>
          <p className={styles.muted}>It’s on their card, under Member ID.</p>
        </div>
        <label className={styles.lookupField}>
          <span className={styles.lookupLabel}>Member ID</span>
          <input
            className={styles.lookupInput}
            value={typed}
            onChange={(e) => {
              setTyped(e.target.value)
              setInvalid(false)
            }}
            placeholder="M-4F7K2"
            autoFocus
            autoCapitalize="characters"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            aria-invalid={invalid}
            aria-describedby={invalid ? 'lookup-error' : undefined}
          />
          {invalid && (
            <span id="lookup-error" className={styles.lookupError}>
              A member ID is M- and five letters or numbers.
            </span>
          )}
        </label>
        <div className={styles.lookupActions}>
          <button type="submit" className={styles.primaryLight} disabled={sending}>
            {sending ? 'Checking…' : 'Check'}
          </button>
          <button type="button" className={styles.outline} onClick={onCancel}>
            Back to scanner
          </button>
        </div>
      </form>
    </main>
  )
}

/* Not designed: the check could not run (offline, rate limit). Nothing was decided about
 * the member, so it is neither the blue nor the red verdict. */
function Problem({ title, body, onDone }: { title: string; body: string; onDone: () => void }) {
  return (
    <main role="alert" className={`sans-titles ${styles.scanner} ${styles.overlay}`}>
      <div className={styles.problem}>
        <h1 className={styles.lookupTitle}>{title}</h1>
        <p className={styles.muted}>{body}</p>
      </div>
      <button type="button" className={styles.primaryLight} onClick={onDone}>
        Back to scanner
      </button>
    </main>
  )
}

/* No token stored, or the stored one was revoked: ARCHITECTURE "ask for a new link". Not
 * designed. */
function NoLink({ revoked }: { revoked: boolean }) {
  return (
    <main className={`sans-titles ${styles.scanner}`}>
      <div className={styles.problem}>
        <h1 className={styles.lookupTitle}>{revoked ? 'This scanner link no longer works' : 'No scanner link'}</h1>
        <p className={styles.muted}>Ask a UTTSA organiser for a new link, then open it on this device.</p>
      </div>
    </main>
  )
}

function useOnline(): boolean {
  const [online, setOnline] = useState(() => navigator.onLine)
  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    window.addEventListener('online', update)
    window.addEventListener('offline', update)
    return () => {
      window.removeEventListener('online', update)
      window.removeEventListener('offline', update)
    }
  }, [])
  return online
}

/* "7:42:08 pm", as on the verdict screens. */
function formatTime(at: Date): string {
  return new Intl.DateTimeFormat('en-GB', { hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true }).format(at)
}
