import { describe, expect, it } from 'vitest'

import { parseCsv, toCsv } from './csv'

describe('toCsv', () => {
  it('quotes only what needs quoting', () => {
    expect(toCsv([['a', 'b, c', 'say "hi"', 'two\nlines', null, 36.8]])).toBe(
      'a,"b, c","say ""hi""","two\nlines",,36.8\r\n',
    )
  })

  it('defuses spreadsheet formulas in text cells', () => {
    expect(toCsv([['=HYPERLINK("x")', '+1', '-2', '@SUM(A1)', 'fine']])).toBe(
      `"'=HYPERLINK(""x"")",'+1,'-2,'@SUM(A1),fine\r\n`,
    )
  })

  it('round-trips through parseCsv', () => {
    const rows = [
      ['name', 'note'],
      ['Ploy, R.', 'said "ok"\nthen left'],
    ]
    expect(parseCsv(toCsv(rows))).toEqual(rows)
  })
})

describe('parseCsv', () => {
  it('reads LF and CRLF, a BOM, and drops blank lines', () => {
    expect(parseCsv('﻿name,email\r\nA,a@x.test\n\nB,b@x.test')).toEqual([
      ['name', 'email'],
      ['A', 'a@x.test'],
      ['B', 'b@x.test'],
    ])
  })

  it('keeps empty trailing fields', () => {
    expect(parseCsv('A,a@x.test,\n')).toEqual([['A', 'a@x.test', '']])
  })
})
