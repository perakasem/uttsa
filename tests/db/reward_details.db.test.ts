import { describe, expect, it } from 'vitest'

import { newAdmin, newMember, newPartner, service } from './support'

/* The reward_details migration: categories, terms as chips, and tiered discounts, as the
 * Rewards list (M3) reads them. Tiers are visible exactly when their reward is. */

async function addTiers(rewardId: string, tiers: [number, number][]) {
  const { error } = await service
    .from('reward_tiers')
    .insert(tiers.map(([min_spend, discount_percent]) => ({ reward_id: rewardId, min_spend, discount_percent })))
  if (error) throw error
}

describe('reward tiers', () => {
  it('a member reads category, terms and tiers of a live reward, as /rewards asks for them', async () => {
    const partner = await newPartner()
    await service.from('partners').update({ category: 'Café' }).eq('id', partner.id)
    await service.from('rewards').update({ terms: ['Dine-in', 'Up to 4 guests'] }).eq('id', partner.rewardId)
    await addTiers(partner.rewardId, [
      [0, 10],
      [20, 15],
    ])
    const me = await newMember({ signedIn: true })

    const { data, error } = await me
      .client!.from('partners')
      .select('id, name, category, rewards!inner(title, terms, active, reward_tiers(min_spend, discount_percent))')
      .eq('id', partner.id)
      .eq('rewards.active', true)
      .single()
    expect(error).toBeNull()
    expect(data!.category).toBe('Café')
    expect(data!.rewards).toHaveLength(1)
    expect(data!.rewards[0]!.terms).toEqual(['Dine-in', 'Up to 4 guests'])
    expect(data!.rewards[0]!.reward_tiers).toEqual(
      expect.arrayContaining([
        { min_spend: 0, discount_percent: 10 },
        { min_spend: 20, discount_percent: 15 },
      ]),
    )
  })

  it('a member cannot read tiers of an inactive reward or an inactive partner', async () => {
    const retired = await newPartner()
    await addTiers(retired.rewardId, [[0, 10]])
    await service.from('rewards').update({ active: false }).eq('id', retired.rewardId)

    const closed = await newPartner()
    await addTiers(closed.rewardId, [[0, 10]])
    await service.from('partners').update({ active: false }).eq('id', closed.id)

    const me = await newMember({ signedIn: true })
    const { data, error } = await me
      .client!.from('reward_tiers')
      .select('reward_id')
      .in('reward_id', [retired.rewardId, closed.rewardId])
    expect(error).toBeNull()
    expect(data).toEqual([])
  })

  it('a member cannot write tiers or a partner category', async () => {
    const partner = await newPartner()
    const me = await newMember({ signedIn: true })

    const insert = await me.client!.from('reward_tiers').insert({ reward_id: partner.rewardId, discount_percent: 90 })
    expect(insert.error).not.toBeNull()

    await me.client!.from('partners').update({ category: 'Hacked' }).eq('id', partner.id)
    const { data } = await service.from('partners').select('category').eq('id', partner.id).single()
    expect(data!.category).toBeNull()
  })

  it('an admin sets category and edits tiers', async () => {
    const partner = await newPartner()
    const admin = await newAdmin()

    expect((await admin.from('partners').update({ category: 'Bookshop' }).eq('id', partner.id)).error).toBeNull()
    expect(
      (await admin.from('reward_tiers').insert({ reward_id: partner.rewardId, min_spend: 0, discount_percent: 12 })).error,
    ).toBeNull()
    expect(
      (await admin.from('reward_tiers').update({ discount_percent: 15 }).eq('reward_id', partner.rewardId)).error,
    ).toBeNull()

    const { data } = await service.from('reward_tiers').select('discount_percent').eq('reward_id', partner.rewardId)
    expect(data).toEqual([{ discount_percent: 15 }])

    expect((await admin.from('reward_tiers').delete().eq('reward_id', partner.rewardId)).error).toBeNull()
    const after = await service.from('reward_tiers').select('reward_id').eq('reward_id', partner.rewardId)
    expect(after.data).toEqual([])
  })

  it('rejects a percent outside 1–100, a negative minimum, a duplicate threshold, and a blank term', async () => {
    const partner = await newPartner()
    const bad: [number, number][] = [
      [0, 0],
      [0, 101],
      [-1, 10],
    ]
    for (const [min_spend, discount_percent] of bad) {
      const { error } = await service
        .from('reward_tiers')
        .insert({ reward_id: partner.rewardId, min_spend, discount_percent })
      expect(error?.code).toBe('23514')
    }
    await addTiers(partner.rewardId, [[0, 10]])
    const duplicate = await service.from('reward_tiers').insert({ reward_id: partner.rewardId, min_spend: 0, discount_percent: 12 })
    expect(duplicate.error?.code).toBe('23505')

    const blank = await service.from('rewards').update({ terms: ['ok', ''] }).eq('id', partner.rewardId)
    expect(blank.error?.code).toBe('23514')
  })
})
