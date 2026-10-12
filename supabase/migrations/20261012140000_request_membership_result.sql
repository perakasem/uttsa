-- request_membership says what happened (revises PRD M7, 2026-10-12). It used to answer the
-- same for every address so the form gave nothing away; applicants are better served by
-- being told they are already a member, already approved, or already waiting. The cost is
-- that the form now confirms whether an address is on the roster.
--
-- Returns:
--   requested  a new pending request was stored
--   pending    a request for this address is already waiting
--   invited    already approved (or added by an admin); setup is not finished
--   member     already on the roster, active or not

drop function public.request_membership(
  text, text, public.member_level, public.institution, text, text
);

create function public.request_membership(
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
  v_status public.member_status;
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

  select status into v_status from public.members where email = v_email;
  if v_status = 'invited' then
    return 'invited';
  elsif v_status is not null then
    return 'member';
  end if;

  insert into public.membership_requests (email, full_name, level, institution, institution_other, major)
  values (
    v_email,
    trim(p_full_name),
    p_level,
    p_institution,
    nullif(trim(coalesce(p_institution_other, '')), ''),
    trim(p_major)
  )
  on conflict (email) where status = 'pending' do nothing;

  return case when found then 'requested' else 'pending' end;
end;
$$;

grant execute on function public.request_membership(
  text, text, public.member_level, public.institution, text, text
) to anon, authenticated;
