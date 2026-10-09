import { describe, expect, it } from 'vitest'

import { toCsv } from '../../src/lib/csv'
import { parseMemberImport } from '../../src/lib/memberImport'
import { anonKeyForTests, emailsTo, functionsUrl, newAdmin, service, uniqueEmail } from './support'

/* BUILD_PLAN gate 6: "A 10-row CSV import creates 10 invited members and sends 10 emails."
 *
 * The file goes through the app's own parser (src/lib/memberImport.ts) and each ready row
 * through invite-member with the body src/lib/api/members.ts inviteMember sends: the
 * same path as the Import CSV preview's Send. */

describe('member CSV import', () => {
  it('a 10-row file makes 10 invited members and 10 emails', async () => {
    const admin = await newAdmin()
    const { data: session } = await admin.auth.getSession()
    const token = session.session!.access_token

    const emails = Array.from({ length: 10 }, (_, i) => uniqueEmail(`import-${i}`))
    const csv = toCsv([
      ['name', 'email', 'valid_to'],
      ...emails.map((email, i) => [`Imported ${i}`, email.toUpperCase(), i % 2 ? '2027-04-30' : '']),
    ])

    const parsed = parseMemberImport(csv, new Set())
    expect(parsed.ok).toBe(true)
    if (!parsed.ok) return
    expect(parsed.rows.filter((r) => r.problem === null)).toHaveLength(10)

    for (const row of parsed.rows) {
      const res = await fetch(`${functionsUrl}/invite-member`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          apikey: anonKeyForTests,
          Origin: 'http://127.0.0.1:3000',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ full_name: row.name, email: row.email, expires_at: row.expiresAt }),
      })
      expect(res.status).toBe(201)
    }

    const { data: members } = await service
      .from('members')
      .select('email, status, expires_at')
      .in('email', emails)
    expect(members).toHaveLength(10)
    expect(members!.every((m) => m.status === 'invited')).toBe(true)
    expect(members!.filter((m) => m.expires_at !== null)).toHaveLength(5)

    for (const email of emails) expect(await emailsTo(email)).toHaveLength(1)
  })
})
