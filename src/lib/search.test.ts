import { describe, expect, it } from 'vitest'

import type { PartnerReward } from './api/rewards'
import { matchesMember, matchesPartner } from './search'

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

describe('matchesMember', () => {
  const member = {
    id: 'm',
    member_code: 'M-4F7K2',
    full_name: 'Prompirara Jongaraya',
    preferred_name: 'Pim',
    email: 'pim@example.com',
    status: 'active',
    level: 'grad',
    institution: 'utm',
    institution_other: null,
    major: 'Biology',
    marketing_consent_at: null,
    expires_at: null,
    created_at: '2026-10-01T00:00:00Z',
  } as const

  it('finds a member by any of name, preferred name, email, ID, institution and major', () => {
    for (const query of ['jongaraya', 'pim', 'example.com', 'm-4f7', 'mississauga', 'bio']) {
      expect(matchesMember(member, query)).toBe(true)
    }
  })

  it('needs every word, in any order, ignoring case and accents', () => {
    expect(matchesMember(member, 'BIO prompirara')).toBe(true)
    expect(matchesMember(member, 'bío')).toBe(true)
    expect(matchesMember(member, 'bio chemistry')).toBe(false)
  })

  it('matches everyone on an empty query', () => {
    expect(matchesMember(member, '   ')).toBe(true)
  })
})
