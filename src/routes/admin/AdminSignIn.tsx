import { useState } from 'react'

import { useAuth } from '../../auth/AuthProvider'
import { BrandMark } from '../../components/BrandMark'
import { GoogleButton } from '../../components/GoogleButton'
import { Alert } from '../../components/Status'
import { signInWithGoogle } from '../../lib/api/auth'
import styles from './AdminSignIn.module.css'

/* AdminSignIn.dc.html. `denied` is the "isn't an admin" state: a signed-in account without
 * admin, or a Google account GoTrue refused outright. Trying again signs out first, so the
 * person can pick a different Google account. */
export function AdminSignIn({ denied }: { denied: boolean }) {
  const { state, signOut } = useAuth()
  const [busy, setBusy] = useState(false)
  const email = state.status === 'signed-in' ? state.email : null

  async function google() {
    setBusy(true)
    try {
      if (state.status === 'signed-in') await signOut()
      await signInWithGoogle('/admin', { chooseAccount: true })
    } catch {
      setBusy(false)
    }
  }

  return (
    <div className={styles.page}>
      <section aria-hidden="true" className={styles.panel}>
        <div className={styles.brand}>
          <BrandMark size="lg" />
          <span className={styles.name}>UTTSA</span>
          <span className={styles.dim}>Admin</span>
        </div>
        <div className={styles.pitch}>
          <span className={styles.claim}>Members, partners and every redemption, in one place.</span>
          <span className={styles.org}>University of Toronto Thai Student Association</span>
        </div>
      </section>

      <main className={styles.main}>
        <div className={styles.box}>
          <div className={styles.heading}>
            <h1>Sign in to Admin</h1>
            <p className={styles.lede}>For organisers only. Use the Google account an existing admin added.</p>
          </div>

          <GoogleButton shape="admin" onClick={google} disabled={busy} />

          {denied && (
            <Alert title="That account isn’t an admin">
              {email ? `${email} has no admin access.` : 'That Google account has no admin access.'} Ask an existing
              organiser to add it, or try another Google account.
            </Alert>
          )}

          <div className={styles.footer}>
            <span>Looking for your member card? Open it on your phone.</span>
            <span>Partner staff sign in from their scanner invite.</span>
          </div>
        </div>
      </main>
    </div>
  )
}
