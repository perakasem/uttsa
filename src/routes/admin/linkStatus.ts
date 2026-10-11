import type { AdminPartner } from '../../lib/api/partners'

/* A partner's scanner link, as its row and its panel describe it. */
export type LinkStatus = { label: string; sentence: string; tone: 'ok' | 'pending' | 'off' }

export function linkStatus(p: Pick<AdminPartner, 'linkFingerprint' | 'lastScanAt'>): LinkStatus {
  if (!p.linkFingerprint) return { label: 'No link', sentence: 'No scanner link', tone: 'off' }
  if (!p.lastScanAt) return { label: 'Not used yet', sentence: 'Link not used yet', tone: 'pending' }
  return { label: 'Active', sentence: 'Link active', tone: 'ok' }
}
