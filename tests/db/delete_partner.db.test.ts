import { describe, expect, it } from 'vitest'

import { anon, newAdmin, newMember, newPartner, service } from './support'

/* delete_partner, and deactivating a partner (a plain admin update of `active`). */

async function partnerRow(id: string) {
  const { data, error } = await service.from('partners').select('id, active').eq('id', id).maybeSingle()
  if (error) throw error
  return data
}

describe('delete_partner', () => {
  it("deletes a partner nobody redeemed at, with its reward and tiers, and returns 'deleted'", async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    await service.from('reward_tiers').insert({ reward_id: partner.rewardId, min_spend: 0, discount_percent: 10 })

    const { data, error } = await admin.rpc('delete_partner', { p_partner_id: partner.id })
    expect(error).toBeNull()
    expect(data).toBe('deleted')
    expect(await partnerRow(partner.id)).toBeNull()
    expect((await service.from('rewards').select('id').eq('id', partner.rewardId)).data).toEqual([])
    expect((await service.from('reward_tiers').select('reward_id').eq('reward_id', partner.rewardId)).data).toEqual([])
  })

  it("deactivates a partner with redemptions instead, keeping it in the member's history", async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await member.client!.rpc('self_report', { p_partner_id: partner.id })

    const { data } = await admin.rpc('delete_partner', { p_partner_id: partner.id })
    expect(data).toBe('deactivated')
    expect(await partnerRow(partner.id)).toEqual({ id: partner.id, active: false })

    const { data: history } = await member.client!.from('redemptions').select('partners(name)').eq('partner_id', partner.id)
    expect(history?.[0]?.partners).not.toBeNull()
  })

  it('raises PT404 for a partner that does not exist', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('delete_partner', { p_partner_id: '00000000-0000-4000-8000-000000000000' })
    expect(error?.code).toBe('PT404')
  })

  it('refuses members and anonymous callers, and deletes nothing', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    expect((await member.client!.rpc('delete_partner', { p_partner_id: partner.id })).error?.code).toBe('PT403')
    expect((await anon.rpc('delete_partner', { p_partner_id: partner.id })).error).not.toBeNull()
    expect(await partnerRow(partner.id)).not.toBeNull()
  })
})

describe('deactivating a partner', () => {
  it('takes it off the rewards list members see, and putting it back restores it', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const listed = async () =>
      ((await member.client!.from('partners').select('id').eq('id', partner.id).eq('active', true)).data ?? []).length

    expect(await listed()).toBe(1)
    await admin.from('partners').update({ active: false }).eq('id', partner.id)
    expect(await listed()).toBe(0)
    await admin.from('partners').update({ active: true }).eq('id', partner.id)
    expect(await listed()).toBe(1)
  })

  it('is not open to members', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await member.client!.from('partners').update({ active: false }).eq('id', partner.id)
    expect(await partnerRow(partner.id)).toEqual({ id: partner.id, active: true })
  })
})
