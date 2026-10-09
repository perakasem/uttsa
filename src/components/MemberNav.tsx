import { NavLink } from 'react-router-dom'

import styles from './MemberNav.module.css'

/* The member screens' tab bar (Main, Rewards, History in docs/design/screens). */
export function MemberNav() {
  const className = ({ isActive }: { isActive: boolean }) => `${styles.link} ${isActive ? styles.current : ''}`
  return (
    <nav aria-label="Primary" className={styles.nav}>
      <NavLink to="/" end className={className}>
        Card
      </NavLink>
      <NavLink to="/rewards" className={className}>
        Rewards
      </NavLink>
      <NavLink to="/history" className={className}>
        History
      </NavLink>
    </nav>
  )
}
