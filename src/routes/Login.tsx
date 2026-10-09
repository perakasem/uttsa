import { useState, type FormEvent } from 'react'

import { noticeOf, useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideLogin } from '../auth/routing'
import { Wordmark } from '../components/BrandMark'
import { GoogleButton } from '../components/GoogleButton'
import { Alert } from '../components/Status'
import { sendSignInLink, signInWithGoogle } from '../lib/api/auth'
import styles from './Login.module.css'

/* `/login` (design: SignIn). Google, plus the emailed-link fallback (ARCHITECTURE "Auth"),
 * which the design does not show: built plain, listed under Needs design. */
export default function Login() {
  return (
    <Guard decide={decideLogin}>{(view) => (view === 'not-a-member' ? <NotAMember /> : <SignIn />)}</Guard>
  )
}

function SignIn() {
  const { state } = useAuth()
  const [busy, setBusy] = useState(false)
  const failed = noticeOf(state) === 'failed' || noticeOf(state) === 'link-expired'

  async function google() {
    setBusy(true)
    try {
      await signInWithGoogle('/')
    } catch {
      setBusy(false)
    }
  }

  return (
    <main className={styles.screen}>
      <Wordmark />
      <div className={styles.heading}>
        <h1>Sign in</h1>
        <p className={styles.lede}>to open your member card.</p>
      </div>
      <div className={styles.actions}>
        {failed && (
          <Alert title={noticeOf(state) === 'link-expired' ? 'That link has expired' : 'Sign-in didn’t finish'}>
            Try again below.
          </Alert>
        )}
        <GoogleButton onClick={google} disabled={busy} />
        <EmailFallback />
        <p className={styles.footnote}>Not on the roster yet? Ask a UTTSA organiser to add you.</p>
      </div>
    </main>
  )
}

function EmailFallback() {
  const [open, setOpen] = useState(false)
  const [email, setEmail] = useState('')
  const [result, setResult] = useState<'idle' | 'sending' | 'sent' | 'rate-limited'>('idle')

  async function submit(event: FormEvent) {
    event.preventDefault()
    setResult('sending')
    setResult(await sendSignInLink(email))
  }

  if (!open) {
    return (
      <button type="button" className={styles.textButton} onClick={() => setOpen(true)}>
        Email me a sign-in link instead
      </button>
    )
  }
  if (result === 'sent') {
    // Same words whether or not the address is on the roster: this form must not tell a
    // stranger who the members are.
    return (
      <p role="status" className={styles.sent}>
        If {email} is on the roster, a sign-in link is on its way.
      </p>
    )
  }
  return (
    <form className={styles.emailForm} onSubmit={submit}>
      <label htmlFor="login-email" className={styles.label}>
        Email
      </label>
      <input
        id="login-email"
        type="email"
        autoComplete="email"
        required
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        className={styles.input}
      />
      {result === 'rate-limited' && <Alert title="Too many links requested">Wait a minute, then try again.</Alert>}
      <button type="submit" className={styles.secondary} disabled={result === 'sending'}>
        Send sign-in link
      </button>
    </form>
  )
}

function NotAMember() {
  const { state, signOut, clearNotice } = useAuth()

  async function another() {
    if (state.status === 'signed-in') await signOut()
    clearNotice()
  }

  return (
    <main className={styles.screen}>
      <Wordmark />
      <div className={styles.heading}>
        <h1>Not a member yet</h1>
        <p className={styles.lede}>That Google account isn’t on the UTTSA roster. Ask a UTTSA organiser to add you.</p>
      </div>
      <div className={styles.actions}>
        <button type="button" className={styles.secondary} onClick={another}>
          Use a different account
        </button>
      </div>
    </main>
  )
}
