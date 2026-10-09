import type { ReactNode } from 'react'
import { NavLink } from 'react-router-dom'

import { useAuth } from '../../auth/AuthProvider'
import { Wordmark } from '../../components/BrandMark'
import styles from './AdminLayout.module.css'

/* The admin shell from AdminMembers.dc.html: sidebar navigation and a wide main column.
 * Sections arrive with their gates; until then they are listed but not linked. */
const SECTIONS = [
  { to: '/admin/members', label: 'Members' },
  { to: null, label: 'Overview' }, // gate 6
  { to: '/admin/partners', label: 'Partners and rewards' },
  { to: '/admin/links', label: 'Scanner links' },
  { to: null, label: 'Redemption log' }, // gate 6
] as const

export function AdminLayout({ children }: { children: ReactNode }) {
  const { signOut } = useAuth()
  return (
    <div className={styles.page}>
      <aside className={styles.sidebar}>
        <div className={styles.brand}>
          <Wordmark suffix="Admin" />
        </div>
        <nav aria-label="Admin" className={styles.nav}>
          {SECTIONS.map((section) =>
            section.to ? (
              <NavLink key={section.label} to={section.to} className={styles.link}>
                {section.label}
              </NavLink>
            ) : (
              <span key={section.label} className={`${styles.link} ${styles.pending}`} aria-disabled="true">
                {section.label}
              </span>
            ),
          )}
        </nav>
        {/* Not designed: sign-out. */}
        <button type="button" className={styles.signOut} onClick={() => void signOut()}>
          Sign out
        </button>
      </aside>
      <main className={styles.main}>{children}</main>
    </div>
  )
}
