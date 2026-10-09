import { describe, expect, it } from 'vitest'

import { anon, awayFromBoundary, codeFor, newAdmin, newMember, newPartner, service } from './support'

/* Gate 6: v_partner_summary and v_weekly. Each test makes its own partner and reads only
 * its row: the local database is shared and never reset between runs. */

async function scan(member: Awaited<ReturnType<typeof newMember>>, token: string, code?: string) {
  const { error } = await anon.rpc('verify_scan', { p_code: code ?? (await codeFor(member)), p_partner_token: token })
  if (error) throw error
}

/* A partner with one of everything: 2 valid scans (two members), 1 manual, 2 self-reports
 * (one with a bill), and one rejection of each kind. */
async function busyPartner() {
  const partner = await newPartner()
  const [a, b, c] = await Promise.all([
    newMember({ signedIn: true }),
    newMember(),
    newMember({ signedIn: true }),
  ])
  const inactive = await newMember({ status: 'inactive' })
  await awayFromBoundary()
  await scan(a, partner.token)
  await scan(b, partner.token)
  await scan(a, partner.token) // repeat inside a minute: flagged, no row
  await scan(inactive, partner.token)
  await scan(b, partner.token, await codeFor(b, Math.floor(Date.now() / 30_000) - 10)) // expired
  await scan(b, partner.token, 'v1.M-ZZZZZ.0000000000000000') // unrecognised
  await anon.rpc('lookup_member', { p_member_code: c.code, p_partner_token: partner.token })
  const { data: first } = await a.client!.rpc('self_report', { p_partner_id: partner.id })
  await c.client!.rpc('self_report', { p_partner_id: partner.id })
  await a.client!.rpc('report_bill', { p_redemption_id: first!, p_amount: 36.8 })
  return { partner, a }
}

describe('v_partner_summary', () => {
  it('counts each method and each rejection separately', async () => {
    const admin = await newAdmin()
    const { partner } = await busyPartner()

    const { data, error } = await admin.from('v_partner_summary').select('*').eq('partner_id', partner.id).single()
    expect(error).toBeNull()
    expect(data).toMatchObject({
      reward_title: partner.rewardTitle,
      scanned: 2,
      manual: 1,
      self_reported: 2,
      members: 3,
      bills_reported: 1,
      mean_bill: 36.8,
      rejected: 3,
      rejected_expired: 1,
      rejected_inactive: 1,
      rejected_unrecognised: 1,
      attempts: 6,
    })
  })

  it('has a totals row covering every partner', async () => {
    const admin = await newAdmin()
    const { partner } = await busyPartner()
    const { data } = await admin.from('v_partner_summary').select('*')
    const totals = data!.filter((r) => r.partner_id === null)
    const mine = data!.find((r) => r.partner_id === partner.id)!
    expect(totals).toHaveLength(1)
    const sum = (key: 'scanned' | 'manual' | 'self_reported' | 'rejected') =>
      data!.filter((r) => r.partner_id !== null).reduce((n, r) => n + (r[key] ?? 0), 0)
    for (const key of ['scanned', 'manual', 'self_reported', 'rejected'] as const) {
      expect(totals[0]![key]).toBe(sum(key))
      expect(totals[0]![key]).toBeGreaterThanOrEqual(mine[key]!)
    }
  })

  it('shows a member only their own redemptions, and anonymous callers nothing', async () => {
    const { partner, a } = await busyPartner()
    const { data } = await a.client!.from('v_partner_summary').select('*').eq('partner_id', partner.id)
    // Member a: one valid scan and one self-report here, nothing of anyone else's.
    expect(data).toEqual([expect.objectContaining({ scanned: 1, manual: 0, self_reported: 1, members: 1, rejected: 0 })])

    const denied = await anon.from('v_partner_summary').select('*').limit(1)
    expect(denied.error?.code).toBe('42501')
    expect((await anon.from('v_weekly').select('*').limit(1)).error?.code).toBe('42501')
  })
})

describe('v_weekly', () => {
  it('counts valid redemptions by method in the Toronto week they happened', async () => {
    const admin = await newAdmin()
    const { partner } = await busyPartner()
    const { data } = await admin.from('v_weekly').select('*').eq('partner_id', partner.id)
    expect(data).toHaveLength(1)
    expect(data![0]).toMatchObject({ scanned: 2, manual: 1, self_reported: 2 })

    const torontoToday = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Toronto' }).format(new Date())
    const weekStart = new Date(`${data![0]!.week_start}T00:00:00Z`)
    expect(weekStart.getUTCDay()).toBe(1) // Monday
    const days = (Date.parse(`${torontoToday}T00:00:00Z`) - weekStart.getTime()) / 86_400_000
    expect(days).toBeGreaterThanOrEqual(0)
    expect(days).toBeLessThan(7)
  })

  it('puts a Sunday-night redemption in that week, not the next', async () => {
    const partner = await newPartner()
    const member = await newMember()
    // 2026-10-04 is a Sunday. 23:30 in Toronto is 03:30 UTC on Monday.
    await service.from('redemptions').insert({
      member_id: member.id,
      partner_id: partner.id,
      method: 'self_reported',
      result: 'valid',
      created_at: '2026-10-05T03:30:00Z',
    })
    const admin = await newAdmin()
    const { data } = await admin.from('v_weekly').select('week_start').eq('partner_id', partner.id)
    expect(data).toEqual([{ week_start: '2026-09-28' }])
  })
})
