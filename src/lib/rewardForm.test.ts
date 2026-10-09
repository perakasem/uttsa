import { describe, expect, it } from 'vitest'

import { checkTiers, rowsFromTiers } from './rewardForm'

describe('checkTiers', () => {
  it('reads a flat discount, with an empty threshold as $0', () => {
    expect(checkTiers([{ minSpend: '', percent: '10' }])).toEqual({
      ok: true,
      tiers: [{ min_spend: 0, discount_percent: 10 }],
    })
  })

  it('reads tiers in any order, with or without a dollar sign', () => {
    expect(
      checkTiers([
        { minSpend: '$20', percent: '15' },
        { minSpend: '0', percent: '10' },
      ]),
    ).toEqual({
      ok: true,
      tiers: [
        { min_spend: 0, discount_percent: 10 },
        { min_spend: 20, discount_percent: 15 },
      ],
    })
    expect(checkTiers([{ minSpend: '19.50', percent: '5' }]).ok).toBe(true)
  })

  it('rejects what the database would', () => {
    expect(checkTiers([]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '0', percent: '' }]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '0', percent: '0' }]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '0', percent: '101' }]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '0', percent: '12.5' }]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '-1', percent: '10' }]).ok).toBe(false)
    expect(checkTiers([{ minSpend: '1.005', percent: '10' }]).ok).toBe(false)
    expect(
      checkTiers([
        { minSpend: '20', percent: '10' },
        { minSpend: '20.00', percent: '15' },
      ]),
    ).toEqual({ ok: false, error: 'Two tiers start at the same spend.' })
  })
})

describe('rowsFromTiers', () => {
  it('starts a new reward with one empty row from $0', () => {
    expect(rowsFromTiers([])).toEqual([{ minSpend: '0', percent: '' }])
  })

  it('round-trips through checkTiers', () => {
    const tiers = [
      { min_spend: 0, discount_percent: 10 },
      { min_spend: 20, discount_percent: 15 },
    ]
    expect(checkTiers(rowsFromTiers(tiers))).toEqual({ ok: true, tiers })
  })
})
