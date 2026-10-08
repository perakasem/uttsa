-- The first admin (ARCHITECTURE "Auth": "Seed the first admin in a migration").
--
-- `admins` is keyed by auth user id, and that user does not exist when this migration runs
-- against a fresh project. So instead of inserting a row, this grants admin to the address
-- when an account for it exists *and has proved control of it*. Every later admin is added
-- by an existing admin.
--
-- Confirmation is the whole security property. An account can exist with an unconfirmed
-- email (password sign-up is still reachable on GoTrue until gate 2 closes it), and
-- granting admin on insert alone would hand the role to whoever typed the address first.
-- Google sign-in and a redeemed magic link both set `email_confirmed_at`.

create function private.grant_first_admin()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if lower(new.email) = 'thaisa.uoft@gmail.com' and new.email_confirmed_at is not null then
    insert into public.admins (auth_user_id) values (new.id) on conflict do nothing;
  end if;
  return new;
end;
$$;

create trigger grant_first_admin
  after insert or update of email, email_confirmed_at on auth.users
  for each row execute function private.grant_first_admin();

-- The account may already exist when this runs (a project that signed in before the push).
insert into public.admins (auth_user_id)
select id from auth.users
where lower(email) = 'thaisa.uoft@gmail.com' and email_confirmed_at is not null
on conflict do nothing;
