import type { ReactNode } from 'react'
import { NavLink } from 'react-router-dom'

import { useAuth } from '../../auth/AuthProvider'
import { Wordmark } from '../../components/BrandMark'
import styles from './AdminLayout.module.css'

/* The admin shell from AdminMembers.dc.html: sidebar navigation and a wide main column. */
const SECTIONS = [
  { to: '/admin', label: 'Overview' },
  { to: '/admin/members', label: 'Members' },
  { to: '/admin/partners', label: 'Partners and rewards' },
  { to: '/admin/links', label: 'Scanner links' },
  { to: '/admin/log', label: 'Redemption log' },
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
          {SECTIONS.map((section) => (
            <NavLink key={section.to} to={section.to} end={section.to === '/admin'} className={styles.link}>
              {section.label}
            </NavLink>
          ))}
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
