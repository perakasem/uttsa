import { describe, expect, it } from 'vitest'

import { anon, awayFromBoundary, codeFor, newAdmin, newMember, newPartner, redemptionsAtPartner, service } from './support'

/* The gate 4 functions: scanner_partner, revoke_partner_link, save_partner. */

describe('scanner_partner', () => {
  it('returns the partner name for a live link, and logs nothing', async () => {
    const partner = await newPartner()
    const { data: name } = await service.from('partners').select('name').eq('id', partner.id).single()

    const { data, error } = await anon.rpc('scanner_partner', { p_partner_token: partner.token })
    expect(error).toBeNull()
    expect(data).toBe(name!.name)
    expect(await redemptionsAtPartner(partner.id)).toEqual([])
  })

  it('raises PT401 for an unknown token', async () => {
    const { error } = await anon.rpc('scanner_partner', { p_partner_token: 'not-a-token' })
    expect(error?.code).toBe('PT401')
  })

  it('raises PT401 once the link is replaced', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    await admin.rpc('create_partner_link', { p_partner_id: partner.id })
    const { error } = await anon.rpc('scanner_partner', { p_partner_token: partner.token })
    expect(error?.code).toBe('PT401')
  })

  it('raises PT401 for an inactive partner', async () => {
    const partner = await newPartner()
    await service.from('partners').update({ active: false }).eq('id', partner.id)
    const { error } = await anon.rpc('scanner_partner', { p_partner_token: partner.token })
    expect(error?.code).toBe('PT401')
  })
})

describe('revoke_partner_link', () => {
  it('stops the link working, with nothing in its place', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()

    const { error } = await admin.rpc('revoke_partner_link', { p_partner_id: partner.id })
    expect(error).toBeNull()

    const { data: row } = await service.from('partners').select('link_token_hash').eq('id', partner.id).single()
    expect(row!.link_token_hash).toBeNull()

    const member = await newMember()
    await awayFromBoundary()
    const scan = await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    expect(scan.error?.code).toBe('PT401')
    expect(await redemptionsAtPartner(partner.id)).toEqual([])
  })

  it('refuses a member and anonymous callers', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    expect((await member.client!.rpc('revoke_partner_link', { p_partner_id: partner.id })).error?.code).toBe('PT403')
    expect((await anon.rpc('revoke_partner_link', { p_partner_id: partner.id })).error).not.toBeNull()
    expect((await anon.rpc('scanner_partner', { p_partner_token: partner.token })).error).toBeNull()
  })

  it('reports an unknown partner', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('revoke_partner_link', { p_partner_id: '00000000-0000-4000-8000-000000000000' })
    expect(error?.code).toBe('PT404')
  })
})

describe('save_partner', () => {
  const tiered = [
    { min_spend: 0, discount_percent: 10 },
    { min_spend: 20, discount_percent: 15 },
  ]

  async function liveReward(partnerId: string) {
    const { data } = await service
      .from('rewards')
      .select('id, title, terms, reward_tiers(min_spend, discount_percent)')
      .eq('partner_id', partnerId)
      .eq('active', true)
      .single()
    return data!
  }

  it('creates a partner with its reward and tiers', async () => {
    const admin = await newAdmin()
    const { data: id, error } = await admin.rpc('save_partner', {
      p_partner_id: null as unknown as string,
      p_name: '  Test Café  ',
      p_category: 'Café',
      p_title: '10% under $20, 15% from $20',
      p_terms: ['Dine-in'],
      p_tiers: tiered,
    })
    expect(error).toBeNull()

    const { data: partner } = await service.from('partners').select('name, category').eq('id', id!).single()
    expect(partner).toEqual({ name: 'Test Café', category: 'Café' })
    const reward = await liveReward(id!)
    expect(reward.title).toBe('10% under $20, 15% from $20')
    expect(reward.terms).toEqual(['Dine-in'])
    expect(reward.reward_tiers).toEqual(expect.arrayContaining(tiered))
  })

  it('retires a changed reward, so past redemptions keep the old one', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember()
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })

    const { error } = await admin.rpc('save_partner', {
      p_partner_id: partner.id,
      p_name: 'Renamed',
      p_category: '',
      p_title: '12% off',
      p_terms: [],
      p_tiers: [{ min_spend: 0, discount_percent: 12 }],
    })
    expect(error).toBeNull()

    const reward = await liveReward(partner.id)
    expect(reward.id).not.toBe(partner.rewardId)
    expect(reward.title).toBe('12% off')
    const { data: old } = await service.from('rewards').select('active').eq('id', partner.rewardId).single()
    expect(old!.active).toBe(false)
    const [row] = await redemptionsAtPartner(partner.id)
    expect(row!.reward_id).toBe(partner.rewardId)
    const { data: p } = await service.from('partners').select('category').eq('id', partner.id).single()
    expect(p!.category).toBeNull()
  })

  it('leaves an unchanged reward alone when only the partner changes', async () => {
    const admin = await newAdmin()
    const save = (name: string) =>
      admin.rpc('save_partner', {
        p_partner_id: id,
        p_name: name,
        p_category: 'Café',
        p_title: '10% under $20, 15% from $20',
        p_terms: ['Dine-in'],
        // Same tiers, other order and spelling: still unchanged.
        p_tiers: name === 'First' ? tiered : [{ min_spend: 20.0, discount_percent: 15 }, { min_spend: 0, discount_percent: 10 }],
      })
    let id = null as unknown as string
    id = (await save('First')).data!
    const before = await liveReward(id)
    expect((await save('Second')).error).toBeNull()
    expect((await liveReward(id)).id).toBe(before.id)
  })

  it('writes nothing when a tier is invalid', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const { error } = await admin.rpc('save_partner', {
      p_partner_id: partner.id,
      p_name: 'Should not stick',
      p_category: null as unknown as string,
      p_title: '0% off',
      p_terms: [],
      p_tiers: [{ min_spend: 0, discount_percent: 0 }],
    })
    expect(error?.code).toBe('23514')
    expect((await liveReward(partner.id)).id).toBe(partner.rewardId)
    const { data: p } = await service.from('partners').select('name').eq('id', partner.id).single()
    expect(p!.name).not.toBe('Should not stick')
  })

  it('with no tiers, retires the reward and keeps the partner', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember()
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })

    const { data: id, error } = await admin.rpc('save_partner', {
      p_partner_id: partner.id,
      p_name: 'Between offers',
      p_category: '',
      p_title: '',
      p_terms: [],
      p_tiers: [],
    })
    expect(error).toBeNull()
    expect(id).toBe(partner.id)

    const { data: rewards } = await service.from('rewards').select('id, active').eq('partner_id', partner.id)
    expect(rewards).toEqual([{ id: partner.rewardId, active: false }])
    const { data: p } = await service.from('partners').select('name, active').eq('id', partner.id).single()
    expect(p).toEqual({ name: 'Between offers', active: true })
    const [row] = await redemptionsAtPartner(partner.id)
    expect(row!.reward_id).toBe(partner.rewardId)
  })

  it('creates a partner with no reward', async () => {
    const admin = await newAdmin()
    const { data: id, error } = await admin.rpc('save_partner', {
      p_partner_id: null as unknown as string,
      p_name: 'No reward yet',
      p_category: null as unknown as string,
      p_title: '',
      p_terms: [],
      p_tiers: [],
    })
    expect(error).toBeNull()
    const { data: rewards } = await service.from('rewards').select('id').eq('partner_id', id!)
    expect(rewards).toEqual([])
  })

  it('gives a reward back to a partner that had none', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const save = (tiers: { min_spend: number; discount_percent: number }[]) =>
      admin.rpc('save_partner', {
        p_partner_id: partner.id,
        p_name: 'Back again',
        p_category: '',
        p_title: tiers.length ? '10% off' : '',
        p_terms: [],
        p_tiers: tiers,
      })
    expect((await save([])).error).toBeNull()
    expect((await save([{ min_spend: 0, discount_percent: 10 }])).error).toBeNull()
    const reward = await liveReward(partner.id)
    expect(reward.id).not.toBe(partner.rewardId)
    expect(reward.title).toBe('10% off')
  })

  it('requires tiers to be an array', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('save_partner', {
      p_partner_id: null as unknown as string,
      p_name: 'Bad tiers',
      p_category: null as unknown as string,
      p_title: 'x',
      p_terms: [],
      p_tiers: null as unknown as [],
    })
    expect(error?.code).toBe('PT422')
  })

  it('refuses a member', async () => {
    const member = await newMember({ signedIn: true })
    const { error } = await member.client!.rpc('save_partner', {
      p_partner_id: null as unknown as string,
      p_name: 'Nope',
      p_category: null as unknown as string,
      p_title: '10% off',
      p_terms: [],
      p_tiers: [{ min_spend: 0, discount_percent: 10 }],
    })
    expect(error?.code).toBe('PT403')
  })
})
