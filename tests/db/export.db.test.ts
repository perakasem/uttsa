import { beforeAll, describe, expect, it } from 'vitest'

import { ALL, allLogRows } from '../../src/lib/api/dashboard'
import { parseCsv } from '../../src/lib/csv'
import { logCsv } from '../../src/lib/logExport'
import { supabase } from '../../src/lib/supabase'
import { anon, awayFromBoundary, codeFor, newMember, newPartner, service, uniqueEmail } from './support'

/* BUILD_PLAN gate 6: "The export contains every row, including rejected scans."
 *
 * Runs the app's own export (src/lib/api/dashboard.ts allLogRows, then logCsv) on the
 * app's own client, signed in as an admin, and compares it with the table itself. */

beforeAll(async () => {
  // Sign the app's client in as a fresh admin, without email.
  const email = uniqueEmail('export-admin')
  const created = await service.auth.admin.createUser({ email, email_confirm: true })
  await service.from('admins').insert({ auth_user_id: created.data.user!.id })
  const link = await service.auth.admin.generateLink({ type: 'magiclink', email })
  const { error } = await supabase.auth.verifyOtp({ token_hash: link.data.properties!.hashed_token, type: 'email' })
  if (error) throw error
  return async () => {
    await supabase.auth.signOut()
  }
})

describe('redemption export', () => {
  it('has one line per redemption in the log, rejections included', async () => {
    const partner = await newPartner()
    const member = await newMember()
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(member), p_partner_token: partner.token })
    await anon.rpc('verify_scan', { p_code: 'v1.M-ZZZZZ.0000000000000000', p_partner_token: partner.token })

    const rows = await allLogRows(ALL)
    const { count } = await service.from('redemptions').select('*', { count: 'exact', head: true })
    expect(rows.length).toBe(count)

    const lines = parseCsv(logCsv(rows))
    expect(lines).toHaveLength(rows.length + 1)
    const { data: mine } = await service.from('redemptions').select('id, result').eq('partner_id', partner.id)
    for (const r of mine!) {
      const line = lines.find((l) => l[10] === r.id)
      expect(line?.[6]).toBe(r.result === 'valid' ? 'Valid' : 'Unrecognised')
    }
  })

  it('pages past PostgREST’s 1,000-row limit without losing or repeating a row', async () => {
    const partner = await newPartner()
    const member = await newMember()
    const many = Array.from({ length: 1005 }, (_, i) => ({
      member_id: member.id,
      partner_id: partner.id,
      method: 'self_reported' as const,
      result: 'valid' as const,
      // Some share a timestamp, so the id tiebreak in the ordering is what keeps pages
      // stable.
      created_at: new Date(Date.UTC(2026, 0, 1, 0, 0, Math.floor(i / 3))).toISOString(),
    }))
    const { error } = await service.from('redemptions').insert(many)
    expect(error).toBeNull()

    const rows = await allLogRows({ ...ALL, partnerId: partner.id })
    expect(rows).toHaveLength(1005)
    expect(new Set(rows.map((r) => r.id)).size).toBe(1005)
  })
})
