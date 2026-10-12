import { describe, expect, it } from 'vitest'

import { sql } from './support'

/* The daily pending-requests email (PRD A7): private.pending_digest decides what it says,
 * private.send_pending_digest sends it. Both are private (no client can call them), so
 * these run through sql(), each in a transaction that is rolled back: the pending requests
 * a test needs are made inside it, after clearing any others, so the count is exact and
 * nothing is left behind. */

// 18:30 in Toronto: daylight time (UTC−4) in October, standard time (UTC−5) in January.
const SIX_PM_SUMMER = '2026-10-12 22:30:00+00'
const SIX_PM_WINTER = '2027-01-12 23:30:00+00'
const FIVE_PM = '2026-10-12 21:30:00+00'
const SEVEN_PM = '2026-10-12 23:30:00+00'

/* Runs `select` with exactly `pending` pending requests in place, and rolls it all back. */
function withPending(pending: number, select: string): string {
  return sql(`
    begin;
    delete from public.membership_requests where status = 'pending';
    insert into public.membership_requests (email, full_name, level, institution, major)
    select 'digest-' || i || '-' || gen_random_uuid() || '@test.invalid', 'Digest ' || i, 'grad', 'utsg', 'Math'
    from generate_series(1, ${Number(pending)}) as i;
    ${select};
    rollback;
  `)
    .split('\n')
    .filter((line) => !['BEGIN', 'ROLLBACK'].includes(line) && !line.startsWith('DELETE') && !line.startsWith('INSERT'))
    .join('\n')
}

function digestAt(pending: number, at: string): { subject: string; text: string } | null {
  const out = withPending(pending, `select private.pending_digest('${at}')`)
  return out ? (JSON.parse(out) as { subject: string; text: string }) : null
}

describe('pending_digest', () => {
  it('counts the pending requests at 6 pm Toronto time', () => {
    expect(digestAt(3, SIX_PM_SUMMER)?.subject).toBe('3 members are pending approval')
    expect(digestAt(3, SIX_PM_SUMMER)?.text).toMatch(/^3 membership requests are waiting for approval\./)
  })

  it('says it in the singular for one', () => {
    expect(digestAt(1, SIX_PM_SUMMER)?.subject).toBe('1 member is pending approval')
  })

  it('keeps to 6 pm Toronto through standard time', () => {
    expect(digestAt(2, SIX_PM_WINTER)?.subject).toBe('2 members are pending approval')
  })

  it('says nothing outside the 6 pm hour', () => {
    expect(digestAt(2, FIVE_PM)).toBeNull()
    expect(digestAt(2, SEVEN_PM)).toBeNull()
  })

  it('says nothing when no request is pending', () => {
    expect(digestAt(0, SIX_PM_SUMMER)).toBeNull()
  })
})

describe('send_pending_digest', () => {
  it('sends nothing when there is nothing to say', () => {
    expect(withPending(0, `select private.send_pending_digest('${SIX_PM_SUMMER}')`)).toBe('nothing')
    expect(withPending(2, `select private.send_pending_digest('${FIVE_PM}')`)).toBe('nothing')
  })

  it('sends nothing without a Resend key and sender, as on the local stack', () => {
    expect(withPending(2, `select private.send_pending_digest('${SIX_PM_SUMMER}')`)).toBe('unconfigured')
  })

  it('is scheduled hourly, and goes to the configured recipient', () => {
    expect(sql(`select schedule from cron.job where jobname = 'pending-requests-digest';`)).toBe('0 * * * *')
    expect(sql(`select decrypted_secret from vault.decrypted_secrets where name = 'digest_recipient';`)).toBe(
      'thaisa.uoft@gmail.com',
    )
  })

  it('cannot be called by clients: no way into the schema, and no execute', () => {
    for (const role of ['anon', 'authenticated']) {
      expect(sql(`select has_schema_privilege('${role}', 'private', 'usage');`)).toBe('f')
      for (const fn of ['pending_digest', 'send_pending_digest']) {
        expect(sql(`select has_function_privilege('${role}', 'private.${fn}(timestamptz)', 'execute');`)).toBe('f')
      }
    }
  })
})
