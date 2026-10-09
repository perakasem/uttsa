import { describe, expect, it } from 'vitest'

import type { LogRow } from './api/dashboard'
import { parseCsv } from './csv'
import { logCsv } from './logExport'

const row: LogRow = {
  id: 'r1',
  createdAt: '2026-10-08T23:42:08+00:00',
  memberName: 'Ploy, R.',
  memberCode: 'M-4F7K2',
  partnerName: 'Partner',
  rewardTitle: '10% off',
  linkFingerprint: '0123456789ab',
  method: 'scan',
  result: 'valid',
  billAmount: 36.8,
  billReportedAt: '2026-10-08T23:50:00+00:00',
}

describe('logCsv', () => {
  it('writes a header and one line per row, rejections included', () => {
    const rejected: LogRow = { ...row, id: 'r2', memberName: null, memberCode: null, result: 'unrecognised', billAmount: null, billReportedAt: null }
    const [header, first, second, ...rest] = parseCsv(logCsv([row, rejected]))
    expect(header![0]).toBe('created_at')
    expect(first).toEqual([
      '2026-10-08T23:42:08+00:00',
      'M-4F7K2',
      'Ploy, R.',
      'Partner',
      '10% off',
      'Scan',
      'Valid',
      '0123456789ab',
      '36.80',
      '2026-10-08T23:50:00+00:00',
      'r1',
    ])
    expect(second).toEqual(['2026-10-08T23:42:08+00:00', '', '', 'Partner', '10% off', 'Scan', 'Unrecognised', '0123456789ab', '', '', 'r2'])
    expect(rest).toEqual([])
  })
})
