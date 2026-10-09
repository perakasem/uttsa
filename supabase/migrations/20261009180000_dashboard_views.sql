-- Gate 6: the admin dashboard's numbers (ARCHITECTURE "Admin for the sprint", PRD L1).
--
-- Both views are `security_invoker`: they read through the caller's own RLS, so an admin
-- sees every redemption and anyone else sees at most their own. A view without it would
-- run as its owner and publish the whole log to every signed-in member.
--
-- Counting rules, held here so the dashboard and any later report agree:
--   * Scanned, manual and self-reported are separate columns, never summed into one
--     "redemptions" figure (PRD L1, BUILD_PLAN gate 6).
--   * Only `valid` rows are redemptions. Rejections are counted on their own, by reason.
--   * A repeat scan inside a minute writes no row (ARCHITECTURE verify_scan rules), so
--     repeats cannot be counted here.

-- One row per partner, plus one totals row (`partner_id` null) from the empty grouping
-- set. The totals row is not a sum of the others for `members`: a member who redeemed at
-- two partners counts once.
create view public.v_partner_summary
with (security_invoker = true)
as
select
  p.id as partner_id,
  p.name as partner_name,
  -- The reward live now, for the table's Reward column. Null on the totals row.
  (select r.title from public.rewards r where r.partner_id = p.id and r.active) as reward_title,
  count(*) filter (where d.result = 'valid' and d.method = 'scan') as scanned,
  count(*) filter (where d.result = 'valid' and d.method = 'manual') as manual,
  count(*) filter (where d.result = 'valid' and d.method = 'self_reported') as self_reported,
  count(distinct d.member_id) filter (where d.result = 'valid') as members,
  count(*) filter (where d.result = 'valid' and d.bill_amount is not null) as bills_reported,
  -- numeric(10,2) in, numeric out: no float anywhere on the money path.
  round(avg(d.bill_amount) filter (where d.result = 'valid'), 2) as mean_bill,
  count(*) filter (where d.result <> 'valid') as rejected,
  count(*) filter (where d.result = 'expired_code') as rejected_expired,
  count(*) filter (where d.result = 'inactive_member') as rejected_inactive,
  count(*) filter (where d.result = 'unrecognised') as rejected_unrecognised,
  -- Every scan and lookup attempt, accepted or not: the base of "x% rejected".
  count(*) filter (where d.method in ('scan', 'manual')) as attempts
from public.partners p
left join public.redemptions d on d.partner_id = p.id
group by grouping sets ((p.id, p.name), ());

-- Valid redemptions per partner per week, by method. Weeks start on Monday in Toronto,
-- where the partners are, not in UTC: a Sunday-evening dinner belongs to that Sunday.
create view public.v_weekly
with (security_invoker = true)
as
select
  date_trunc('week', d.created_at at time zone 'America/Toronto')::date as week_start,
  d.partner_id,
  count(*) filter (where d.method = 'scan') as scanned,
  count(*) filter (where d.method = 'manual') as manual,
  count(*) filter (where d.method = 'self_reported') as self_reported
from public.redemptions d
where d.result = 'valid'
group by 1, 2;

revoke all on public.v_partner_summary, public.v_weekly from anon, authenticated;
grant select on public.v_partner_summary, public.v_weekly to authenticated;
