import type { Database } from '../database.types'
import { supabase } from '../supabase'

/* The partner scanner (P1-P5). Partners are not auth users (CLAUDE.md hard rule 3): every
 * call carries the link token, and the server decides. The token arrives in the URL
 * fragment, so it never reaches a server log, and is kept in localStorage so the till
 * reopens straight to the camera (PRD "Friction budget"). */

const TOKEN_KEY = 'uttsa.scanner.token'

export type Verdict = Database['public']['CompositeTypes']['scan_verdict']

/* Takes a token from the fragment if there is one, stores it, and strips it from the
 * address bar (and so from history and screenshots). Returns the stored token. */
export function captureToken(): string | null {
  const fromUrl = window.location.hash.slice(1)
  if (fromUrl) {
    try {
      localStorage.setItem(TOKEN_KEY, fromUrl)
    } catch {
      // Storage blocked: works for this visit only.
    }
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    return fromUrl
  }
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

/* A revoked or replaced link is dead for good: forget it, so a reload shows "ask for a new
 * link" rather than trying it again. */
export function forgetToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY)
  } catch {
    // nothing stored
  }
}

export type PartnerCheck = { kind: 'ok'; name: string } | { kind: 'revoked' } | { kind: 'offline' }

export async function scannerPartner(token: string): Promise<PartnerCheck> {
  const { data, error } = await supabase.rpc('scanner_partner', { p_partner_token: token })
  if (error?.code === 'PT401') return { kind: 'revoked' }
  if (error || !data) return { kind: 'offline' }
  return { kind: 'ok', name: data }
}

export type CheckOutcome =
  | { kind: 'verdict'; verdict: Verdict; at: Date }
  | { kind: 'revoked' }
  | { kind: 'rate-limited' }
  | { kind: 'failed' }

export async function verifyScan(code: string, token: string): Promise<CheckOutcome> {
  return outcome(await supabase.rpc('verify_scan', { p_code: code, p_partner_token: token }))
}

export async function lookupMember(memberCode: string, token: string): Promise<CheckOutcome> {
  return outcome(await supabase.rpc('lookup_member', { p_member_code: memberCode, p_partner_token: token }))
}

function outcome({ data, error }: { data: Verdict | null; error: { code?: string } | null }): CheckOutcome {
  if (error?.code === 'PT401') return { kind: 'revoked' }
  if (error?.code === 'PT429') return { kind: 'rate-limited' }
  if (error || !data) return { kind: 'failed' }
  return { kind: 'verdict', verdict: data, at: new Date() }
}
