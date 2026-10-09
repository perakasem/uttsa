/* What staff type for a manual lookup, made into a member code: case and spaces do not
 * matter, and the "M-" may be left off. Null when it cannot be one. */
export function normaliseMemberCode(typed: string): string | null {
  const compact = typed.toUpperCase().replace(/\s+/g, '')
  const code = /^[0-9A-Z]{5}$/.test(compact) ? `M-${compact}` : compact.replace(/^M(?!-)/, 'M-')
  return /^M-[0-9A-Z]{5}$/.test(code) ? code : null
}
