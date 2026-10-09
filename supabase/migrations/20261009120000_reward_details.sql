-- What the Rewards list (M3) and Admin Partners (A2) screens show beyond a title: the
-- partner's category, the discount itself, and terms as separate chips.
--
-- Discounts are tiered by bill: "10% under $20, 15% from $20" is two tiers, (0, 10) and
-- (20, 15). A flat discount is the one-tier case, (0, 10). Tiers belong to a reward, so a
-- replaced reward keeps its own tiers and past redemptions still point at what was live.
--
-- `rewards.title` stays: it is what verify_scan hands the scanner as "the reward to apply".

alter table public.partners
  add column category text check (category is null or length(trim(category)) > 0);

-- One chip per element. Existing free text becomes a single chip.
alter table public.rewards
  alter column terms type text[]
    using case when terms is null or trim(terms) = '' then '{}'::text[] else array[trim(terms)] end,
  alter column terms set default '{}',
  alter column terms set not null,
  add constraint rewards_terms_not_blank check (array_position(terms, '') is null);

create table public.reward_tiers (
  reward_id uuid not null references public.rewards (id) on delete cascade,
  -- The bill (CAD, before discount) at which this tier starts, inclusive. The lowest tier
  -- need not start at 0: "15% from $20" alone means nothing below $20.
  min_spend numeric(10, 2) not null default 0 check (min_spend >= 0),
  discount_percent smallint not null check (discount_percent between 1 and 100),
  primary key (reward_id, min_spend)
);

alter table public.reward_tiers enable row level security;

-- Visible exactly when the reward is: the subquery runs under rewards' own policy, so a
-- member sees tiers of active rewards at active partners and an admin sees all.
create policy reward_tiers_select on public.reward_tiers
  for select to authenticated
  using (exists (select 1 from public.rewards r where r.id = reward_id));

create policy reward_tiers_insert_admin on public.reward_tiers
  for insert to authenticated
  with check ((select public.is_admin()));

create policy reward_tiers_update_admin on public.reward_tiers
  for update to authenticated
  using ((select public.is_admin()))
  with check ((select public.is_admin()));

create policy reward_tiers_delete_admin on public.reward_tiers
  for delete to authenticated
  using ((select public.is_admin()));

revoke all on public.reward_tiers from anon, authenticated;
grant select, insert, update, delete on public.reward_tiers to authenticated;
grant select, insert, update, delete on public.reward_tiers to service_role;

grant select (category), insert (category), update (category) on public.partners to authenticated;
