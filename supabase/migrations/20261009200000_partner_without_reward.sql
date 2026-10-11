-- Partners and rewards "Reward type: None": a partner stays on the list with no current
-- reward, and can be given one again later without re-creating it.
--
-- save_partner now reads an empty `p_tiers` array as "no reward": the live reward is
-- retired and nothing replaces it. `p_title` and `p_terms` are ignored then. A null or
-- non-array `p_tiers` is still PT422, so a caller that forgets the argument does not
-- silently end a partner's reward.
--
-- Everything else already handles a partner with no live reward: /rewards leaves it off
-- (rewards!inner), and a scan there is valid with a null reward_title and reward_id.

create or replace function public.save_partner(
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
  if p_tiers is null or jsonb_typeof(p_tiers) <> 'array' then
    raise exception 'tiers must be an array, empty for no reward' using errcode = 'PT422';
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

  select * into v_current from public.rewards where partner_id = v_partner_id and active;

  -- None: retire the live reward, if any, and stop.
  if jsonb_array_length(p_tiers) = 0 then
    update public.rewards set active = false where id = v_current.id;
    return v_partner_id;
  end if;

  select jsonb_agg(
           jsonb_build_object(
             'min_spend', (t ->> 'min_spend')::numeric(10, 2),
             'discount_percent', (t ->> 'discount_percent')::smallint
           ) order by (t ->> 'min_spend')::numeric
         )
  into v_new_tiers
  from jsonb_array_elements(p_tiers) as t;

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
