import { describe, expect, it } from 'vitest'

import {
  anon,
  awayFromBoundary,
  codeFor,
  newMember,
  newPartner,
  redemptionsFor,
  service,
} from './support'

describe('self_report', () => {
  it('logs a self_reported, valid row for the caller and returns its id', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id, error } = await member.client!.rpc('self_report', { p_partner_id: partner.id })

    expect(error).toBeNull()
    const rows = await redemptionsFor(member.id)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      id,
      partner_id: partner.id,
      reward_id: partner.rewardId,
      method: 'self_reported',
      result: 'valid',
    })
  })

  it('is not capped', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    for (let i = 0; i < 3; i++) {
      const { error } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
      expect(error).toBeNull()
    }
    expect(await redemptionsFor(member.id)).toHaveLength(3)
  })

  it('refuses an inactive member', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true, status: 'inactive' })
    const { error } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    expect(error?.code).toBe('PT403')
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it('refuses an unknown partner', async () => {
    const member = await newMember({ signedIn: true })
    const { error } = await member.client!.rpc('self_report', {
      p_partner_id: '00000000-0000-4000-8000-000000000000',
    })
    expect(error?.code).toBe('PT404')
  })

  it('is not callable anonymously', async () => {
    const partner = await newPartner()
    const { error } = await anon.rpc('self_report', { p_partner_id: partner.id })
    expect(error).not.toBeNull()
  })
})

describe('undo_self_report', () => {
  it("removes the owner's own self-report", async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await member.client!.rpc('undo_self_report', { p_redemption_id: id! })

    expect(error).toBeNull()
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it("fails for another member's self-report and leaves it in place", async () => {
    const partner = await newPartner()
    const [owner, other] = await Promise.all([
      newMember({ signedIn: true }),
      newMember({ signedIn: true }),
    ])
    const { data: id } = await owner.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await other.client!.rpc('undo_self_report', { p_redemption_id: id! })

    expect(error?.code).toBe('PT404')
    expect(await redemptionsFor(owner.id)).toHaveLength(1)
  })

  it('fails after 10 minutes', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    await service
      .from('redemptions')
      .update({ created_at: new Date(Date.now() - 11 * 60_000).toISOString() })
      .eq('id', id!)
    const { error } = await member.client!.rpc('undo_self_report', { p_redemption_id: id! })

    expect(error?.code).toBe('PT404')
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })

  it('cannot undo a scan', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    const [scan] = await redemptionsFor(member.id)
    const { error } = await member.client!.rpc('undo_self_report', { p_redemption_id: scan!.id })

    expect(error?.code).toBe('PT404')
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })
})

describe('delete_self_report', () => {
  it("removes the owner's own self-report at any age, bill and all", async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    await member.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: 30 })
    await service
      .from('redemptions')
      .update({ created_at: new Date(Date.now() - 90 * 24 * 60 * 60_000).toISOString() })
      .eq('id', id!)

    const { error } = await member.client!.rpc('delete_self_report', { p_redemption_id: id! })
    expect(error).toBeNull()
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it("fails for another member's self-report and leaves it in place", async () => {
    const partner = await newPartner()
    const [owner, other] = await Promise.all([newMember({ signedIn: true }), newMember({ signedIn: true })])
    const { data: id } = await owner.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await other.client!.rpc('delete_self_report', { p_redemption_id: id! })

    expect(error?.code).toBe('PT404')
    expect(await redemptionsFor(owner.id)).toHaveLength(1)
  })

  it('cannot delete a scan', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    const [scan] = await redemptionsFor(member.id)
    const { error } = await member.client!.rpc('delete_self_report', { p_redemption_id: scan!.id })

    expect(error?.code).toBe('PT404')
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })

  it('is not callable anonymously', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    expect((await anon.rpc('delete_self_report', { p_redemption_id: id! })).error).not.toBeNull()
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })
})

describe('report_bill', () => {
  it("sets the bill on the owner's own redemption", async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await member.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: 42.5 })

    expect(error).toBeNull()
    const [row] = await redemptionsFor(member.id)
    expect(Number(row!.bill_amount)).toBe(42.5)
    expect(row!.bill_reported_at).not.toBeNull()
  })

  it('replaces a bill already set, so the member can correct it', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    await member.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: 42.5 })
    const [first] = await redemptionsFor(member.id)
    const { error } = await member.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: 24.5 })

    expect(error).toBeNull()
    const [row] = await redemptionsFor(member.id)
    expect(Number(row!.bill_amount)).toBe(24.5)
    expect(Date.parse(row!.bill_reported_at!)).toBeGreaterThanOrEqual(Date.parse(first!.bill_reported_at!))
  })

  it('works on a scanned redemption', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    const [scan] = await redemptionsFor(member.id)
    const { error } = await member.client!.rpc('report_bill', { p_redemption_id: scan!.id, p_amount: 18 })
    expect(error).toBeNull()
  })

  it("fails for another member's redemption and changes nothing", async () => {
    const partner = await newPartner()
    const [owner, other] = await Promise.all([
      newMember({ signedIn: true }),
      newMember({ signedIn: true }),
    ])
    const { data: id } = await owner.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await other.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: 10 })

    expect(error?.code).toBe('PT404')
    expect((await redemptionsFor(owner.id))[0]!.bill_amount).toBeNull()
  })

  it('refuses a rejected scan', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true, status: 'inactive' })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    const [rejected] = await redemptionsFor(member.id)
    const { error } = await member.client!.rpc('report_bill', { p_redemption_id: rejected!.id, p_amount: 10 })
    expect(error?.code).toBe('PT404')
  })

  it.each([0, -5, 12.345])('refuses an amount of %s', async (amount) => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })
    const { error } = await member.client!.rpc('report_bill', { p_redemption_id: id!, p_amount: amount })
    expect(error?.code).toBe('PT422')
  })
})
