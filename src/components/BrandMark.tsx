import styles from './BrandMark.module.css'

/* The UTTSA logo. It shares the 192px manifest icon, which the PWA already precaches, so
 * the offline card keeps its mark; the full- variant for dark grounds is precached too.
 * Decorative: every use sits next to the "UTTSA" name. */
export function BrandMark({
  size = 'md',
  muted = false,
  onDark = false,
}: {
  size?: 'md' | 'lg' | 'xl' | 'xxl' | 'title' | 'card'
  muted?: boolean
  onDark?: boolean
}) {
  return (
    <img
      className={`${styles.mark} ${styles[size]} ${muted ? styles.muted : ''}`}
      src={onDark ? '/full-android-chrome-192x192.png' : '/android-chrome-192x192.png'}
      alt=""
    />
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
