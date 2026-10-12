import type { Tier } from '../offer'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* The member's own redemptions: history (M4), self-report and undo (M6), the bill (L4),
 * and the live prompt. Reads go through RLS; every write is a database function (CLAUDE.md
 * hard rule 2). */

export type Redemption = {
  id: string
  createdAt: string
  method: 'scan' | 'manual' | 'self_reported'
  billAmount: number | null
  partnerId: string
  partnerName: string
  rewardTitle: string | null
  tiers: Tier[]
}

const COLUMNS =
  'id, created_at, method, bill_amount, partner_id, partners(name), rewards(title, reward_tiers(min_spend, discount_percent))'

type Row = {
  id: string
  created_at: string
  method: Redemption['method']
  bill_amount: number | null
  partner_id: string
  partners: { name: string } | null
  rewards: { title: string; reward_tiers: Tier[] } | null
}

function fromRow(row: Row): Redemption {
  return {
    id: row.id,
    createdAt: row.created_at,
    method: row.method,
    billAmount: row.bill_amount,
    partnerId: row.partner_id,
    partnerName: row.partners?.name ?? 'Partner',
    rewardTitle: row.rewards?.title ?? null,
    tiers: row.rewards?.reward_tiers ?? [],
  }
}

/* Valid redemptions only. Rejected scans are the admins' fraud signal, not something the
 * member redeemed. Filtered by member, not left to RLS: an admin who is also a member
 * reads every row. */
export async function listHistory(memberId: string): Promise<Redemption[]> {
  const { data, error } = await supabase
    .from('redemptions')
    .select(COLUMNS)
    .eq('member_id', memberId)
    .eq('result', 'valid')
    .order('created_at', { ascending: false })
  if (error) throw new ApiError(error.message, error.code)
  return (data as Row[]).map(fromRow)
}

export async function getRedemption(id: string): Promise<Redemption | null> {
  const { data, error } = await supabase.from('redemptions').select(COLUMNS).eq('id', id).eq('result', 'valid').maybeSingle()
  if (error) throw new ApiError(error.message, error.code)
  return data ? fromRow(data as Row) : null
}

export async function selfReport(partnerId: string): Promise<string> {
  const { data, error } = await supabase.rpc('self_report', { p_partner_id: partnerId })
  if (error) throw new ApiError(error.message, error.code)
  return data
}

export async function undoSelfReport(id: string): Promise<void> {
  const { error } = await supabase.rpc('undo_self_report', { p_redemption_id: id })
  if (error) throw new ApiError(error.message, error.code)
}

/* delete_self_report: the member takes back one of their own self-reports, at any age.
 * Scans and manual lookups are refused. */
export async function deleteSelfReport(id: string): Promise<void> {
  const { error } = await supabase.rpc('delete_self_report', { p_redemption_id: id })
  if (error) throw new ApiError(error.message, error.code)
}

/* `amount` is parseAmount's canonical text, e.g. "36.80". A two-decimal value under 10^8
 * survives Number() and JSON exactly, so the server's numeric(10,2) gets the typed value. */
export async function reportBill(id: string, amount: string): Promise<void> {
  const { error } = await supabase.rpc('report_bill', { p_redemption_id: id, p_amount: Number(amount) })
  if (error) throw new ApiError(error.message, error.code)
}

/* Calls back with the id of each new valid scan or manual lookup for this member, the
 * moment it is logged at the till (ARCHITECTURE "Live prompt"). Realtime applies RLS, so
 * only the member's own rows arrive. Self-reports are left out: the member is already on
 * the bill screen for those. Returns an unsubscribe function. */
export function onTillRedemption(memberId: string, onRedemption: (id: string) => void): () => void {
  const channel = supabase
    .channel(`redemptions:${memberId}`)
    .on(
      'postgres_changes',
      { event: 'INSERT', schema: 'public', table: 'redemptions', filter: `member_id=eq.${memberId}` },
      (payload) => {
        const row = payload.new as { id: string; method: string; result: string }
        if (row.result === 'valid' && (row.method === 'scan' || row.method === 'manual')) onRedemption(row.id)
      },
    )
    .subscribe()
  return () => void supabase.removeChannel(channel)
}
