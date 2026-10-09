import type { Tier } from './offer'

/* The Partners and rewards editor's tier rows, as typed, checked before save_partner sees
 * them. The database enforces the same rules (reward_tiers checks); this only says which
 * row is wrong in words an admin can act on. */

export type TierRow = { minSpend: string; percent: string }

export type TierCheck = { ok: true; tiers: Tier[] } | { ok: false; error: string }

export function checkTiers(rows: TierRow[]): TierCheck {
  if (rows.length === 0) return { ok: false, error: 'Add a discount.' }
  const tiers: Tier[] = []
  for (const row of rows) {
    const minText = row.minSpend.trim() === '' ? '0' : row.minSpend.trim().replace(/^\$/, '')
    if (!/^\d+(\.\d{1,2})?$/.test(minText)) return { ok: false, error: 'Spend thresholds are dollar amounts, like 20 or 19.50.' }
    if (!/^\d+$/.test(row.percent.trim())) return { ok: false, error: 'Each discount is a whole percent.' }
    const percent = Number(row.percent.trim())
    if (percent < 1 || percent > 100) return { ok: false, error: 'Each discount is between 1% and 100%.' }
    tiers.push({ min_spend: Number(minText), discount_percent: percent })
  }
  const thresholds = tiers.map((t) => t.min_spend)
  if (new Set(thresholds).size !== thresholds.length) return { ok: false, error: 'Two tiers start at the same spend.' }
  return { ok: true, tiers: tiers.sort((a, b) => a.min_spend - b.min_spend) }
}

export function rowsFromTiers(tiers: Tier[]): TierRow[] {
  if (tiers.length === 0) return [{ minSpend: '0', percent: '' }]
  return [...tiers]
    .sort((a, b) => a.min_spend - b.min_spend)
    .map((t) => ({ minSpend: String(t.min_spend), percent: String(t.discount_percent) }))
}
