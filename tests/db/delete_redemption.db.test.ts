import { describe, expect, it } from 'vitest'

import { anon, awayFromBoundary, codeFor, newAdmin, newMember, newPartner, redemptionsFor } from './support'

/* delete_redemption: an admin removes one entry from the log. Clients still have no write
 * on redemptions themselves (rls.db.test.ts); this is the one act admins get. */

describe('delete_redemption', () => {
  it('lets an admin delete any entry, a scan included', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const member = await newMember()
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    const [scan] = await redemptionsFor(member.id)

    const { error } = await admin.rpc('delete_redemption', { p_redemption_id: scan!.id })
    expect(error).toBeNull()
    expect(await redemptionsFor(member.id)).toHaveLength(0)
  })

  it('raises PT404 for an entry that does not exist', async () => {
    const admin = await newAdmin()
    const { error } = await admin.rpc('delete_redemption', { p_redemption_id: '00000000-0000-4000-8000-000000000000' })
    expect(error?.code).toBe('PT404')
  })

  it('refuses members, even on their own entries, and anonymous callers', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })
    const { data: id } = await member.client!.rpc('self_report', { p_partner_id: partner.id })

    expect((await member.client!.rpc('delete_redemption', { p_redemption_id: id! })).error?.code).toBe('PT403')
    expect((await anon.rpc('delete_redemption', { p_redemption_id: id! })).error).not.toBeNull()
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })
})
