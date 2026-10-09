import { describe, expect, it } from 'vitest'

import { initials, offer, rewardTitle } from './offer'

describe('offer', () => {
  it('reads a flat discount as just the percent', () => {
    expect(offer([{ min_spend: 0, discount_percent: 10 }])).toEqual({ headline: '10%', tiers: [] })
  })

  it('reads tiers lowest first, whatever order they arrive in', () => {
    expect(
      offer([
        { min_spend: 20, discount_percent: 15 },
        { min_spend: 0, discount_percent: 10 },
      ]),
    ).toEqual({ headline: '10–15%', tiers: ['10% under $20', '15% from $20'] })
  })

  it('reads three tiers', () => {
    expect(
      offer([
        { min_spend: 0, discount_percent: 5 },
        { min_spend: 19.5, discount_percent: 10 },
        { min_spend: 40, discount_percent: 15 },
      ]).tiers,
    ).toEqual(['5% under $19.50', '10% from $19.50', '15% from $40'])
  })

  it('spells out a discount with a minimum spend', () => {
    expect(offer([{ min_spend: 20, discount_percent: 15 }])).toEqual({ headline: '15%', tiers: ['15% from $20'] })
  })

  it('has no headline without tiers', () => {
    expect(offer([])).toEqual({ headline: null, tiers: [] })
  })
})

describe('initials', () => {
  it('takes the first letter of the first two words', () => {
    expect(initials('Lunas')).toBe('L')
    expect(initials('Soi 7 Noodle Bar')).toBe('S7')
    expect(initials('  baan   grocer ')).toBe('BG')
  })
})

describe('rewardTitle', () => {
  it('says "off" for a flat discount', () => {
    expect(rewardTitle([{ min_spend: 0, discount_percent: 10 }])).toBe('10% off')
  })

  it('spells out every tier for the till', () => {
    expect(
      rewardTitle([
        { min_spend: 20, discount_percent: 15 },
        { min_spend: 0, discount_percent: 10 },
      ]),
    ).toBe('10% under $20, 15% from $20')
    expect(rewardTitle([{ min_spend: 20, discount_percent: 15 }])).toBe('15% from $20')
  })
})
