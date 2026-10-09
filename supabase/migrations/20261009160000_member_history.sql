-- Gate 5: a member's history (M4) names the partner and reward of every redemption.
--
-- Members could read only active rewards at active partners. A reward retired by
-- save_partner, or a partner deactivated since, would leave the member's own history rows
-- nameless. So each policy also admits the rows the caller's own redemptions point at:
-- nothing a member has not already redeemed, and still only the granted columns.
--
-- No cycle: partners' policy reads redemptions, whose policy reads neither table.

drop policy partners_select on public.partners;
create policy partners_select on public.partners
  for select to authenticated
  using (
    active
    or (select public.is_admin())
    or exists (
      select 1 from public.redemptions r
      where r.partner_id = partners.id and r.member_id = (select public.current_member_id())
    )
  );

drop policy rewards_select on public.rewards;
create policy rewards_select on public.rewards
  for select to authenticated
  using (
    (active and exists (select 1 from public.partners p where p.id = partner_id and p.active))
    or (select public.is_admin())
    or exists (
      select 1 from public.redemptions r
      where r.reward_id = rewards.id and r.member_id = (select public.current_member_id())
    )
  );
