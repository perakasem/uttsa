import { parseCsv } from './csv'
import { expiresAtFromValidTo } from './validTo'

/* The member CSV import (A1): columns `name, email, valid_to` (AdminMembers), checked row
 * by row for the preview before any invite goes out. The invite-member function checks
 * again; this is so an admin sees every problem at once, not one failed email at a time. */

export type ImportRow = {
  /** Line in the file, header = 1, for pointing at the problem. */
  line: number
  name: string
  email: string
  validTo: string
  expiresAt: string | null
  problem: string | null
}

export type ImportParse = { ok: true; rows: ImportRow[] } | { ok: false; error: string }

const MAX_ROWS = 500
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const DATE = /^\d{4}-\d{2}-\d{2}$/

export function parseMemberImport(text: string, roster: ReadonlySet<string>): ImportParse {
  const [header, ...body] = parseCsv(text)
  if (!header) return { ok: false, error: 'The file is empty.' }

  const columns = header.map((h) => h.trim().toLowerCase())
  const nameAt = columns.findIndex((c) => c === 'name' || c === 'full_name')
  const emailAt = columns.indexOf('email')
  const validToAt = columns.indexOf('valid_to')
  if (nameAt < 0 || emailAt < 0) {
    return { ok: false, error: 'The first row must name the columns: name, email, and optionally valid_to.' }
  }
  if (body.length === 0) return { ok: false, error: 'The file has a header but no members.' }
  if (body.length > MAX_ROWS) return { ok: false, error: `Import at most ${MAX_ROWS} members at a time.` }

  const seen = new Set<string>()
  const rows = body.map((cells, i): ImportRow => {
    const name = (cells[nameAt] ?? '').trim()
    const email = (cells[emailAt] ?? '').trim().toLowerCase()
    const validTo = validToAt < 0 ? '' : (cells[validToAt] ?? '').trim()
    let expiresAt: string | null = null
    let problem: string | null = null

    if (!name) problem = 'Missing name'
    else if (name.length > 200) problem = 'Name is too long'
    else if (!EMAIL.test(email)) problem = 'Not an email address'
    else if (validTo && (!DATE.test(validTo) || Number.isNaN(Date.parse(validTo)))) problem = 'Valid to must be YYYY-MM-DD'
    else if (roster.has(email)) problem = 'Already on the roster'
    else if (seen.has(email)) problem = 'Listed twice in this file'

    if (!problem && validTo) expiresAt = expiresAtFromValidTo(validTo)
    if (EMAIL.test(email)) seen.add(email)
    return { line: i + 2, name, email, validTo, expiresAt, problem }
  })
  return { ok: true, rows }
}
