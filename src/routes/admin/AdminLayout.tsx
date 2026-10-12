import { useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'

import { useAuth } from '../../auth/AuthProvider'
import { BrandMark, Wordmark } from '../../components/BrandMark'
import styles from './AdminLayout.module.css'

/* The admin shell from AdminMembers.dc.html: sidebar navigation and a wide main column.
 *
 * Not designed: on a wide screen the sidebar is fixed to the window, so the nav and Sign out
 * never scroll away, and the main column centres on the whole window whatever the sidebar
 * does. Clicking the logo closes it to a rail showing just the mark. Dragging its edge
 * resizes it: never narrower than its contents, never closer to the page content than
 * --space-admin-nav-clearance. Open state and width are remembered on this device. Below
 * --breakpoint-admin the sidebar stacks above the content instead. */
const SECTIONS = [
  { to: '/admin', label: 'Overview' },
  { to: '/admin/members', label: 'Members' },
  { to: '/admin/requests', label: 'Requests' },
  { to: '/admin/partners', label: 'Partners and rewards' },
  { to: '/admin/log', label: 'Redemption log' },
] as const

const COLLAPSED_KEY = 'uttsa.admin.navCollapsed'
const WIDTH_KEY = 'uttsa.admin.navWidth'
/* Arrow keys on the resize handle move it this many CSS pixels. */
const KEY_STEP = 16

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    // Not remembered: it still applies for this visit.
  }
}

export function AdminLayout({ children }: { children: ReactNode }) {
  const { signOut } = useAuth()
  // The redemption log is a wide table: it gets more of the window than the other sections.
  const wide = useLocation().pathname.startsWith('/admin/log')
  const [collapsed, setCollapsed] = useState(() => read(COLLAPSED_KEY) === '1')
  // Null: the default width from tokens.css.
  const [width, setWidth] = useState<number | null>(() => {
    const stored = Number(read(WIDTH_KEY))
    return stored > 0 ? stored : null
  })
  const [resizing, setResizing] = useState(false)
  const sidebar = useRef<HTMLElement>(null)
  const limits = useRef({ min: 0, max: Infinity })

  function toggle() {
    write(COLLAPSED_KEY, collapsed ? '0' : '1')
    setCollapsed(!collapsed)
  }

  /* The narrowest the sidebar can be without clipping, and the widest the stylesheet
   * allows (its max-width keeps clear of the page content). Measured, not assumed, so a
   * longer label or a larger font moves the limit with it. */
  function measure(): { min: number; max: number } {
    const el = sidebar.current!
    const { width: before, transition } = el.style
    el.style.transition = 'none'
    el.style.width = 'min-content'
    const min = el.getBoundingClientRect().width
    el.style.width = before
    el.style.transition = transition
    return { min, max: Number.parseFloat(getComputedStyle(el).maxWidth) || Infinity }
  }

  function apply(next: number, { save }: { save: boolean }) {
    const { min, max } = limits.current
    const clamped = Math.round(Math.min(Math.max(next, min), max))
    setWidth(clamped)
    if (save) write(WIDTH_KEY, String(clamped))
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    limits.current = measure()
    setResizing(true)
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    // The sidebar starts at the window's left edge, so the pointer's x is the width.
    if (resizing) apply(event.clientX, { save: false })
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    if (!resizing) return
    setResizing(false)
    apply(event.clientX, { save: true })
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    limits.current = measure()
    const current = sidebar.current!.getBoundingClientRect().width
    const target =
      event.key === 'ArrowLeft'
        ? current - KEY_STEP
        : event.key === 'ArrowRight'
          ? current + KEY_STEP
          : event.key === 'Home'
            ? limits.current.min
            : event.key === 'End'
              ? limits.current.max
              : null
    if (target === null) return
    event.preventDefault()
    apply(target, { save: true })
  }

  /* Double-click the edge to go back to the default width. */
  function reset() {
    setWidth(null)
    write(WIDTH_KEY, null)
  }

  const style = width === null ? undefined : ({ '--size-admin-nav': `${width}px` } as CSSProperties)
  const label = collapsed ? 'Show navigation' : 'Hide navigation'

  return (
    <div className={`sans-titles ${styles.page}`}>
      <aside
        ref={sidebar}
        style={style}
        className={`${styles.sidebar} ${collapsed ? styles.collapsed : ''} ${resizing ? styles.resizing : ''}`}
      >
        {/* The logo is the toggle: no separate button. */}
        <button
          type="button"
          className={styles.brand}
          onClick={toggle}
          aria-expanded={!collapsed}
          aria-controls="admin-nav"
          aria-label={label}
          title={label}
        >
          {collapsed ? <BrandMark size="lg" /> : <Wordmark suffix="Rewards Admin" />}
        </button>

        {/* Kept in the page while closed so it can fade; `inert` takes it out of the tab
         * order and the accessibility tree meanwhile. */}
        <div className={styles.body} inert={collapsed}>
          <nav id="admin-nav" aria-label="Admin" className={styles.nav}>
            {SECTIONS.map((section) => (
              <NavLink key={section.to} to={section.to} end={section.to === '/admin'} className={styles.link}>
                {section.label}
              </NavLink>
            ))}
          </nav>
          <button type="button" className={styles.signOut} onClick={() => void signOut()}>
            Sign out
          </button>
        </div>

        {!collapsed && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize navigation"
            aria-valuenow={width ?? undefined}
            tabIndex={0}
            title="Drag to resize. Double-click to reset."
            className={styles.handle}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onDoubleClick={reset}
            onKeyDown={onKeyDown}
          />
        )}
      </aside>
      <main className={`${styles.main} ${wide ? styles.wide : ''}`}>{children}</main>
    </div>
  )
}
