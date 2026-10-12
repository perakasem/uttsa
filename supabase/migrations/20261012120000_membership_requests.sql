-- Membership requests and setup details (gate 7; PRD M7, A6, and M1's details). Part of the
-- portable half: who someone is and how they joined is membership data, not rewards data.
--
-- An applicant asks to join at /join (request_membership). That stores a request and
-- nothing else: no member, no secret, no auth account. An admin approves it through
-- invite-member, which creates the member from the request and sends the usual invite; or
-- declines it here. Setup then confirms the details and records marketing consent.
--
-- Errors, as the other functions:
--   PT403 not an admin
--   PT404 nothing to act on
--   PT422 bad input
--   PT429 too many requests

create type public.member_level as enum ('undergrad', 'grad', 'alumni');

-- A new institution is a migration adding a value; `other` carries a name instead.
create type public.institution as enum (
  'utsg', 'utm', 'utsc', 'tmu', 'york', 'ocad', 'george_brown', 'humber', 'seneca',
  'centennial', 'other'
);

create type public.request_status as enum ('pending', 'approved', 'declined');

-- Members: the details --------------------------------------------------------------------
--
-- Nullable: members set up before these existed have none. complete_setup requires them
-- from now on. Members cannot update them directly (no grant; see members_update_admin):
-- only save_setup_details writes them, and only during setup.

alter table public.members
  add column preferred_name text check (length(trim(preferred_name)) between 1 and 200),
  add column level public.member_level,
  add column institution public.institution,
  add column institution_other text check (length(trim(institution_other)) between 1 and 200),
  add column major text check (length(trim(major)) between 1 and 200),
  -- The consent record (CASL): when the member opted in to marketing email. Null is no
  -- consent; opting out clears it.
  add column marketing_consent_at timestamptz,
  -- The other institution's name exactly when the institution is `other`.
  add constraint members_institution_named check (
    case when institution = 'other' then institution_other is not null else institution_other is null end
  );

-- Requests -------------------------------------------------------------------------------

create table public.membership_requests (
  id uuid primary key default gen_random_uuid(),
  email text not null check (email = lower(email) and email like '%_@_%'),
  full_name text not null check (length(trim(full_name)) between 1 and 200),
  level public.member_level not null,
  institution public.institution not null,
  institution_other text check (length(trim(institution_other)) between 1 and 200),
  major text not null check (length(trim(major)) between 1 and 200),
  status public.request_status not null default 'pending',
  -- Set when approved; kept if the member is later deleted, as a dangling record.
  member_id uuid references public.members (id) on delete set null,
  created_at timestamptz not null default now(),
  decided_at timestamptz,
  decided_by uuid references auth.users (id) on delete set null,
  check (
    case when institution = 'other' then institution_other is not null else institution_other is null end
  )
);

comment on table public.membership_requests is
  'Requests to join (PRD M7). Never touches members until an admin approves it (A6).';

-- One open request per address. A declined applicant can ask again.
create unique index membership_requests_one_pending
  on public.membership_requests (email) where status = 'pending';

create index membership_requests_created on public.membership_requests (created_at desc);

alter table public.membership_requests enable row level security;

-- Admins read them. Nobody writes them from the client: requests come in through
-- request_membership, approvals through invite-member, declines through
-- decline_membership_request.
create policy membership_requests_select_admin on public.membership_requests
  for select to authenticated
  using ((select public.is_admin()));

revoke all on public.membership_requests from anon, authenticated;
grant select on public.membership_requests to authenticated;
grant select, insert, update, delete on public.membership_requests to service_role;

-- Validation shared by the request and setup ---------------------------------------------

create function private.check_member_details(
  p_level public.member_level,
  p_institution public.institution,
  p_institution_other text,
  p_major text
)
returns void
language plpgsql
immutable
set search_path = ''
as $$
begin
  if p_level is null then
    raise exception 'level is required' using errcode = 'PT422';
  end if;
  if p_institution is null then
    raise exception 'institution is required' using errcode = 'PT422';
  end if;
  if (p_institution = 'other') <> (length(trim(coalesce(p_institution_other, ''))) > 0) then
    raise exception 'name the institution exactly when it is other' using errcode = 'PT422';
  end if;
  if length(trim(coalesce(p_institution_other, ''))) > 200 then
    raise exception 'institution name is too long' using errcode = 'PT422';
  end if;
  if length(trim(coalesce(p_major, ''))) not between 1 and 200 then
    raise exception 'major is required' using errcode = 'PT422';
  end if;
end;
$$;

-- Requesting -----------------------------------------------------------------------------
--
-- Anyone may call it, so it gives nothing away: an address already on the roster, or
-- already pending, returns exactly as a new request does, and nothing is stored. The form
-- cannot be used to find out who is a member.
--
-- The limit is across all callers (PRD decision 12: rate limit only). It counts stored
-- requests, so it bounds what admins can be flooded with.

create function public.request_membership(
  p_email text,
  p_full_name text,
  p_level public.member_level,
  p_institution public.institution,
  p_institution_other text,
  p_major text
)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  c_limit constant int := 30;
  v_email text := lower(trim(coalesce(p_email, '')));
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

  if exists (select 1 from public.members where email = v_email) then
    return;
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
end;
$$;

-- Deciding -------------------------------------------------------------------------------
--
-- Approval lives in invite-member, because it sends the invite (only the function holds
-- the key that does). Declining sends nothing, so it is a plain function here.

create function public.decline_membership_request(p_request_id uuid)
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

  update public.membership_requests
  set status = 'declined', decided_at = now(), decided_by = (select auth.uid())
  where id = p_request_id and status = 'pending';

  if not found then
    raise exception 'no pending request' using errcode = 'PT404';
  end if;
end;
$$;

-- Setup ----------------------------------------------------------------------------------
--
-- save_setup_details now takes the details too. As before, it acts only on the caller's own
-- row and only while `invited`, so setup cannot reactivate anyone.

drop function public.save_setup_details(text);

create function public.save_setup_details(
  p_full_name text,
  p_preferred_name text,
  p_level public.member_level,
  p_institution public.institution,
  p_institution_other text,
  p_major text,
  p_marketing_opt_in boolean
)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if length(trim(coalesce(p_full_name, ''))) not between 1 and 200 then
    raise exception 'full name is required' using errcode = 'PT422';
  end if;
  if length(trim(coalesce(p_preferred_name, ''))) > 200 then
    raise exception 'preferred name is too long' using errcode = 'PT422';
  end if;
  perform private.check_member_details(p_level, p_institution, p_institution_other, p_major);

  update public.members
  set
    full_name = trim(p_full_name),
    preferred_name = nullif(trim(coalesce(p_preferred_name, '')), ''),
    level = p_level,
    institution = p_institution,
    institution_other = nullif(trim(coalesce(p_institution_other, '')), ''),
    major = trim(p_major),
    -- Keeps the first consent's time if it is saved again; opting out clears it.
    marketing_consent_at = case
      when coalesce(p_marketing_opt_in, false) then coalesce(marketing_consent_at, now())
    end
  where auth_user_id = (select auth.uid()) and status = 'invited';

  if not found then
    raise exception 'no setup in progress' using errcode = 'PT404';
  end if;
end;
$$;

-- As before, plus the details: nobody finishes setup without them.
create or replace function public.complete_setup()
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_member public.members;
begin
  if not exists (
    select 1 from auth.identities
    where user_id = (select auth.uid()) and provider = 'google'
  ) then
    raise exception 'connect Google to finish setup' using errcode = 'PT403';
  end if;

  select * into v_member
  from public.members
  where auth_user_id = (select auth.uid()) and status = 'invited'
  for update;

  if v_member.id is null then
    raise exception 'no setup in progress' using errcode = 'PT404';
  end if;

  if v_member.level is null or v_member.institution is null or v_member.major is null then
    raise exception 'details are required to finish setup' using errcode = 'PT422';
  end if;

  update public.members set status = 'active' where id = v_member.id;
end;
$$;

grant execute on function public.request_membership(
  text, text, public.member_level, public.institution, text, text
) to anon, authenticated;
grant execute on function public.decline_membership_request(uuid) to authenticated;
grant execute on function public.save_setup_details(
  text, text, public.member_level, public.institution, text, text, boolean
) to authenticated;
grant execute on function public.complete_setup() to authenticated;
