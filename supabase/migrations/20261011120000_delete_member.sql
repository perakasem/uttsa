-- delete_member: the roster's Delete action (admin request, beyond the PRD).
--
-- A member with no redemptions is deleted outright: a typo'd invite or a test row has
-- nothing worth keeping. A member with redemptions is never deleted, because the log must
-- keep naming who redeemed (PRD "Logging"); instead their membership ends now, so the card
-- fails as expired on the next scan and Renew on the roster can bring them back. Returns
-- which of the two happened: 'deleted' or 'expired'.
--
-- Renaming, deactivating and renewing need no function: admins already update full_name,
-- status and expires_at under members_update_admin. Deleting does, because no client role
-- has delete on members, and the redemptions check and the delete must be one step.

create function public.delete_member(p_member_id uuid)
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if not public.is_admin() then
    raise exception 'admins only' using errcode = 'PT403';
  end if;

  -- The row lock conflicts with the key-share lock a redemption insert takes on its
  -- member, so a scan landing mid-delete waits, and is then counted below or fails on a
  -- member that no longer exists. Never a redemption orphaned by a delete.
  perform 1 from public.members where id = p_member_id for update;
  if not found then
    raise exception 'member not found' using errcode = 'PT404';
  end if;

  if exists (select 1 from public.redemptions where member_id = p_member_id) then
    update public.members
    set expires_at = now()
    where id = p_member_id and (expires_at is null or expires_at > now());
    return 'expired';
  end if;

  -- member_secrets goes with it (on delete cascade). The auth account, if setup bound one,
  -- stays: with no member row it signs in to "not a member yet", and adding the same
  -- email again binds it to the new row (invite-member's existing-account path).
  delete from public.members where id = p_member_id;
  return 'deleted';
end;
$$;

revoke all on function public.delete_member(uuid) from public, anon;
grant execute on function public.delete_member(uuid) to authenticated;
