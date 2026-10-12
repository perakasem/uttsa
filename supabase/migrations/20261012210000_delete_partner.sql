-- delete_partner: the Partners screen's Delete (admin request, beyond the PRD), as
-- delete_member is for the roster.
--
-- A partner nobody has redeemed at is deleted outright, with its rewards (their tiers go
-- with them, on delete cascade). One with redemptions is never deleted, because the log must
-- keep naming where people redeemed (PRD "Logging"); it is deactivated instead, which is the
-- other action on that screen: it leaves /rewards, its scanner link stops verifying, and
-- members' history still shows it. Returns which happened: 'deleted' or 'deactivated'.
--
-- Deactivating and reactivating need no function: admins already update `active` on
-- partners (partners_update_admin).

create function public.delete_partner(p_partner_id uuid)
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

  -- As delete_member: the row lock makes a scan landing mid-delete wait, then either count
  -- below or fail on a partner that no longer exists. Never a redemption orphaned.
  perform 1 from public.partners where id = p_partner_id for update;
  if not found then
    raise exception 'partner not found' using errcode = 'PT404';
  end if;

  if exists (select 1 from public.redemptions where partner_id = p_partner_id) then
    update public.partners set active = false where id = p_partner_id;
    return 'deactivated';
  end if;

  delete from public.rewards where partner_id = p_partner_id;
  delete from public.partners where id = p_partner_id;
  return 'deleted';
end;
$$;

revoke all on function public.delete_partner(uuid) from public, anon;
grant execute on function public.delete_partner(uuid) to authenticated;
