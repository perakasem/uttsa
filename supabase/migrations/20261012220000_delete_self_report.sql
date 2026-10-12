-- delete_self_report: a member removes one of their own self-reported redemptions from
-- their history, at any time (product request, 2026-10-12; beyond PRD M6's undo).
--
-- Only self-reports: the member made them by tapping "Redeemed", so the member may take
-- them back. Scans and manual lookups were verified at the till and stay in the log. This
-- is separate from undo_self_report, which keeps its 10-minute window on the bill screen.
-- A removed self-report leaves the admin counts and the export with it, bill included.

create function public.delete_self_report(p_redemption_id uuid)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  delete from public.redemptions
  where id = p_redemption_id
    and member_id = (select public.current_member_id())
    and method = 'self_reported';

  if not found then
    raise exception 'no self-report of yours to delete' using errcode = 'PT404';
  end if;
end;
$$;

revoke all on function public.delete_self_report(uuid) from public, anon;
grant execute on function public.delete_self_report(uuid) to authenticated;
