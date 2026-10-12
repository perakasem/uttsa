-- The daily "members pending approval" email (PRD A7). At 6 pm Toronto time, if any
-- membership request is still pending, one email to the organisers' inbox says how many and
-- where to answer them. Nothing is sent on a day with none.
--
-- Sent from Postgres, not an Edge Function (CLAUDE.md: invite-member is the only one):
-- pg_cron runs it, pg_net posts to Resend's HTTP API. pg_cron runs in UTC, so the job runs
-- hourly and acts only in Toronto's 18:00 hour, which keeps it at 6 pm across daylight
-- saving.
--
-- Configuration is in Supabase Vault, not code, so it changes without a deploy:
--   digest_recipient   who gets it (set here: thaisa.uoft@gmail.com)
--   resend_api_key     Resend API key           \
--   digest_from        sender, a Resend-verified \  set by hand in production; see
--                      address                    /  ARCHITECTURE "Admin for the sprint"
--   app_url            the app's origin, for the /
--                      link (optional)
-- Without the key or sender, nothing is sent (the local stack has neither).

create extension if not exists pg_cron;
create extension if not exists pg_net with schema extensions;

select vault.create_secret('thaisa.uoft@gmail.com', 'digest_recipient', 'Who gets the daily pending-requests email');

-- What the email says at `p_now`: null outside Toronto's 18:00 hour or with nothing pending.
-- Separate from sending, so it can be tested at any time of day.
create function private.pending_digest(p_now timestamptz default now())
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_pending int;
  v_url text;
begin
  if extract(hour from p_now at time zone 'America/Toronto') <> 18 then
    return null;
  end if;

  select count(*) into v_pending from public.membership_requests where status = 'pending';
  if v_pending = 0 then
    return null;
  end if;

  select decrypted_secret into v_url from vault.decrypted_secrets where name = 'app_url';

  return jsonb_build_object(
    'subject',
    case when v_pending = 1 then '1 member is pending approval' else v_pending || ' members are pending approval' end,
    'text',
    case when v_pending = 1 then '1 membership request is' else v_pending || ' membership requests are' end
      || ' waiting for approval.' || E'\n\n'
      || 'Review them under Requests in UTTSA Rewards admin'
      || coalesce(': ' || rtrim(v_url, '/') || '/admin/requests', '.')
  );
end;
$$;

-- Sends today's digest if there is one. Returns what it did: 'nothing' (wrong hour or none
-- pending), 'unconfigured' (no Resend key or sender in Vault), or 'sent' (handed to pg_net,
-- which posts it after the transaction commits; its reply lands in net._http_response).
create function private.send_pending_digest(p_now timestamptz default now())
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_digest jsonb := private.pending_digest(p_now);
  v_key text;
  v_from text;
  v_to text;
begin
  if v_digest is null then
    return 'nothing';
  end if;

  select
    max(decrypted_secret) filter (where name = 'resend_api_key'),
    max(decrypted_secret) filter (where name = 'digest_from'),
    max(decrypted_secret) filter (where name = 'digest_recipient')
  into v_key, v_from, v_to
  from vault.decrypted_secrets
  where name in ('resend_api_key', 'digest_from', 'digest_recipient');

  if v_key is null or v_from is null or v_to is null then
    return 'unconfigured';
  end if;

  perform net.http_post(
    url := 'https://api.resend.com/emails',
    headers := jsonb_build_object('Authorization', 'Bearer ' || v_key, 'Content-Type', 'application/json'),
    body := jsonb_build_object('from', v_from, 'to', jsonb_build_array(v_to)) || v_digest
  );
  return 'sent';
end;
$$;

-- Hourly, on the hour; it acts only in Toronto's 18:00 hour.
select cron.schedule('pending-requests-digest', '0 * * * *', $$select private.send_pending_digest()$$);
