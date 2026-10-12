-- Renewal requests are for expired memberships only (revises 20261012240000). A member an
-- admin deactivated (A4) is not asking for a new term: someone decided to end it, and only
-- an organiser can undo that. /join now tells them to contact an organiser, and stores
-- nothing.
--
-- request_membership now answers:
--   requested    a new pending request was stored
--   renewal      a pending renewal of their expired membership was stored
--   pending      a request for this address is already waiting
--   invited      approved (or added by an admin); setup is not finished
--   member       a current member
--   deactivated  deactivated by an admin; nothing stored

create or replace function public.request_membership(
  p_email text,
  p_full_name text,
  p_level public.member_level,
  p_institution public.institution,
  p_institution_other text,
  p_major text
)
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  c_limit constant int := 30;
  v_email text := lower(trim(coalesce(p_email, '')));
  v_member public.members;
begin
  if v_email !~ '^[^\s@]+@[^\s@]+\.[^\s@]+$' or length(v_email) > 320 then
    raise exception 'a valid email is required' using errcode = 'PT422';
  end if;
  if length(trim(coalesce(p_full_name, ''))) not between 1 and 200 then
    raise exception 'full name is required' using errcode = 'PT422';
  end if;
  perform private.check_member_details(p_level, p_institution, p_institution_other, p_major);

  -- Serialise requests so thirty-one simultaneous calls cannot all count thirty.
  perform pg_advisory_xact_lock(hashtextextended('membership_request', 0));
  if (
    select count(*) from public.membership_requests
    where created_at > now() - interval '10 minutes'
  ) >= c_limit then
    raise exception 'too many requests; try again in a few minutes' using errcode = 'PT429';
  end if;

  select * into v_member from public.members where email = v_email;
  if v_member.status = 'invited' then
    return 'invited';
  end if;
  -- Deactivated by an admin (A4): a decision an organiser has to undo, not a request.
  if v_member.status = 'inactive' then
    return 'deactivated';
  end if;
  if v_member.id is not null and private.member_is_current(v_member) then
    return 'member';
  end if;

  insert into public.membership_requests (
    email, full_name, level, institution, institution_other, major, renewal, member_id
  )
  values (
    v_email,
    trim(p_full_name),
    p_level,
    p_institution,
    nullif(trim(coalesce(p_institution_other, '')), ''),
    trim(p_major),
    v_member.id is not null,
    v_member.id
  )
  on conflict (email) where status = 'pending' do nothing;

  if not found then
    return 'pending';
  end if;
  return case when v_member.id is not null then 'renewal' else 'requested' end;
end;
$$;
