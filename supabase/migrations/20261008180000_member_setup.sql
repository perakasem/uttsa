-- Member setup (gate 2): binding a roster row to its auth account, and the two steps of
-- /setup. Part of the portable half: nothing here is rewards-specific.

-- Binding ------------------------------------------------------------------------------
--
-- A `members` row and an auth account are the same person once the account has *proved*
-- control of the roster address. Two orders, one rule:
--   * invite first (the usual case): the invite creates an unconfirmed auth user; clicking
--     the link confirms it, and the auth.users trigger binds the row.
--   * account first (someone signed in before an admin added them, or an admin who is
--     later added as a member): the members trigger binds at insert.
-- An unconfirmed account never binds, so typing someone's address gets you nothing.
--
-- ARCHITECTURE sets `auth_user_id` when setup finishes. Binding at confirmation instead is
-- what lets /setup read the member's own row under RLS before Google is connected.

create function private.bind_member_to_confirmed_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.email_confirmed_at is not null then
    update public.members
    set auth_user_id = new.id
    where email = lower(new.email) and auth_user_id is null;
  end if;
  return new;
end;
$$;

create trigger bind_member
  after insert or update of email, email_confirmed_at on auth.users
  for each row execute function private.bind_member_to_confirmed_user();

create function private.bind_new_member_to_existing_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.auth_user_id is null then
    select id into new.auth_user_id
    from auth.users
    where lower(email) = new.email and email_confirmed_at is not null;
  end if;
  return new;
end;
$$;

create trigger members_bind_existing_user
  before insert on public.members
  for each row execute function private.bind_new_member_to_existing_user();

-- Setup --------------------------------------------------------------------------------
--
-- Members have no update grant on their own row (an own-row policy would let an inactive
-- member set themselves active), so setup goes through these two. Both act only on the
-- caller's own row and only while it is `invited`: setup cannot reactivate anyone.
--
-- Two steps because Google connection is a full-page redirect. The details are saved
-- before it fires, so nothing typed is lost to the round trip.

create function public.save_setup_details(p_full_name text)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if p_full_name is null or length(trim(p_full_name)) = 0 or length(trim(p_full_name)) > 200 then
    raise exception 'full name is required' using errcode = 'PT422';
  end if;

  update public.members
  set full_name = trim(p_full_name)
  where auth_user_id = (select auth.uid()) and status = 'invited';

  if not found then
    raise exception 'no setup in progress' using errcode = 'PT404';
  end if;
end;
$$;

-- Google is required to finish (product decision, gate 2): the check is here, not only in
-- the UI, so a member cannot become active by calling this without connecting it.
create function public.complete_setup()
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if not exists (
    select 1 from auth.identities
    where user_id = (select auth.uid()) and provider = 'google'
  ) then
    raise exception 'connect Google to finish setup' using errcode = 'PT403';
  end if;

  update public.members
  set status = 'active'
  where auth_user_id = (select auth.uid()) and status = 'invited';

  if not found then
    raise exception 'no setup in progress' using errcode = 'PT404';
  end if;
end;
$$;

grant execute on function public.save_setup_details(text) to authenticated;
grant execute on function public.complete_setup() to authenticated;
