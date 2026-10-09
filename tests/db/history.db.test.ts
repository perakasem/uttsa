import type { RealtimeChannel } from '@supabase/supabase-js'
import { afterEach, describe, expect, it } from 'vitest'

import { anon, awayFromBoundary, codeFor, newAdmin, newMember, newPartner, service, type TestMember } from './support'

/* Gate 5: history names past partners and rewards (member_history migration), and the
 * card hears its own scans over Realtime. */

const HISTORY = 'id, method, result, partners(name), rewards(title)'

describe('history', () => {
  it('keeps the partner and reward of a redemption after the reward is retired and the partner closed', async () => {
    const admin = await newAdmin()
    const partner = await newPartner()
    const me = await newMember({ signedIn: true })
    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(me), p_partner_token: partner.token })

    await admin.rpc('save_partner', {
      p_partner_id: partner.id,
      p_name: 'Renamed',
      p_category: '',
      p_title: '20% off',
      p_terms: [],
      p_tiers: [{ min_spend: 0, discount_percent: 20 }],
    })
    await service.from('partners').update({ active: false }).eq('id', partner.id)

    const { data, error } = await me.client!.from('redemptions').select(HISTORY).eq('member_id', me.id)
    expect(error).toBeNull()
    expect(data).toEqual([
      expect.objectContaining({ partners: { name: 'Renamed' }, rewards: { title: partner.rewardTitle } }),
    ])
  })

  it('does not open other partners or retired rewards to a member who never redeemed there', async () => {
    const partner = await newPartner()
    await service.from('rewards').update({ active: false }).eq('id', partner.rewardId)
    await service.from('partners').update({ active: false }).eq('id', partner.id)
    const someoneElse = await newMember()
    await service.from('redemptions').insert({
      member_id: someoneElse.id,
      partner_id: partner.id,
      reward_id: partner.rewardId,
      method: 'self_reported',
      result: 'valid',
    })

    const me = await newMember({ signedIn: true })
    expect((await me.client!.from('partners').select('id').eq('id', partner.id)).data).toEqual([])
    expect((await me.client!.from('rewards').select('id').eq('id', partner.rewardId)).data).toEqual([])
  })
})

describe('realtime', () => {
  let channels: { client: NonNullable<TestMember['client']>; channel: RealtimeChannel }[] = []

  afterEach(async () => {
    await Promise.all(channels.map(({ client, channel }) => client.removeChannel(channel)))
    channels = []
  })

  /* Subscribes the way the card does (src/lib/api/redemptions.ts onOwnRedemption) and
   * collects inserts. */
  async function listen(member: TestMember) {
    const client = member.client!
    const { data } = await client.auth.getSession()
    client.realtime.setAuth(data.session!.access_token)
    const received: { id: string; at: number }[] = []
    const channel = client
      .channel(`test-${member.id}`)
      .on(
        'postgres_changes',
        { event: 'INSERT', schema: 'public', table: 'redemptions', filter: `member_id=eq.${member.id}` },
        (payload) => received.push({ id: (payload.new as { id: string }).id, at: Date.now() }),
      )
    // SUBSCRIBED arrives before the database-change listener is live; Realtime says when
    // that is with a `system` message. A scan in between would be missed.
    const ready = new Promise<void>((resolve) =>
      channel.on('system', {}, (msg: { extension?: string; status?: string }) => {
        if (msg.extension === 'postgres_changes' && msg.status === 'ok') resolve()
      }),
    )
    await new Promise<void>((resolve, reject) =>
      channel.subscribe((status) => (status === 'SUBSCRIBED' ? resolve() : status === 'CHANNEL_ERROR' && reject())),
    )
    await ready
    channels.push({ client, channel })
    return received
  }

  async function waitFor(check: () => boolean, ms: number) {
    const deadline = Date.now() + ms
    while (!check() && Date.now() < deadline) await new Promise((r) => setTimeout(r, 25))
  }

  // BUILD_PLAN gate 5: "moves the member phone to the bill screen within 2 seconds".
  it('delivers a valid scan to the member within 2 seconds', async () => {
    const partner = await newPartner()
    const me = await newMember({ signedIn: true })
    const received = await listen(me)

    await awayFromBoundary()
    const sentAt = Date.now()
    await anon.rpc('verify_scan', { p_code: await codeFor(me), p_partner_token: partner.token })
    await waitFor(() => received.length > 0, 2000)

    expect(received).toHaveLength(1)
    expect(received[0]!.at - sentAt).toBeLessThan(2000)
  })

  it('does not deliver another member’s scan', async () => {
    const partner = await newPartner()
    const me = await newMember({ signedIn: true })
    const them = await newMember()
    const received = await listen(me)

    await awayFromBoundary()
    await anon.rpc('verify_scan', { p_code: await codeFor(them), p_partner_token: partner.token })
    await new Promise((r) => setTimeout(r, 1500))
    expect(received).toEqual([])
  })
})
