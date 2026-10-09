/* The rotating card code (ARCHITECTURE "Rotating code"). The only place the client builds
 * or reads one.
 *
 *   v1.<member_code>.<sig>
 *   sig = first 16 hex chars of HMAC-SHA256(secret, member_code + ":" + window)
 *   window = floor(unix_seconds / 30)
 *
 * The server recomputes `sig` in `public.sign_code` (pgcrypto) and accepts windows w-1, w
 * and w+1. Both sides must build the message byte-for-byte identically, so both are tested
 * against the same vectors in tests/vectors/code.json, which neither implementation
 * generated.
 *
 * Cut line: if rotation fails by gate 3, drop the window from the message. The payload
 * format does not change, so only `messageFor` and its SQL twin move. */

export const CODE_VERSION = 'v1'
export const WINDOW_SECONDS = 30
const SIG_HEX_LENGTH = 16

export type ParsedCode = { memberCode: string; sig: string }

export function windowAt(epochMs: number): number {
  return Math.floor(epochMs / 1000 / WINDOW_SECONDS)
}

/* Milliseconds until the next window boundary — the card's timer sleeps exactly this
 * long, so the QR changes on the boundary rather than up to a tick late. */
export function msUntilNextWindow(epochMs: number): number {
  const windowMs = WINDOW_SECONDS * 1000
  return windowMs - (epochMs % windowMs)
}

/* Calls `onWindow` at every window boundary from now on, with the instant it ran. Returns
 * a stop function. A timer that fires a millisecond early (browsers allow it) would land
 * in the old window and the QR would sit a whole window stale, so it re-arms instead of
 * calling back until the clock has crossed. */
export function onEachWindow(onWindow: (epochMs: number) => void, now: () => number = Date.now): () => void {
  let last = windowAt(now())
  let timer: ReturnType<typeof setTimeout>
  const arm = () => {
    timer = setTimeout(() => {
      const at = now()
      if (windowAt(at) !== last) {
        last = windowAt(at)
        onWindow(at)
      }
      arm()
    }, msUntilNextWindow(now()))
  }
  arm()
  return () => clearTimeout(timer)
}

export function messageFor(memberCode: string, window: number): string {
  // `${window}` is plain decimal with no padding or exponent for any safe integer, which is
  // what Postgres's bigint::text produces. Vector 6 holds a window past 2^32 to keep it so.
  return `${memberCode}:${window}`
}

export async function sign(secret: Uint8Array, memberCode: string, window: number): Promise<string> {
  const key = await crypto.subtle.importKey(
    'raw',
    secret as Uint8Array<ArrayBuffer>,
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  )
  const mac = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(messageFor(memberCode, window)))
  return toHex(new Uint8Array(mac)).slice(0, SIG_HEX_LENGTH)
}

export function formatCode(memberCode: string, sig: string): string {
  return `${CODE_VERSION}.${memberCode}.${sig}`
}

export async function codeAt(secret: Uint8Array, memberCode: string, epochMs: number): Promise<string> {
  return formatCode(memberCode, await sign(secret, memberCode, windowAt(epochMs)))
}

/* Mirrors the server's parse. Returns null for anything the server would call
 * `unrecognised` on shape alone. */
export function parseCode(text: string): ParsedCode | null {
  const parts = text.trim().split('.')
  if (parts.length !== 3) return null
  const [version, memberCode, sig] = parts as [string, string, string]
  if (version !== CODE_VERSION) return null
  if (!/^M-[0-9A-Z]{5}$/.test(memberCode)) return null
  if (!new RegExp(`^[0-9a-f]{${SIG_HEX_LENGTH}}$`).test(sig)) return null
  return { memberCode, sig }
}

/* PostgREST returns a bytea column as a `\x`-prefixed hex string. */
export function secretFromBytea(value: string): Uint8Array {
  const hex = value.startsWith('\\x') ? value.slice(2) : value
  if (hex.length === 0 || hex.length % 2 !== 0 || !/^[0-9a-fA-F]+$/.test(hex)) {
    throw new Error('member secret is not a hex-encoded bytea')
  }
  const bytes = new Uint8Array(hex.length / 2)
  for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16)
  return bytes
}

function toHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}
