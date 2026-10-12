-- delete_member also deletes the member's sign-in account (revises 20261011120000).
--
-- Keeping the auth account after its member row was deleted left the Google account the
-- member had connected attached to it. Supabase lets a Google account belong to one user
-- only, so the person could never connect that Google account again: not under the same
-- email, and not under a new one after asking to join (/setup says it is already in use).
-- Deleting the account (its identities and sessions go with it) frees the Google account,
-- and someone added or approved again simply gets a fresh invite.
--
-- Except an admin's account: that is their admin access, and their Google stays theirs.
-- A member with redemptions is still never deleted (they are expired instead, as before),
-- so their account stays with their row.

create or replace function public.delete_member(p_member_id uuid)
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_account uuid;
begin
  if not public.is_admin() then
    raise exception 'admins only' using errcode = 'PT403';
  end if;

  -- The row lock conflicts with the key-share lock a redemption insert takes on its
  -- member, so a scan landing mid-delete waits, and is then counted below or fails on a
  -- member that no longer exists. Never a redemption orphaned by a delete.
  select auth_user_id into v_account from public.members where id = p_member_id for update;
  if not found then
    raise exception 'member not found' using errcode = 'PT404';
  end if;

  if exists (select 1 from public.redemptions where member_id = p_member_id) then
    update public.members
    set expires_at = now()
    where id = p_member_id and (expires_at is null or expires_at > now());
    return 'expired';
  end if;

  -- member_secrets goes with it (on delete cascade).
  delete from public.members where id = p_member_id;

  if v_account is not null and not exists (select 1 from public.admins where auth_user_id = v_account) then
    delete from auth.users where id = v_account;
  end if;

  return 'deleted';
end;
$$;

-- Accounts already left behind by the old delete_member: no roster row, not an admin. Each
-- is a deleted member's account, holding on to its Google.
delete from auth.users u
where not exists (select 1 from public.members m where m.auth_user_id = u.id or m.email = lower(u.email))
  and not exists (select 1 from public.admins a where a.auth_user_id = u.id);
