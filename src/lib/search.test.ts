import { describe, expect, it } from 'vitest'

import type { PartnerReward } from './api/rewards'
import { matchesPartner } from './search'

const noodles = {
  name: 'Chao Phraya Noodles',
  category: 'Restaurant',
  title: '15% off',
  terms: ['Dine-in only'],
} as PartnerReward

describe('matchesPartner', () => {
  it('matches everything on an empty or blank query', () => {
    expect(matchesPartner(noodles, '')).toBe(true)
    expect(matchesPartner(noodles, '   ')).toBe(true)
  })

  it('needs every word, in any field, in any order', () => {
    expect(matchesPartner(noodles, 'noodle 15')).toBe(true)
    expect(matchesPartner(noodles, 'dine restaurant')).toBe(true)
    expect(matchesPartner(noodles, 'noodle bakery')).toBe(false)
  })

  it('ignores case and accents', () => {
    expect(matchesPartner({ ...noodles, name: 'Siam Study Café' }, 'CAFE')).toBe(true)
    expect(matchesPartner(noodles, 'PHRAYÁ')).toBe(true)
  })
})
