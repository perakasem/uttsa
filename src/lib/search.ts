import type { RosterMember } from './api/members'
import type { PartnerReward } from './api/rewards'
import { institutionLabel } from './institutions'

/* Partner search, shared by /rewards and the Redeem picker. Case- and accent-insensitive,
 * every word must appear somewhere in the partner's name, category, reward title or terms:
 * "noodle 10" finds a noodle bar's 10% offer. */
export function matchesPartner(reward: PartnerReward, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const text = fold([reward.name, reward.category, reward.title, ...reward.terms].join(' '))
  return words.every((word) => text.includes(word))
}

/* Roster search on /admin/members, the same way: every word somewhere in the member's name,
 * preferred name, email, member ID, institution or major. "M-4F7 utm" finds them by ID and
 * campus; "chen bio" by name and major. */
export function matchesMember(member: RosterMember, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const text = fold(
    [
      member.full_name,
      member.preferred_name,
      member.email,
      member.member_code,
      member.institution && institutionLabel(member.institution, member.institution_other),
      member.major,
    ]
      .filter(Boolean)
      .join(' '),
  )
  return words.every((word) => text.includes(word))
}

function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}
