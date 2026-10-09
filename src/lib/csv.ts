/* CSV for the admin screens: the redemption export (L2) and the member import (A1).
 * RFC 4180: comma-separated, CRLF rows, fields quoted when they hold a comma, quote or line
 * break, quotes doubled. */

export type Cell = string | number | null

/* Spreadsheet apps run a cell that starts with = + - @ (or a tab or CR) as a formula. A
 * member's name is typed by an admin from a form or a CSV, so it is untrusted: such a cell
 * gets a leading apostrophe, which spreadsheets show as text. Numbers are written as
 * numbers and never prefixed, so a negative would survive (none are expected). */
const FORMULA = /^[=+\-@\t\r]/

function field(cell: Cell): string {
  if (cell === null) return ''
  if (typeof cell === 'number') return String(cell)
  const text = FORMULA.test(cell) ? `'${cell}` : cell
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
}

export function toCsv(rows: Cell[][]): string {
  return rows.map((row) => row.map(field).join(',')).join('\r\n') + '\r\n'
}

/* Parses CSV text into rows of fields. Accepts CRLF or LF, a UTF-8 BOM (Excel writes one),
 * and quoted fields with embedded commas, quotes and line breaks. Blank lines are dropped. */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let value = ''
  let quoted = false
  const input = text.replace(/^﻿/, '')

  for (let i = 0; i < input.length; i++) {
    const ch = input[i]!
    if (quoted) {
      if (ch === '"' && input[i + 1] === '"') {
        value += '"'
        i++
      } else if (ch === '"') {
        quoted = false
      } else {
        value += ch
      }
    } else if (ch === '"' && value === '') {
      quoted = true
    } else if (ch === ',') {
      row.push(value)
      value = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && input[i + 1] === '\n') i++
      row.push(value)
      rows.push(row)
      row = []
      value = ''
    } else {
      value += ch
    }
  }
  if (value !== '' || row.length > 0) {
    row.push(value)
    rows.push(row)
  }
  return rows.filter((r) => r.some((cell) => cell.trim() !== ''))
}

/* Hands the browser a file to save. */
export function download(filename: string, csv: string): void {
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
