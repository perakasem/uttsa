-- Gate 4: what the scanner and the two admin screens need beyond the six functions.
--
--   scanner_partner      the scanner's header, and an immediate "ask for a new link"
--   revoke_partner_link  Scanner links "Revoke": a partner with no live link
--   save_partner         Partners and rewards "Save": partner, reward and tiers in one go
--
-- Same conventions as the rewards module: security definer, `search_path = ''`, PTxxx
-- errors.

-- The partner name for a scanner link, so the till shows whose scanner it is before the
-- first scan, and a revoked link fails on load instead of at the first customer. Returns
-- the name and nothing else; a bad or revoked token raises PT401, exactly as verify_scan
-- does, so this reveals nothing verify_scan does not. Logs nothing: opening the scanner is
-- not a redemption.
create function public.scanner_partner(p_partner_token text)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select name from public.partners where id = private.partner_for_token(p_partner_token)
$$;

-- Clears the link: the old one stops working and none replaces it until an admin generates
-- one. Redemptions keep the fingerprint of the link that made them.
create function public.revoke_partner_link(p_partner_id uuid)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if not public.is_admin() then
    raise exception 'admins only' using errcode = 'PT403';
  end if;

  update public.partners set link_token_hash = null where id = p_partner_id;
  if not found then
    raise exception 'partner not found' using errcode = 'PT404';
  end if;
end;
$$;

-- Creates (p_partner_id null) or edits a partner and its reward.
--
-- A changed reward is never edited in place: the old one is retired and a new one written,
-- so every past redemption still points at the reward that was live when it happened
-- ("Changes apply from the next scan", Admin Partners). An unchanged reward is left alone,
-- so renaming a partner does not churn its reward. All in one transaction: a partner is
-- never left with no live reward, or a reward with no tiers.
--
-- `p_title` is what the scanner shows under "Apply". The admin screen builds it from the
-- tiers (src/lib/offer.ts rewardTitle); it is passed rather than rebuilt here so there is
-- one formatter.
--
-- `p_tiers` is a JSON array of {min_spend, discount_percent}. The reward_tiers checks
-- (1-100 percent, non-negative minimum, distinct thresholds) apply as usual.
create function public.save_partner(
  p_partner_id uuid,
  p_name text,
  p_category text,
  p_title text,
  p_terms text[],
  p_tiers jsonb
)
returns uuid
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_partner_id uuid;
  v_current public.rewards;
  v_reward_id uuid;
  v_terms text[] := coalesce(p_terms, '{}');
  v_new_tiers jsonb;
begin
  if not public.is_admin() then
    raise exception 'admins only' using errcode = 'PT403';
  end if;
  if p_tiers is null or jsonb_typeof(p_tiers) <> 'array' or jsonb_array_length(p_tiers) = 0 then
    raise exception 'a reward needs at least one discount tier' using errcode = 'PT422';
  end if;

  if p_partner_id is null then
    insert into public.partners (name, category)
    values (trim(p_name), nullif(trim(p_category), ''))
    returning id into v_partner_id;
  else
    update public.partners
    set name = trim(p_name), category = nullif(trim(p_category), '')
    where id = p_partner_id
    returning id into v_partner_id;
    if v_partner_id is null then
      raise exception 'partner not found' using errcode = 'PT404';
    end if;
  end if;

  select jsonb_agg(
           jsonb_build_object(
             'min_spend', (t ->> 'min_spend')::numeric(10, 2),
             'discount_percent', (t ->> 'discount_percent')::smallint
           ) order by (t ->> 'min_spend')::numeric
         )
  into v_new_tiers
  from jsonb_array_elements(p_tiers) as t;

  select * into v_current from public.rewards where partner_id = v_partner_id and active;

  if v_current.id is not null
     and v_current.title = trim(p_title)
     and v_current.terms = v_terms
     and v_new_tiers = (
       select jsonb_agg(
                jsonb_build_object('min_spend', min_spend, 'discount_percent', discount_percent)
                order by min_spend
              )
       from public.reward_tiers where reward_id = v_current.id
     ) then
    return v_partner_id;
  end if;

  update public.rewards set active = false where id = v_current.id;

  insert into public.rewards (partner_id, title, terms)
  values (v_partner_id, trim(p_title), v_terms)
  returning id into v_reward_id;

  insert into public.reward_tiers (reward_id, min_spend, discount_percent)
  select v_reward_id, (t ->> 'min_spend')::numeric(10, 2), (t ->> 'discount_percent')::smallint
  from jsonb_array_elements(p_tiers) as t;

  return v_partner_id;
end;
$$;

grant execute on function public.scanner_partner(text) to anon, authenticated;
grant execute on function public.revoke_partner_link(uuid) to authenticated;
grant execute on function public.save_partner(uuid, text, text, text, text[], jsonb) to authenticated;
