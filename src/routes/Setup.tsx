import { useEffect, useRef, useState, type FormEvent } from 'react'

import { noticeOf, useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideSetup } from '../auth/routing'
import { BrandMark } from '../components/BrandMark'
import { DetailsFields } from '../components/DetailsFields'
import { FieldNotice } from '../components/FieldNotice'
import { GoogleButton } from '../components/GoogleButton'
import { Alert } from '../components/Status'
import { completeSetup, connectGoogle, currentUser, hasGoogle, saveSetupDetails, type Member } from '../lib/api/auth'
import { detailsComplete, detailsProblems, type Details } from '../lib/institutions'
import { markWelcome } from '../lib/welcome'
import styles from './Setup.module.css'

/* `/setup` (design: SignupDetails). The invite link signs the person in and lands here.
 *
 *   1. confirm the name (email is fixed: it is how they were invited), add a preferred
 *      name, the details (prefilled from their request, if they asked to join) and the
 *      marketing choice (PRD M1)
 *   2. save them, then connect Google — a full-page redirect back here
 *   3. back here with Google linked: finish, and the guard moves them to the card
 *
 * Google is required to finish (product decision, gate 2), and complete_setup enforces it
 * in the database too. */
export default function Setup() {
  return (
    <Guard decide={decideSetup}>{(view) => (view === 'no-session' ? <ExpiredLink /> : <SetupForm />)}</Guard>
  )
}

type Phase = 'checking' | 'form' | 'connecting' | 'finishing'

function SetupForm() {
  const { state, refresh } = useAuth()
  const member = state.status === 'signed-in' ? (state.member as Member) : null
  const [name, setName] = useState(member?.full_name ?? '')
  const [preferredName, setPreferredName] = useState(member?.preferred_name ?? '')
  const [details, setDetails] = useState<Details>({
    level: member?.level ?? null,
    institution: member?.institution ?? null,
    institutionOther: member?.institution_other ?? '',
    major: member?.major ?? '',
  })
  // Off unless they opted in before (a saved setup they are coming back to).
  const [marketing, setMarketing] = useState(member?.marketing_consent_at != null)
  const ready = name.trim() !== '' && detailsComplete(details)
  // As on /join: the button stays enabled, and pressing it with gaps puts a notice under
  // each one (FieldNotice) and focuses the first. Kept up to date as they type after that.
  const [tries, setTries] = useState(0)
  const nameNotice = tries > 0 && name.trim() === '' ? 'Enter your full name.' : null
  const problems = tries > 0 ? detailsProblems(details) : {}
  const form = useRef<HTMLFormElement>(null)

  useEffect(() => {
    if (tries > 0) form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
  }, [tries])
  const [phase, setPhase] = useState<Phase>('checking')
  const [error, setError] = useState<string | null>(null)
  const notice = noticeOf(state)
  const started = useRef(false)

  const [google, setGoogle] = useState(false)

  async function finish() {
    setPhase('finishing')
    try {
      await completeSetup()
      // Their first sight of the card is a welcome (Card: bursts, then the turn).
      markWelcome()
      refresh()
    } catch {
      setPhase('form')
      setError('Setup didn’t finish. Try connecting Google again.')
    }
  }

  // Returning from Google, or an account that already has Google (it signed in with it):
  // finish without asking again, once the details are saved. Without them (a member added
  // before they were asked) the form shows, and submitting it finishes.
  useEffect(() => {
    if (started.current) return
    started.current = true
    void (async () => {
      const linked = hasGoogle(await currentUser())
      setGoogle(linked)
      if (linked && member && member.level !== null && member.institution !== null && member.major !== null) {
        await finish()
      } else {
        setPhase('form')
      }
    })()
    // Once, on arrival.
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    if (!ready) {
      setTries((n) => n + 1)
      return
    }
    setPhase('connecting')
    try {
      // Saved before the redirect, so nothing typed is lost to the round trip.
      await saveSetupDetails({
        fullName: name,
        preferredName,
        level: details.level!,
        institution: details.institution!,
        institutionOther: details.institutionOther,
        major: details.major,
        marketingOptIn: marketing,
      })
    } catch {
      setPhase('form')
      setError('Your details weren’t saved. Check them and try again.')
      return
    }
    if (google) {
      await finish()
      return
    }
    try {
      await connectGoogle()
    } catch {
      setPhase('form')
      setError('Couldn’t reach Google. Try again.')
    }
  }

  return (
    <main className={styles.screen}>
      <div className={styles.top}>
        <BrandMark />
        <span className={styles.step}>Account setup</span>
      </div>

      <div className={styles.heading}>
        <h1 className={styles.title}>Welcome to UTTSA</h1>
        <p className={styles.lede}>Check your details. This is the name partners see when they scan your card.</p>
      </div>

      <form ref={form} id="setup" className={styles.form} onSubmit={submit} noValidate>
        <div className={styles.field}>
          <label htmlFor="setup-email" className={styles.label}>
            Email
          </label>
          <div className={styles.fixed}>
            <input id="setup-email" type="email" value={member?.email ?? ''} readOnly className={styles.fixedInput} />
            <span className={styles.verified}>Verified</span>
          </div>
        </div>
        <div className={styles.field}>
          <label htmlFor="setup-name" className={styles.label}>
            Full name
          </label>
          <input
            id="setup-name"
            type="text"
            autoComplete="name"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-invalid={nameNotice !== null}
            aria-describedby={nameNotice ? 'setup-name-notice' : undefined}
            className={styles.input}
          />
          {nameNotice && <FieldNotice id="setup-name-notice">{nameNotice}</FieldNotice>}
        </div>
        {/* Not designed: the preferred name, the details and the marketing opt-in. */}
        <div className={styles.field}>
          <label htmlFor="setup-preferred" className={styles.label}>
            Preferred name <span className={styles.optional}>(optional)</span>
          </label>
          <input
            id="setup-preferred"
            type="text"
            autoComplete="nickname"
            maxLength={200}
            value={preferredName}
            onChange={(e) => setPreferredName(e.target.value)}
            className={styles.input}
          />
        </div>
        <DetailsFields value={details} onChange={setDetails} problems={problems} />
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={marketing}
            onChange={(e) => setMarketing(e.target.checked)}
            className={styles.checkInput}
          />
          Email me UTTSA news and events. Unsubscribe anytime.
        </label>
        {/* Not designed: what partners see of all this (only the name, on the verdict). */}
        <p className={styles.hint}>
          Partners only see your full name, to check your card. Nothing else you give us is shared with them.
        </p>
      </form>

      <div className={styles.actions}>
        {notice === 'google-in-use' && !error && (
          <Alert title="That Google account is already in use">
            It’s connected to another member. Try a different Google account.
          </Alert>
        )}
        {notice === 'failed' && !error && <Alert title="Google wasn’t connected">Try again.</Alert>}
        {error && <Alert title={error} />}
        <p className={styles.footnote}>Connect Google to finish. You’ll use it to sign in.</p>
        <GoogleButton type="submit" form="setup" disabled={phase !== 'form'}>
          {phase === 'finishing' ? 'Finishing setup…' : 'Continue with Google'}
        </GoogleButton>
      </div>
    </main>
  )
}

/* Not designed: /setup without a session — the invite link was used already, or expired. */
function ExpiredLink() {
  return (
    <main className={styles.screen}>
      <div className={styles.top}>
        <BrandMark />
        <span className={styles.step}>Account setup</span>
      </div>
      <div className={styles.heading}>
        <h1 className={styles.title}>This setup link has expired</h1>
        <p className={styles.lede}>
          Setup links work once. If you already finished setup, sign in instead. Otherwise, ask a UTTSA organiser to
          send you a new link.
        </p>
      </div>
      <div className={styles.actions}>
        <a href="/login" className={styles.link}>
          Go to sign in
        </a>
      </div>
    </main>
  )
}
