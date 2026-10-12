-- delete_redemption: the Redemption log's Delete (admin request, beyond the PRD), for an
-- entry that should not count: a test scan, a mistaken manual lookup, a duplicate.
--
-- Through a function because no client role may write `redemptions` at all (CLAUDE.md hard
-- rule 2): admins get this one act, on one row, and nothing more. Any entry, rejected
-- scans included; it leaves the counts, the weekly view, the export and the member's
-- history with it, bill included. There is no undo.

create function public.delete_redemption(p_redemption_id uuid)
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

  delete from public.redemptions where id = p_redemption_id;
  if not found then
    raise exception 'no such redemption' using errcode = 'PT404';
  end if;
end;
$$;

revoke all on function public.delete_redemption(uuid) from public, anon;
grant execute on function public.delete_redemption(uuid) to authenticated;
