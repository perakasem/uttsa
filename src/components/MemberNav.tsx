import { useEffect, useState, type ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import { listHistory } from '../lib/api/redemptions'
import { listRewards } from '../lib/api/rewards'
import { historyKey, prefetch, REWARDS_KEY } from '../lib/cache'

import styles from './MemberNav.module.css'

/* Line icons on a 24 grid, stroked in the text colour. Each tab's name stays on the link
 * for screen readers and as a tooltip. */
const TABS: { to: string; label: string; icon: ReactNode }[] = [
  {
    to: '/',
    label: 'Card',
    icon: (
      <>
        <rect x="2" y="5" width="20" height="14" rx="2" />
        <path d="M2 10h20" />
      </>
    ),
  },
  {
    to: '/rewards',
    label: 'Rewards',
    icon: (
      <>
        <rect x="3" y="8" width="18" height="4" rx="1" />
        <path d="M12 8v13" />
        <path d="M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7" />
        <path d="M7.5 8a2.5 2.5 0 0 1 0-5C10 3 12 8 12 8s2-5 4.5-5a2.5 2.5 0 0 1 0 5" />
      </>
    ),
  },
  {
    to: '/profile',
    label: 'Profile',
    icon: (
      <>
        <circle cx="12" cy="8" r="4" />
        <path d="M20 21a8 8 0 0 0-16 0" />
      </>
    ),
  },
]

// Each screen mounts its own MemberNav, so the thumb would appear already in place. The
// last position is kept here, the new bar starts there, and moves on the next frame.
let lastIndex = -1

/* The member screens' tab bar (Main, Rewards, History in docs/design/screens; History is
 * now Profile). Not designed: the pill toggle. A track holds the three tabs and a thumb
 * slides under the current one. */
export function MemberNav() {
  const { pathname } = useLocation()
  const current = TABS.findIndex((tab) => (tab.to === '/' ? pathname === '/' : pathname.startsWith(tab.to)))
  const { state } = useAuth()
  const memberId = state.status === 'signed-in' ? state.member?.id : undefined

  // Warm the other tabs, so the first switch to them has nothing to wait for.
  useEffect(() => {
    prefetch(REWARDS_KEY, listRewards)
    if (memberId) prefetch(historyKey(memberId), () => listHistory(memberId))
  }, [memberId])

  const [shown, setShown] = useState(lastIndex >= 0 ? lastIndex : current)
  useEffect(() => {
    lastIndex = current
    const frame = requestAnimationFrame(() => setShown(current))
    return () => cancelAnimationFrame(frame)
  }, [current])
  const className = ({ isActive }: { isActive: boolean }) => `${styles.link} ${isActive ? styles.current : ''}`
  return (
    <nav aria-label="Primary" className={styles.nav}>
      <div className={styles.track}>
        {current >= 0 && <span aria-hidden="true" className={`${styles.thumb} ${styles[`at${shown}`] ?? ''}`} />}
        {TABS.map((tab) => (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.to === '/'}
            className={className}
            aria-label={tab.label}
            title={tab.label}
          >
            <svg className={styles.icon} viewBox="0 0 24 24" aria-hidden="true">
              {tab.icon}
            </svg>
          </NavLink>
        ))}
      </div>
    </nav>
  )
}
