import type { Database } from '../database.types'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* Admin: the Overview (A5, L1) and the redemption log with its CSV export (L2). Counts
 * come from the views, so the dashboard and any later report count the same way
 * (20261009180000_dashboard_views.sql). */

export type PartnerSummary = Database['public']['Views']['v_partner_summary']['Row']
export type WeekRow = Database['public']['Views']['v_weekly']['Row']

function fail(error: { message: string; code?: string }): never {
  throw new ApiError(error.message, error.code)
}

/* One row per partner, plus the totals row (partner_id null). */
export async function partnerSummary(): Promise<{ partners: PartnerSummary[]; totals: PartnerSummary | null }> {
  const { data, error } = await supabase.from('v_partner_summary').select('*').order('partner_name')
  if (error) fail(error)
  return {
    partners: data.filter((r) => r.partner_id !== null),
    totals: data.find((r) => r.partner_id === null) ?? null,
  }
}

export async function weekly(fromWeek: string): Promise<WeekRow[]> {
  const { data, error } = await supabase.from('v_weekly').select('*').gte('week_start', fromWeek)
  if (error) fail(error)
  return data
}

export type LogFilters = {
  /** ISO instant; null for all time. */
  since: string | null
  partnerId: string | null
  result: 'valid' | 'rejected' | null
  method: 'scan' | 'manual' | 'self_reported' | null
}

export const ALL: LogFilters = { since: null, partnerId: null, result: null, method: null }

export type LogRow = {
  id: string
  createdAt: string
  memberName: string | null
  memberCode: string | null
  partnerName: string
  rewardTitle: string | null
  linkFingerprint: string | null
  method: Database['public']['Enums']['redemption_method']
  result: Database['public']['Enums']['redemption_result']
  billAmount: number | null
  billReportedAt: string | null
}

const LOG_COLUMNS =
  'id, created_at, method, result, bill_amount, bill_reported_at, link_fingerprint, members(full_name, member_code), partners(name), rewards(title)'

/* PostgREST returns at most this many rows a request (supabase/config.toml max_rows). */
const PAGE = 1000

function query(filters: LogFilters, count: boolean) {
  let q = supabase
    .from('redemptions')
    .select(LOG_COLUMNS, count ? { count: 'exact' } : undefined)
    .order('created_at', { ascending: false })
    .order('id')
  if (filters.since) q = q.gte('created_at', filters.since)
  if (filters.partnerId) q = q.eq('partner_id', filters.partnerId)
  if (filters.result === 'valid') q = q.eq('result', 'valid')
  if (filters.result === 'rejected') q = q.neq('result', 'valid')
  if (filters.method) q = q.eq('method', filters.method)
  return q
}

type Raw = {
  id: string
  created_at: string
  method: LogRow['method']
  result: LogRow['result']
  bill_amount: number | null
  bill_reported_at: string | null
  link_fingerprint: string | null
  members: { full_name: string; member_code: string } | null
  partners: { name: string } | null
  rewards: { title: string } | null
}

function fromRaw(r: Raw): LogRow {
  return {
    id: r.id,
    createdAt: r.created_at,
    memberName: r.members?.full_name ?? null,
    memberCode: r.members?.member_code ?? null,
    partnerName: r.partners?.name ?? '',
    rewardTitle: r.rewards?.title ?? null,
    linkFingerprint: r.link_fingerprint,
    method: r.method,
    result: r.result,
    billAmount: r.bill_amount,
    billReportedAt: r.bill_reported_at,
  }
}

export async function logPage(filters: LogFilters, offset: number, limit: number): Promise<{ rows: LogRow[]; total: number }> {
  const { data, error, count } = await query(filters, true).range(offset, offset + limit - 1)
  if (error) fail(error)
  return { rows: (data as unknown as Raw[]).map(fromRaw), total: count ?? 0 }
}

/* Every matching row, a page at a time. Ordered by time then id, so paging is stable
 * while scans keep arriving: a new row lands at the front, and at worst repeats one row
 * at a page boundary, which is dropped by id. */
export async function allLogRows(filters: LogFilters): Promise<LogRow[]> {
  const rows: LogRow[] = []
  const seen = new Set<string>()
  for (let offset = 0; ; offset += PAGE) {
    const { data, error } = await query(filters, false).range(offset, offset + PAGE - 1)
    if (error) fail(error)
    for (const r of data as unknown as Raw[]) {
      if (!seen.has(r.id)) {
        seen.add(r.id)
        rows.push(fromRaw(r))
      }
    }
    if (data.length < PAGE) return rows
  }
}

export async function partnerNames(): Promise<{ id: string; name: string }[]> {
  const { data, error } = await supabase.from('partners').select('id, name').order('name')
  if (error) fail(error)
  return data
}

/* delete_redemption: one entry out of the log, for good (counts, export and the member's
 * history with it). Admins only; no client writes redemptions any other way. */
export async function deleteRedemption(id: string): Promise<void> {
  const { error } = await supabase.rpc('delete_redemption', { p_redemption_id: id })
  if (error) throw new ApiError(error.message, error.code)
}
