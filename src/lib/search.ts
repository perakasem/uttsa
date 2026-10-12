import type { PartnerReward } from './api/rewards'

/* Partner search, shared by /rewards and the Redeem picker. Case- and accent-insensitive,
 * every word must appear somewhere in the partner's name, category, reward title or terms:
 * "noodle 10" finds a noodle bar's 10% offer. */
export function matchesPartner(reward: PartnerReward, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const text = fold([reward.name, reward.category, reward.title, ...reward.terms].join(' '))
  return words.every((word) => text.includes(word))
}

function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}
