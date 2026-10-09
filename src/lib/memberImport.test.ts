import { describe, expect, it } from 'vitest'

import { parseMemberImport } from './memberImport'

const none = new Set<string>()

describe('parseMemberImport', () => {
  it('reads the documented columns, in any order and case', () => {
    const parsed = parseMemberImport('Email,NAME,valid_to\nA@X.test , Ploy R ,2027-04-30\nb@x.test,Nat,\n', none)
    expect(parsed).toEqual({
      ok: true,
      rows: [
        {
          line: 2,
          name: 'Ploy R',
          email: 'a@x.test',
          validTo: '2027-04-30',
          expiresAt: '2027-05-01T04:00:00.000Z',
          problem: null,
        },
        { line: 3, name: 'Nat', email: 'b@x.test', validTo: '', expiresAt: null, problem: null },
      ],
    })
  })

  it('makes valid_to optional', () => {
    const parsed = parseMemberImport('name,email\nNat,n@x.test', none)
    expect(parsed.ok && parsed.rows[0]!.problem).toBeNull()
  })

  it('flags each bad row without stopping the rest', () => {
    const parsed = parseMemberImport(
      [
        'name,email,valid_to',
        ',a@x.test,',
        'B,not-an-email,',
        'C,c@x.test,30/04/2027',
        'D,taken@x.test,',
        'E,e@x.test,',
        'E again,E@x.test,',
        'F,f@x.test,',
      ].join('\n'),
      new Set(['taken@x.test']),
    )
    expect(parsed.ok && parsed.rows.map((r) => r.problem)).toEqual([
      'Missing name',
      'Not an email address',
      'Valid to must be YYYY-MM-DD',
      'Already on the roster',
      null,
      'Listed twice in this file',
      null,
    ])
  })

  it('refuses a file it cannot read as a roster', () => {
    expect(parseMemberImport('', none)).toEqual({ ok: false, error: 'The file is empty.' })
    expect(parseMemberImport('first,last\nA,B', none).ok).toBe(false)
    expect(parseMemberImport('name,email\n', none).ok).toBe(false)
  })
})
