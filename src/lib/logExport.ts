import type { LogRow } from './api/dashboard'
import { toCsv } from './csv'

/* The redemption log as CSV (L2): one line per row, rejected scans included, in the same
 * words the log screen uses. Times are ISO with offset so a spreadsheet in any zone reads
 * the same instant; bills are CAD with two decimals. */

export const METHOD_LABEL: Record<LogRow['method'], string> = {
  scan: 'Scan',
  manual: 'Manual',
  self_reported: 'Self-reported',
}

export const RESULT_LABEL: Record<LogRow['result'], string> = {
  valid: 'Valid',
  expired_code: 'Expired code',
  inactive_member: 'Member inactive',
  unrecognised: 'Unrecognised',
}

const HEADER = [
  'created_at',
  'member_code',
  'member_name',
  'partner',
  'reward',
  'method',
  'result',
  'scanner_link',
  'bill_amount_cad',
  'bill_reported_at',
  'redemption_id',
]

export function logCsv(rows: LogRow[]): string {
  return toCsv([
    HEADER,
    ...rows.map((r) => [
      r.createdAt,
      r.memberCode,
      r.memberName,
      r.partnerName,
      r.rewardTitle,
      METHOD_LABEL[r.method],
      RESULT_LABEL[r.result],
      r.linkFingerprint,
      r.billAmount === null ? null : r.billAmount.toFixed(2),
      r.billReportedAt,
      r.id,
    ]),
  ])
}
