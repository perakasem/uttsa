import { useEffect, useRef, useState, type FormEvent } from 'react'

import { noticeOf, useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideSetup } from '../auth/routing'
import { BrandMark } from '../components/BrandMark'
import { GoogleButton } from '../components/GoogleButton'
import { Alert } from '../components/Status'
import { completeSetup, connectGoogle, currentUser, hasGoogle, saveSetupDetails, type Member } from '../lib/api/auth'
import styles from './Setup.module.css'

/* `/setup` (design: SignupDetails). The invite link signs the person in and lands here.
 *
 *   1. confirm the name (email is fixed: it is how they were invited)
 *   2. save it, then connect Google — a full-page redirect back here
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
  const [phase, setPhase] = useState<Phase>('checking')
  const [error, setError] = useState<string | null>(null)
  const notice = noticeOf(state)
  const started = useRef(false)

  // Returning from Google, or an account that already has Google (it signed in with it):
  // finish without asking again.
  useEffect(() => {
    if (started.current) return
    started.current = true
    void (async () => {
      if (!hasGoogle(await currentUser())) {
        setPhase('form')
        return
      }
      setPhase('finishing')
      try {
        await completeSetup()
        refresh()
      } catch {
        setPhase('form')
        setError('Setup didn’t finish. Try connecting Google again.')
      }
    })()
  }, [refresh])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setPhase('connecting')
    try {
      // Saved before the redirect, so nothing typed is lost to the round trip.
      await saveSetupDetails(name)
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

      <form id="setup" className={styles.form} onSubmit={submit}>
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
            className={styles.input}
          />
        </div>
      </form>

      <div className={styles.actions}>
        {notice === 'google-in-use' && !error && (
          <Alert title="That Google account is already in use">
            It’s connected to another member. Try a different Google account.
          </Alert>
        )}
        {notice === 'failed' && !error && <Alert title="Google wasn’t connected">Try again.</Alert>}
        {error && <Alert title={error} />}
        <p className={styles.footnote}>Connect Google to finish. You’ll use it to sign in on a new device.</p>
        <GoogleButton type="submit" form="setup" disabled={phase !== 'form' || !name.trim()}>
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
