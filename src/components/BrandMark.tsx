import styles from './BrandMark.module.css'

/* Stand-in for the UTTSA logo (docs/design/HANDOFF.md "Placeholders to replace"). The three
 * bars are the design's placeholder; swap this component when the real mark arrives. */
export function BrandMark({ size = 'md', muted = false }: { size?: 'sm' | 'md' | 'lg'; muted?: boolean }) {
  return (
    <svg className={`${styles.mark} ${styles[size]} ${muted ? styles.muted : ''}`} viewBox="0 0 20 24" aria-hidden="true">
      <rect x="0" y="0" width="20" height="3" />
      <rect x="3" y="0" width="3" height="24" />
      <rect x="14" y="0" width="3" height="24" />
    </svg>
  )
}

export function Wordmark({ suffix }: { suffix?: string }) {
  return (
    <span className={styles.wordmark}>
      <BrandMark />
      <span className={styles.name}>UTTSA</span>
      {suffix && <span className={styles.suffix}>{suffix}</span>}
    </span>
  )
}
