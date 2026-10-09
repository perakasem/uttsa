import { secretFromBytea } from '../code'
import { supabase } from '../supabase'
import { ApiError } from './auth'

/* The member's own secret, for computing the card code (ARCHITECTURE "Front end": fetch
 * once after sign-in and keep it on the device). It is never sent anywhere: the code is
 * computed here and only the code leaves the phone, as a QR.
 *
 * Kept per member, so a shared device never shows one member's code under another's
 * session, and cleared on sign-out. */

const PREFIX = 'uttsa.secret.'

export async function loadSecret(memberId: string): Promise<Uint8Array> {
  const stored = read(memberId)
  if (stored) return stored

  // Filtered by member, not left to RLS alone, for the same reason as fetchOwnMember.
  const { data, error } = await supabase.from('member_secrets').select('secret').eq('member_id', memberId).single()
  if (error) throw new ApiError(error.message, error.code)
  const hex = data.secret as unknown as string
  try {
    localStorage.setItem(PREFIX + memberId, hex)
  } catch {
    // Storage full or blocked (private mode): the card still works for this session.
  }
  return secretFromBytea(hex)
}

/* An inactive card shows no code, so it keeps no secret either. */
export function forgetSecret(memberId: string): void {
  try {
    localStorage.removeItem(PREFIX + memberId)
  } catch {
    // nothing stored
  }
}

export function forgetAllSecrets(): void {
  try {
    for (const key of Object.keys(localStorage)) if (key.startsWith(PREFIX)) localStorage.removeItem(key)
  } catch {
    // nothing stored
  }
}

function read(memberId: string): Uint8Array | null {
  try {
    const hex = localStorage.getItem(PREFIX + memberId)
    return hex ? secretFromBytea(hex) : null
  } catch {
    return null
  }
}
