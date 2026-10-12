/* The card's welcome (fireworks, and a slower first turn), for two moments only:
 *
 *   - The first sight of the card after setup (PRD M1): /setup marks it when complete_setup
 *     succeeds, and the card takes it once. In memory: setup finishing and the card opening
 *     happen in one page load (setup's guard sends them straight to the card), and a
 *     reload later is not a welcome.
 *   - The first sight of it after a renewal: an admin approved it while they were away,
 *     which sets members.renewed_at. The card welcomes each renewal once on this device,
 *     remembering the renewal it last welcomed. */

let pending = false

export function markWelcome(): void {
  pending = true
}

/** True once, on the first call after markWelcome. */
export function takeWelcome(): boolean {
  const was = pending
  pending = false
  return was
}

const RENEWAL_KEY = 'uttsa.welcomedRenewal.'
// A renewal older than this is not news: a member renewed months ago who opens the app on a
// new phone is not welcomed back.
const RENEWAL_FRESH_MS = 14 * 24 * 60 * 60 * 1000

/** True once per renewal on this device: when the member has a recent renewed_at this device
 *  has not welcomed yet. Records it as welcomed. A device that cannot store it (private
 *  mode) shows no renewal welcome rather than one on every visit. */
export function takeRenewalWelcome(
  member: { id: string; renewed_at: string | null },
  storage: Pick<Storage, 'getItem' | 'setItem'> | undefined = globalThis.localStorage,
  now = Date.now(),
): boolean {
  if (!member.renewed_at || !storage) return false
  if (now - Date.parse(member.renewed_at) > RENEWAL_FRESH_MS) return false
  try {
    if (storage.getItem(RENEWAL_KEY + member.id) === member.renewed_at) return false
    storage.setItem(RENEWAL_KEY + member.id, member.renewed_at)
    return true
  } catch {
    return false
  }
}
