/* Bill amounts (CAD, numeric(10,2) in the database; CLAUDE.md "Money"). Typed as text and
 * checked as text, so nothing is rounded through a float before the server sees it. */

/* "36.80", "$36.8", "36" -> "36.80"-style canonical text; null if it is not an amount the
 * server would take (positive, at most two decimals, under 100,000,000). */
export function parseAmount(typed: string): string | null {
  const text = typed.trim().replace(/^\$/, '').replace(/,/g, '').trim()
  const match = /^(\d{1,8})(?:\.(\d{1,2}))?$/.exec(text) ?? /^()\.(\d{1,2})$/.exec(text)
  if (!match) return null
  const whole = match[1] || '0'
  const cents = (match[2] ?? '').padEnd(2, '0')
  if (/^0+$/.test(whole) && /^0+$/.test(cents)) return null
  return `${Number(whole)}.${cents}`
}

const CAD = new Intl.NumberFormat('en-CA', { style: 'currency', currency: 'CAD', currencyDisplay: 'narrowSymbol' })

/* "$36.80". */
export function formatAmount(amount: number): string {
  return CAD.format(amount)
}
