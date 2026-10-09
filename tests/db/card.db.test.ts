import { describe, expect, it } from 'vitest'

import { codeAt, secretFromBytea } from '../../src/lib/code'
import { qrSymbol } from '../../src/lib/qr'
import { anon, awayFromBoundary, newMember, newPartner, redemptionsFor } from './support'

/* BUILD_PLAN gate 3: "Pasting the QR's text into a verify_scan call returns valid."
 *
 * Builds the code the way the card does: the member's own session reads the secret through
 * RLS (src/lib/api/card.ts loadSecret), PostgREST's bytea text is decoded, and codeAt
 * signs the current window. Nothing comes from the service role, so a grant or encoding
 * mismatch on the member's side fails here rather than at the till. */
describe('the card code', () => {
  it('is accepted by verify_scan as valid', async () => {
    const partner = await newPartner()
    const member = await newMember({ signedIn: true })

    const { data, error } = await member
      .client!.from('member_secrets')
      .select('secret')
      .eq('member_id', member.id)
      .single()
    expect(error).toBeNull()
    const secret = secretFromBytea(data!.secret as unknown as string)

    await awayFromBoundary()
    const code = await codeAt(secret, member.code, Date.now())
    expect(qrSymbol(code).size).toBeGreaterThan(0)

    const verdict = await anon.rpc('verify_scan', { p_code: code, p_partner_token: partner.token })
    expect(verdict.error).toBeNull()
    expect(verdict.data).toMatchObject({ result: 'valid', member_name: member.name, repeat: false })
    expect(await redemptionsFor(member.id)).toHaveLength(1)
  })
})
