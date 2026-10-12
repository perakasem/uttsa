import type { Tier } from '../offer'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* Admin: partners, their rewards (A2) and scanner links (A3). */

export type AdminPartner = {
  id: string
  name: string
  category: string | null
  /** False when deactivated: off /rewards, and its scanner link no longer verifies. */
  active: boolean
  /** First 12 hex of the live link's hash; null when there is no live link. */
  linkFingerprint: string | null
  /** The live reward. Null when the partner has none (Reward type: None). */
  reward: { title: string; terms: string[]; tiers: Tier[] } | null
  /** Last scan or lookup through the live link. */
  lastScanAt: string | null
}

export async function listPartners(): Promise<AdminPartner[]> {
  const { data, error } = await supabase
    .from('partners')
    .select('id, name, category, active, link_fingerprint, rewards(title, terms, active, reward_tiers(min_spend, discount_percent))')
    // Active first, then by name: deactivated partners stay listed, so they can come back.
    .order('active', { ascending: false })
    .order('name')
  if (error) throw new ApiError(error.message, error.code)

  // One small query per link: a handful of partners, and only the newest row each.
  const lastScans = await Promise.all(data.map((p) => (p.link_fingerprint ? lastScanAt(p.link_fingerprint) : null)))

  return data.map((p, i) => {
    const live = p.rewards.find((r) => r.active)
    return {
      id: p.id,
      name: p.name,
      category: p.category,
      active: p.active,
      linkFingerprint: p.link_fingerprint,
      reward: live ? { title: live.title, terms: live.terms, tiers: live.reward_tiers } : null,
      lastScanAt: lastScans[i] ?? null,
    }
  })
}

async function lastScanAt(fingerprint: string): Promise<string | null> {
  const { data, error } = await supabase
    .from('redemptions')
    .select('created_at')
    .eq('link_fingerprint', fingerprint)
    .order('created_at', { ascending: false })
    .limit(1)
    .maybeSingle()
  if (error) throw new ApiError(error.message, error.code)
  return data?.created_at ?? null
}

export type PartnerInput = {
  id: string | null
  name: string
  category: string
  title: string
  terms: string[]
  tiers: Tier[]
}

/* Partner, reward and tiers in one transaction (save_partner). A changed reward is retired
 * and replaced, never edited, so past redemptions keep theirs. */
export async function savePartner(input: PartnerInput): Promise<string> {
  const { data, error } = await supabase.rpc('save_partner', {
    p_partner_id: input.id as string,
    p_name: input.name,
    p_category: input.category,
    p_title: input.title,
    p_terms: input.terms,
    p_tiers: input.tiers,
  })
  if (error) throw new ApiError(error.message, error.code)
  return data
}

/* Returns the raw token. It exists only here and in the link handed to the partner: the
 * database keeps its hash, so the link cannot be shown again later. */
export async function createPartnerLink(partnerId: string): Promise<string> {
  const { data, error } = await supabase.rpc('create_partner_link', { p_partner_id: partnerId })
  if (error) throw new ApiError(error.message, error.code)
  return data
}

export async function revokePartnerLink(partnerId: string): Promise<void> {
  const { error } = await supabase.rpc('revoke_partner_link', { p_partner_id: partnerId })
  if (error) throw new ApiError(error.message, error.code)
}

export function scannerUrl(token: string): string {
  return new URL(`/scan#${token}`, window.location.origin).toString()
}

/* Deactivate (off /rewards, scanner link stops verifying) or bring back. A plain update:
 * admins hold update on `active` under partners_update_admin. */
export async function setPartnerActive(id: string, active: boolean): Promise<void> {
  const { error } = await supabase.from('partners').update({ active }).eq('id', id)
  if (error) throw new ApiError(error.message, error.code)
}

/* delete_partner: gone if nobody redeemed there; otherwise kept and deactivated, so the
 * redemption log still names it. */
export async function deletePartner(id: string): Promise<'deleted' | 'deactivated'> {
  const { data, error } = await supabase.rpc('delete_partner', { p_partner_id: id })
  if (error) throw new ApiError(error.message, error.code)
  if (data !== 'deleted' && data !== 'deactivated') throw new ApiError(`unexpected result: ${data}`)
  return data
}
