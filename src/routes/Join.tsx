import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { Guard } from '../auth/Guard'
import { decideJoin } from '../auth/routing'
import { BrandMark } from '../components/BrandMark'
import { DetailsFields } from '../components/DetailsFields'
import { FieldNotice } from '../components/FieldNotice'
import { Alert } from '../components/Status'
import type { Member } from '../lib/api/auth'
import { requestMembership, type RequestResult } from '../lib/api/requests'
import { detailsComplete, detailsProblems, type Details } from '../lib/institutions'
import { formatValidTo } from '../lib/validTo'
import styles from './Setup.module.css'

/* `/join` (PRD M7). Not designed: built in the setup screen's frame and field style.
 *
 * Asks for the address their setup link goes to (any address: setup links whichever Google
 * account they choose), their name and the details
 * an admin needs to approve them. Once approved they get the usual setup email (M1). An
 * address already on the roster or already waiting is told so, and nothing new is stored. */
export default function Join() {
  const { state } = useAuth()
  const member = state.status === 'signed-in' ? state.member : null
  return (
    <Guard decide={decideJoin}>
      {(view) => (view === 'renew' && member ? <JoinForm renewing={member} /> : <JoinForm renewing={null} />)}
    </Guard>
  )
}

type Phase = 'form' | 'sending' | RequestResult

// The same shape the database accepts (request_membership).
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

const organiser = import.meta.env.VITE_ORGANISER_EMAIL

/* `renewing`: a signed-in member whose membership expired (decideJoin's 'renew'). The same
 * form, as a renewal: their email fixed, their name and details filled in to check, and
 * request_membership stores it as a renewal of their membership. */
function JoinForm({ renewing }: { renewing: Member | null }) {
  const [email, setEmail] = useState(renewing?.email ?? '')
  const [name, setName] = useState(renewing?.full_name ?? '')
  const [details, setDetails] = useState<Details>({
    level: renewing?.level ?? null,
    institution: renewing?.institution ?? null,
    institutionOther: renewing?.institution_other ?? '',
    major: renewing?.major ?? '',
  })
  const [phase, setPhase] = useState<Phase>('form')
  const [error, setError] = useState<string | null>(null)
  // Checked here rather than by the browser (the form is noValidate), so each message is a
  // FieldNotice under its field instead of the browser's bubble. Shown once someone has
  // tried to submit, then kept up to date as they type: a notice goes when its field is
  // filled. The button stays enabled, so pressing it is how they find what is missing.
  const [tries, setTries] = useState(0)
  const shown = tries > 0
  const emailNotice = !shown
    ? null
    : email.trim() === ''
      ? 'Enter your email address.'
      : !EMAIL.test(email.trim())
        ? 'Enter an email address like name@example.com.'
        : null
  const nameNotice = shown && name.trim() === '' ? 'Enter your full name.' : null
  const problems = shown ? detailsProblems(details) : {}
  const form = useRef<HTMLFormElement>(null)

  // After a try with gaps, take them to the first one.
  useEffect(() => {
    if (tries > 0) form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
  }, [tries])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    if (!EMAIL.test(email.trim()) || name.trim() === '' || !detailsComplete(details)) {
      setTries((n) => n + 1)
      return
    }
    setPhase('sending')
    const outcome = await requestMembership({
      email,
      fullName: name,
      level: details.level!,
      institution: details.institution!,
      institutionOther: details.institutionOther,
      major: details.major,
    })
    if (outcome.ok) {
      setPhase(outcome.result)
      return
    }
    setPhase('form')
    setError(
      outcome.reason === 'invalid'
        ? 'Check your details and try again.'
        : outcome.reason === 'busy'
          ? 'We’re getting a lot of requests. Try again in a few minutes.'
          : 'Your request wasn’t sent. Try again.',
    )
  }

  if (phase === 'requested' || phase === 'renewal' || phase === 'pending' || phase === 'invited') {
    const address = email.trim().toLowerCase()
    const { title, lede } = {
      requested: {
        title: 'Thanks for asking to join',
        lede: `Once an organiser approves your request, you’ll get an email at ${address} to create your account.`,
      },
      renewal: {
        title: 'We’ll ask to renew your membership',
        lede: `Your membership with ${address} has expired. Once an organiser approves your renewal, your card works again: sign in with Google as before.`,
      },
      pending: {
        title: 'You’ve already asked',
        lede: `There’s a request for ${address} waiting for an organiser. You’ll get an email there once it’s approved.`,
      },
      invited: {
        title: 'You’re already approved',
        lede: `Check ${address} for the email to create your account. It may be in spam.`,
      },
    }[phase]
    return (
      <main className={styles.screen}>
        <div className={styles.top}>
          <BrandMark />
          <span className={styles.step}>{renewing ? 'Renew' : 'Join'}</span>
        </div>
        <div className={styles.heading}>
          <h1 className={styles.title}>{title}</h1>
          <p className={styles.lede}>{lede}</p>
        </div>
        <div className={styles.actions}>
          <p className={styles.footnote}>Already a member?</p>
          <Link to="/login" className={styles.link}>
            Sign in
          </Link>
        </div>
      </main>
    )
  }

  return (
    <main className={styles.screen}>
      <div className={styles.top}>
        <BrandMark />
        <span className={styles.step}>{renewing ? 'Renew' : 'Join'}</span>
      </div>

      <div className={styles.heading}>
        <h1 className={styles.title}>{renewing ? 'Renew your membership' : 'Join UTTSA'}</h1>
        <p className={styles.lede}>
          {renewing?.expires_at
            ? `Your membership expired on ${formatValidTo(renewing.expires_at)}. Check your details, and an organiser will renew it.`
            : 'Ask for a membership. An organiser reviews every request.'}
        </p>
      </div>

      <form ref={form} id="join" className={styles.form} onSubmit={submit} noValidate>
        <div className={styles.field}>
          <label htmlFor="join-email" className={styles.label}>
            Email
          </label>
          {renewing ? (
            // Their account's address, as /setup shows it: a renewal is of this membership.
            <div className={styles.fixed}>
              <input id="join-email" type="email" value={email} readOnly className={styles.fixedInput} />
              <span className={styles.verified}>Your account</span>
            </div>
          ) : (
            <input
              id="join-email"
              type="email"
              autoComplete="email"
              required
              maxLength={320}
              value={email}
              onChange={(e) => {
                setEmail(e.target.value)
                if (phase === 'member' || phase === 'deactivated') setPhase('form')
              }}
              aria-invalid={emailNotice !== null}
              aria-describedby={emailNotice ? 'join-email-notice' : 'join-email-hint'}
              className={styles.input}
            />
          )}
          {emailNotice ? (
            <FieldNotice id="join-email-notice">{emailNotice}</FieldNotice>
          ) : (
            !renewing && (
              <span id="join-email-hint" className={styles.hint}>
                We’ll send your account setup link here.
              </span>
            )
          )}
        </div>
        <div className={styles.field}>
          <label htmlFor="join-name" className={styles.label}>
            Full name
          </label>
          <input
            id="join-name"
            type="text"
            autoComplete="name"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-invalid={nameNotice !== null}
            aria-describedby={nameNotice ? 'join-name-notice' : undefined}
            className={styles.input}
          />
          {nameNotice && <FieldNotice id="join-name-notice">{nameNotice}</FieldNotice>}
        </div>
        <DetailsFields value={details} onChange={setDetails} problems={problems} />
        {/* Not designed: what partners see of all this (only the name, on the verdict). */}
        <p className={styles.hint}>
          Partners only see your full name, to check your card. Nothing else you give us is shared with them.
        </p>
      </form>

      {/* As /login's actions, so the two pages swap in place: the button, then one line
       * linking to the other. */}
      <div className={`${styles.actions} ${styles.actionsPaired}`}>
        {phase === 'member' && <Alert title="That email is already a member">Sign in with Google instead.</Alert>}
        {/* Deactivated by an admin: not something a request can undo. The same contact as the
         * inactive card's "Contact organisers". */}
        {phase === 'deactivated' && (
          <Alert title="That membership has been deactivated">
            {organiser ? (
              <>
                Contact a <a href={`mailto:${organiser}`}>UTTSA organiser</a> about it.
              </>
            ) : (
              'Contact a UTTSA organiser about it.'
            )}
          </Alert>
        )}
        {error && <Alert title={error} />}
        <button type="submit" form="join" disabled={phase === 'sending'}>
          {phase === 'sending' ? 'Sending…' : renewing ? 'Ask to renew' : 'Ask to join'}
        </button>
        <p className={styles.footnote}>
          {renewing ? (
            <Link to="/" className={styles.footnoteLink}>
              Back to your card <span aria-hidden="true">→</span>
            </Link>
          ) : (
            <>
              Already a member?{' '}
              <Link to="/login" className={styles.footnoteLink}>
                Sign in <span aria-hidden="true">→</span>
              </Link>
            </>
          )}
        </p>
      </div>
    </main>
  )
}
