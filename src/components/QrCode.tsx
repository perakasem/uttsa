import { useMemo } from 'react'

import { QUIET_ZONE, qrSymbol } from '../lib/qr'
import styles from './QrCode.module.css'

/* Black on white with a quiet zone, never styled (HANDOFF "Behaviour notes"). */
export function QrCode({ text, label }: { text: string; label: string }) {
  const { size, path } = useMemo(() => qrSymbol(text), [text])
  const span = size + QUIET_ZONE * 2
  return (
    <svg
      className={styles.qr}
      viewBox={`${-QUIET_ZONE} ${-QUIET_ZONE} ${span} ${span}`}
      shapeRendering="crispEdges"
      role="img"
      aria-label={label}
    >
      <rect className={styles.light} x={-QUIET_ZONE} y={-QUIET_ZONE} width={span} height={span} />
      <path className={styles.dark} d={path} />
    </svg>
  )
}
