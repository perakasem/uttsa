import type { Member } from './api/auth'

/* Which card a member sees (M2). The server makes the same call on every scan
 * (`private.member_is_current`); this only decides whether to show a code at all, so a
 * lapsed member is told so on their own phone rather than at the till. */

export type CardState =
  | { kind: 'active' }
  /** Deactivated by an admin (A4). */
  | { kind: 'inactive' }
  /** Past `expires_at`. The status may still say active. */
  | { kind: 'lapsed'; expiresAt: string }

export function cardState(member: Pick<Member, 'status' | 'expires_at'>, epochMs: number): CardState {
  if (member.expires_at && Date.parse(member.expires_at) <= epochMs) {
    return { kind: 'lapsed', expiresAt: member.expires_at }
  }
  return member.status === 'active' ? { kind: 'active' } : { kind: 'inactive' }
}

/* What someone whose card is not active can do about it, matching the server's renewal rule
 * (request_membership): an expired membership can be renewed by asking at /join; one an
 * admin deactivated (expired or not) cannot, and they contact an organiser. Null while the
 * card is active. */
export type Remedy = 'renew' | 'contact'

export function remedyFor(member: Pick<Member, 'status' | 'expires_at'>, epochMs: number): Remedy | null {
  if (cardState(member, epochMs).kind === 'active') return null
  return member.status === 'active' ? 'renew' : 'contact'
}
