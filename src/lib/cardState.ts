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
