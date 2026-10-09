import type { Tier } from '../offer'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* `/rewards` (M3). RLS already limits a member to active rewards at active partners. */

export type PartnerReward = {
  partnerId: string
  name: string
  category: string | null
  title: string
  terms: string[]
  tiers: Tier[]
}

export async function listRewards(): Promise<PartnerReward[]> {
  // `rewards!inner`: a partner with no live reward has nothing to offer, so it is left off.
  const { data, error } = await supabase
    .from('partners')
    .select('id, name, category, rewards!inner(title, terms, active, reward_tiers(min_spend, discount_percent))')
    .eq('active', true)
    .eq('rewards.active', true)
    .order('name')
  if (error) throw new ApiError(error.message, error.code)

  return data.flatMap((partner) =>
    partner.rewards.map((reward) => ({
      partnerId: partner.id,
      name: partner.name,
      category: partner.category,
      title: reward.title,
      terms: reward.terms,
      tiers: reward.reward_tiers,
    })),
  )
}
