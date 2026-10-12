-- Approved membership requests are valid to the end of the academic year, 1 May, by
-- default (PRD A6). Before this, an approval set no end date, so every approved applicant
-- stayed a member until someone remembered to renew them with one.
--
-- "Valid to 1 May" is stored as members.expires_at always is (src/lib/validTo.ts): the first
-- instant they are no longer current, midnight starting 2 May in Toronto. The next 1 May
-- from today in Toronto: approved on 1 May itself, that same day; from 2 May, next year's.
--
-- invite-member calls it when approving with no date of its own. Only the service role can:
-- nothing about it is for clients.

create function public.academic_year_end(p_now timestamptz default now())
returns timestamptz
language sql
stable
set search_path = ''
as $$
  with today as (select (p_now at time zone 'America/Toronto')::date as d)
  select (
    make_date(
      extract(year from d)::int + case when d > make_date(extract(year from d)::int, 5, 1) then 1 else 0 end,
      5,
      2
    )::timestamp at time zone 'America/Toronto'
  )
  from today
$$;

revoke execute on function public.academic_year_end(timestamptz) from public, anon, authenticated;
grant execute on function public.academic_year_end(timestamptz) to service_role;
