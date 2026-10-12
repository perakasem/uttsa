import styles from './Grain.module.css'

/* The grain over the ground on the member screens (sign-in, setup, card, rewards, profile,
 * bill). Decorative; not on /scan or /admin. */
export function Grain() {
  return <div className={styles.grain} aria-hidden="true" />
}
