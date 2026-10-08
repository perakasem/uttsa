-- Members, their card secrets, and admins.
--
-- This file is the portable half (ARCHITECTURE "Portability to the portal"): the future
-- membership portal adopts `members` and Supabase Auth. Nothing rewards-specific belongs in
-- here; that is 20261008170100_rewards.sql.

create extension if not exists pgcrypto with schema extensions;

-- Lock the defaults down before creating anything. Supabase grants anon and authenticated
-- full table privileges, and PUBLIC execute on functions, for every object `postgres`
-- creates. With RLS on, a forgotten policy still fails closed — but a forgotten grant
-- revoke does not, and "an anonymous client cannot select from any table" should mean
-- permission denied, not an empty result that one bad policy turns into a leak. From here
-- on every table and function states its grants explicitly.
alter default privileges for role postgres in schema public
  revoke all on tables from anon, authenticated;
alter default privileges for role postgres in schema public
  revoke all on sequences from anon, authenticated;
alter default privileges for role postgres in schema public
  revoke execute on functions from public, anon, authenticated;

create type public.member_status as enum ('invited', 'active', 'inactive');

-- Member codes are what staff type into manual lookup (P5), so the alphabet drops the
-- characters people misread: 0/O, 1/I/L. 31^5 ≈ 28.6M codes; the unique constraint turns
-- the rare collision into a failed insert the caller retries, never a shared code.
create function public.generate_member_code()
returns text
language sql
volatile
set search_path = ''
as $$
  select 'M-' || string_agg(
    substr('23456789ABCDEFGHJKMNPQRSTUVWXYZ', 1 + floor(random() * 31)::int, 1), ''
  )
  from generate_series(1, 5)
$$;

create table public.members (
  id uuid primary key default gen_random_uuid(),
  -- Null until the member finishes /setup and links Google (gate 2).
  auth_user_id uuid unique references auth.users (id) on delete set null,
  member_code text not null unique default public.generate_member_code()
    check (member_code ~ '^M-[0-9A-Z]{5}$'),
  full_name text not null check (length(trim(full_name)) > 0),
  -- Stored lowercased so uniqueness is case-insensitive without citext.
  email text not null unique check (email = lower(email) and email like '%_@_%'),
  status public.member_status not null default 'invited',
  -- Optional membership term (PRD decision 7). Past this instant the member verifies as
  -- inactive regardless of status.
  expires_at timestamptz,
  created_at timestamptz not null default now()
);

comment on table public.members is
  'The roster. Portable to the membership portal: keep rewards-specific columns out.';

-- Separate from `members` so a member can read their own row without their secret riding
-- along in every query, and so no grant on `members` can ever expose a secret.
create table public.member_secrets (
  member_id uuid primary key references public.members (id) on delete cascade,
  secret bytea not null default extensions.gen_random_bytes(32)
    check (octet_length(secret) = 32)
);

-- Every member has a secret from the moment the row exists. ARCHITECTURE has the
-- invite-member function generate it; doing it here instead means single add, CSV import
-- and seeds cannot disagree, and the secret never passes through the Edge Function.
create function public.create_member_secret()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.member_secrets (member_id) values (new.id);
  return new;
end;
$$;

create trigger members_create_secret
  after insert on public.members
  for each row execute function public.create_member_secret();

-- Membership in this table is the admin role.
create table public.admins (
  auth_user_id uuid primary key references auth.users (id) on delete cascade
);

-- Policy helpers. security definer so a policy on `admins` can call is_admin() without
-- recursing into its own RLS.
create function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (select 1 from public.admins where auth_user_id = (select auth.uid()))
$$;

create function public.current_member_id()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select id from public.members where auth_user_id = (select auth.uid())
$$;

grant execute on function public.is_admin() to authenticated;
grant execute on function public.current_member_id() to authenticated;

-- Row-level security ----------------------------------------------------------------

alter table public.members enable row level security;
alter table public.member_secrets enable row level security;
alter table public.admins enable row level security;

-- members: own row, or everything for an admin.
create policy members_select on public.members
  for select to authenticated
  using (auth_user_id = (select auth.uid()) or (select public.is_admin()));

-- Admins deactivate (A4), rename and set terms. They never insert: adding a member must go
-- through invite-member so the invite email is sent (A1). Members update nothing directly —
-- an own-row update policy would let an inactive member set themselves active.
create policy members_update_admin on public.members
  for update to authenticated
  using ((select public.is_admin()))
  with check ((select public.is_admin()));

-- member_secrets: own row only. Not even admins read secrets from the client.
create policy member_secrets_select_own on public.member_secrets
  for select to authenticated
  using (member_id = (select public.current_member_id()));

create policy admins_select on public.admins
  for select to authenticated
  using ((select public.is_admin()));

revoke all on public.members, public.member_secrets, public.admins from anon, authenticated;
grant select on public.members to authenticated;
grant update (full_name, status, expires_at) on public.members to authenticated;
grant select on public.member_secrets to authenticated;
grant select on public.admins to authenticated;

-- service_role is the server side: invite-member (gate 2) and the database tests' setup.
-- This image's default ACL gives it no DML on new tables, so it is granted here, like
-- everyone else, rather than assumed.
grant select, insert, update, delete on public.members, public.member_secrets, public.admins
  to service_role;
