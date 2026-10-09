import type { ReactNode } from 'react'

import styles from './Status.module.css'

/* Loading and error states. Not designed yet (HANDOFF "Not designed yet"): plain, on the
 * ground colour, no spinner. */

export function Waiting() {
  return <main className={styles.screen} aria-busy="true" aria-label="Loading" />
}

export function Unavailable() {
  return (
    <main className={styles.screen}>
      <div role="alert" className={styles.message}>
        <h1 className={styles.title}>Can’t reach UTTSA</h1>
        <p className={styles.body}>Check your connection and try again.</p>
        <button type="button" className={styles.retry} onClick={() => window.location.reload()}>
          Try again
        </button>
      </div>
    </main>
  )
}

/* The design's alert (AdminSignIn "isn't an admin"): red tint, title, one line of help. */
export function Alert({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div role="alert" className={styles.alert}>
      <span className={styles.alertTitle}>{title}</span>
      {children && <span className={styles.alertBody}>{children}</span>}
    </div>
  )
}
