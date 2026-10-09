/* "Valid to" is a calendar date on the admin screens and an instant in the database.
 *
 * `members.expires_at` is the first instant the member is no longer current, so "valid to
 * 30 Apr 2027" is stored as 1 May 2027 00:00 in Toronto. Toronto, not the admin's browser
 * zone: the roster is UTTSA's, and an admin abroad must not shorten anyone's term by a day.
 * DST is handled by asking Intl for Toronto's offset at the instant itself. */

export const ROSTER_TIME_ZONE = 'America/Toronto'

const DATE = /^(\d{4})-(\d{2})-(\d{2})$/

/** 'YYYY-MM-DD' (an <input type="date"> value) -> ISO instant, or null for no end date. */
export function expiresAtFromValidTo(validTo: string): string | null {
  if (validTo === '') return null
  const match = DATE.exec(validTo)
  if (!match) throw new Error(`not a date: ${validTo}`)
  const [, y, m, d] = match.map(Number) as [number, number, number, number]
  // Midnight starting the day after, as if it were UTC, then shifted by Toronto's offset
  // at that instant. Twice: the first guess may sit on the wrong side of a DST change.
  const wallClock = Date.UTC(y, m - 1, d + 1)
  let instant = wallClock - offsetMs(wallClock)
  instant = wallClock - offsetMs(instant)
  return new Date(instant).toISOString()
}

/** ISO instant -> the last day the member is valid, as 'YYYY-MM-DD' in Toronto. */
export function validToFromExpiresAt(expiresAt: string): string {
  const lastValidInstant = new Date(Date.parse(expiresAt) - 1)
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: ROSTER_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(lastValidInstant)
}

/** For display: "30 Apr 2027". */
export function formatValidTo(expiresAt: string | null): string {
  if (!expiresAt) return '—'
  const [y, m, d] = validToFromExpiresAt(expiresAt).split('-').map(Number) as [number, number, number]
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(
    new Date(Date.UTC(y, m - 1, d)),
  )
}

/* Toronto's UTC offset at an instant, in ms (negative west of Greenwich). */
function offsetMs(instant: number): number {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: ROSTER_TIME_ZONE,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    second: 'numeric',
  }).formatToParts(new Date(instant))
  const get = (type: string) => Number(parts.find((p) => p.type === type)!.value)
  const asUtc = Date.UTC(get('year'), get('month') - 1, get('day'), get('hour'), get('minute'), get('second'))
  return asUtc - Math.floor(instant / 1000) * 1000
}
