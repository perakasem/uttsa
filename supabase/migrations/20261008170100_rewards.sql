-- Partners, rewards, redemptions, and the six functions (ARCHITECTURE "Functions").
--
-- One module, one file, so it reads as the rewards half and the portal can leave it behind.
--
-- Trust boundary: the browser talks to Postgres directly, so everything a partner or member
-- must not be able to forge happens in a security definer function below. Every function
-- pins `search_path = ''` and schema-qualifies every name, so a caller cannot shadow
-- `public.members` or `extensions.hmac` with an object of their own.
--
-- Errors use PostgREST's PTxxx SQLSTATEs, which set the HTTP status directly:
--   PT401 bad or revoked partner token      PT403 not allowed (not admin, not active)
--   PT404 not found, or not yours           PT422 bad input
--   PT429 manual lookup rate limit
-- "Not yours" is PT404, not PT403, so a member cannot probe which redemption ids exist.

create type public.redemption_method as enum ('scan', 'manual', 'self_reported');
create type public.redemption_result as enum ('valid', 'expired_code', 'inactive_member', 'unrecognised');

-- What the scanner gets back. Deliberately four fields: never the email, secret or id.
create type public.scan_verdict as (
  result public.redemption_result,
  member_name text,
  reward_title text,
  repeat boolean
);

create table public.partners (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  -- SHA-256 hex of the raw link token. The raw token exists only in the URL fragment the
  -- admin hands over; create_partner_link returns it once and never stores it. Null until
  -- the first link is generated.
  link_token_hash text unique check (link_token_hash ~ '^[0-9a-f]{64}$'),
  -- The first 12 hex characters of the hash: enough to tell this partner's links apart,
  -- useless for forging one. Admins see this; nobody sees the hash. Redemptions record the
  -- same fingerprint, so the log says which link performed each scan (PRD "Logging").
  link_fingerprint text generated always as (left(link_token_hash, 12)) stored,
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table public.rewards (
  id uuid primary key default gen_random_uuid(),
  partner_id uuid not null references public.partners (id),
  title text not null check (length(trim(title)) > 0),
  terms text,
  -- Plain text, not an enum: one-time rewards must be addable without a migration (PRD
  -- "Out of scope"). Nothing branches on it yet.
  type text not null default 'flat_discount',
  active boolean not null default true
);

-- "The reward active at that partner at scan time" (PRD "Logging") is only well defined if
-- there is at most one. Enforced here rather than by picking one in verify_scan.
create unique index rewards_one_active_per_partner on public.rewards (partner_id) where active;

create table public.redemptions (
  id uuid primary key default gen_random_uuid(),
  -- Null when the code was unrecognised (PRD "Logging").
  member_id uuid references public.members (id),
  partner_id uuid not null references public.partners (id),
  reward_id uuid references public.rewards (id),
  created_at timestamptz not null default now(),
  method public.redemption_method not null,
  result public.redemption_result not null,
  -- Which partner link performed the scan or lookup (PRD "Logging": "Partner link"). Kept
  -- per row because a link is replaced on regeneration: without it, scans made through a
  -- leaked link could not be told apart from the partner's own after the fact. Null only
  -- for self-reports, which no link performs.
  link_fingerprint text check (link_fingerprint ~ '^[0-9a-f]{12}$'),
  -- CAD (CLAUDE.md "Money"). Entered by the member after the fact (L4).
  bill_amount numeric(10, 2) check (bill_amount > 0),
  bill_reported_at timestamptz,
  check ((bill_amount is null) = (bill_reported_at is null)),
  -- A self-report is the member's own claim that a discount was honoured: always theirs,
  -- always valid.
  check (method <> 'self_reported' or (result = 'valid' and member_id is not null)),
  check ((method = 'self_reported') = (link_fingerprint is null))
);

create index redemptions_member_created on public.redemptions (member_id, created_at desc);
create index redemptions_partner_created on public.redemptions (partner_id, created_at desc);

-- Gate 5: the card subscribes to inserts on its own redemptions. Realtime applies RLS, so
-- a member only ever receives their own rows.
alter publication supabase_realtime add table public.redemptions;

-- Internal helpers --------------------------------------------------------------------
--
-- In `private`, which PostgREST does not expose and no client role can use. In `public`
-- they would be published as RPC endpoints — and `member_is_current`, which takes a
-- `members` row, as a computed column on `members` — guarded only by a missing grant.

create schema private;
revoke all on schema private from public;

-- The SQL twin of src/lib/code.ts `sign`. Both are tested against tests/vectors/code.json.
create function public.sign_code(p_secret bytea, p_member_code text, p_window bigint)
returns text
language sql
immutable
strict
set search_path = ''
as $$
  select left(
    encode(
      extensions.hmac(convert_to(p_member_code || ':' || p_window::text, 'UTF8'), p_secret, 'sha256'),
      'hex'
    ),
    16
  )
$$;

create function private.token_hash(p_token text)
returns text
language sql
immutable
set search_path = ''
as $$
  select encode(extensions.digest(convert_to(coalesce(p_token, ''), 'UTF8'), 'sha256'), 'hex')
$$;

create function private.partner_for_token(p_partner_token text)
returns uuid
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_partner_id uuid;
begin
  select id into v_partner_id
  from public.partners
  where active
    and link_token_hash = private.token_hash(p_partner_token);

  if v_partner_id is null then
    raise exception 'invalid partner link' using errcode = 'PT401';
  end if;
  return v_partner_id;
end;
$$;

create function private.active_reward(p_partner_id uuid)
returns public.rewards
language sql
stable
security definer
set search_path = ''
as $$
  select * from public.rewards where partner_id = p_partner_id and active
$$;

create function private.member_is_current(p_member public.members)
returns boolean
language sql
stable
set search_path = ''
as $$
  select p_member.status = 'active'
     and (p_member.expires_at is null or p_member.expires_at > now())
$$;

-- Shared tail of verify_scan and lookup_member: given a decided result, apply the repeat
-- rule, write the row, and shape the verdict.
--
-- Repeat rule: a valid redemption at the same partner for the same member within 60
-- seconds of the last valid one is flagged, not logged twice (PRD "Same code scanned twice
-- in a minute"). Scans and manual lookups both count as "the last valid one" — a member
-- whose scan failed over to manual lookup and then scanned again got one discount, not
-- two. Self-reports do not: they are the member's own record, uncapped by decision 4.
--
-- The advisory lock makes check-then-insert atomic per (member, partner): two tills
-- scanning the same card at once cannot both see "no recent row" and both insert.
create function private.record_verdict(
  p_partner_id uuid,
  p_link_fingerprint text,
  p_member public.members,
  p_result public.redemption_result,
  p_method public.redemption_method,
  p_dedupe boolean
)
returns public.scan_verdict
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_reward public.rewards := private.active_reward(p_partner_id);
  v_verdict public.scan_verdict;
begin
  v_verdict.result := p_result;
  v_verdict.repeat := false;

  if p_result = 'valid' then
    v_verdict.member_name := p_member.full_name;
    v_verdict.reward_title := v_reward.title;

    perform pg_advisory_xact_lock(hashtextextended(p_member.id::text || ':' || p_partner_id::text, 0));
    v_verdict.repeat := exists (
      select 1 from public.redemptions
      where member_id = p_member.id
        and partner_id = p_partner_id
        and result = 'valid'
        and method in ('scan', 'manual')
        and created_at > now() - interval '60 seconds'
    );
    if v_verdict.repeat and p_dedupe then
      return v_verdict;
    end if;
  end if;

  -- Rejected scans are rows too: rejections are the fraud signal (PRD "Logging"). They get
  -- no name and no reward title back — a forged code must not learn whose card it forged.
  insert into public.redemptions (member_id, partner_id, reward_id, method, result, link_fingerprint)
  values (
    case when p_result = 'unrecognised' then null else p_member.id end,
    p_partner_id,
    v_reward.id,
    p_method,
    p_result,
    p_link_fingerprint
  );
  return v_verdict;
end;
$$;

-- Partner functions (anonymous scanner) --------------------------------------------------

-- How far back a correctly signed code is recognised as "expired" rather than
-- "unrecognised": one day. Telling staff "ask them to reopen the app" for yesterday's
-- screenshot is more useful than "not a UTTSA code". Costs at most 2,880 HMACs, and only
-- for a code whose member exists and whose signature already failed the live windows.
create function public.verify_scan(p_code text, p_partner_token text)
returns public.scan_verdict
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  c_expired_lookback constant int := 2880;
  v_partner_id uuid := private.partner_for_token(p_partner_token);
  v_link text := left(private.token_hash(p_partner_token), 12);
  v_parts text[];
  v_member public.members;
  v_secret bytea;
  v_sig text;
  v_window bigint := floor(extract(epoch from now()) / 30)::bigint;
begin
  v_parts := string_to_array(trim(coalesce(p_code, '')), '.');

  if array_length(v_parts, 1) is distinct from 3
     or v_parts[1] <> 'v1'
     or v_parts[3] !~ '^[0-9a-f]{16}$' then
    return private.record_verdict(v_partner_id, v_link, null, 'unrecognised', 'scan', true);
  end if;

  select * into v_member from public.members where member_code = v_parts[2];
  select secret into v_secret from public.member_secrets where member_id = v_member.id;
  if v_member.id is null or v_secret is null then
    return private.record_verdict(v_partner_id, v_link, null, 'unrecognised', 'scan', true);
  end if;

  v_sig := v_parts[3];

  if not exists (
    select 1 from generate_series(v_window - 1, v_window + 1) as w
    where public.sign_code(v_secret, v_member.member_code, w) = v_sig
  ) then
    if exists (
      select 1 from generate_series(v_window - c_expired_lookback, v_window - 2) as w
      where public.sign_code(v_secret, v_member.member_code, w) = v_sig
    ) then
      return private.record_verdict(v_partner_id, v_link, v_member, 'expired_code', 'scan', true);
    end if;
    return private.record_verdict(v_partner_id, v_link, null, 'unrecognised', 'scan', true);
  end if;

  if not private.member_is_current(v_member) then
    return private.record_verdict(v_partner_id, v_link, v_member, 'inactive_member', 'scan', true);
  end if;

  return private.record_verdict(v_partner_id, v_link, v_member, 'valid', 'scan', true);
end;
$$;

-- Manual fallback (P5). Same checks minus the signature, so the only defence against
-- enumerating member codes is the rate limit: 10 calls per partner per minute.
--
-- Every call logs a row, repeats included (`p_dedupe = false`), and the limit counts those
-- rows — so the limit counts calls, not distinct members, with no extra table. A repeat
-- still comes back flagged so the till can say "already redeemed a moment ago". A refused
-- call raises before logging, so being refused does not extend the lockout.
create function public.lookup_member(p_member_code text, p_partner_token text)
returns public.scan_verdict
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  c_limit constant int := 10;
  v_partner_id uuid := private.partner_for_token(p_partner_token);
  v_link text := left(private.token_hash(p_partner_token), 12);
  v_member public.members;
begin
  -- Serialise lookups per partner so eleven simultaneous calls cannot all count ten.
  perform pg_advisory_xact_lock(hashtextextended('lookup:' || v_partner_id::text, 0));
  if (
    select count(*) from public.redemptions
    where partner_id = v_partner_id
      and method = 'manual'
      and created_at > now() - interval '60 seconds'
  ) >= c_limit then
    raise exception 'too many manual lookups; try again in a minute' using errcode = 'PT429';
  end if;

  select * into v_member from public.members where member_code = upper(trim(coalesce(p_member_code, '')));
  if v_member.id is null then
    return private.record_verdict(v_partner_id, v_link, null, 'unrecognised', 'manual', false);
  end if;
  if not private.member_is_current(v_member) then
    return private.record_verdict(v_partner_id, v_link, v_member, 'inactive_member', 'manual', false);
  end if;
  return private.record_verdict(v_partner_id, v_link, v_member, 'valid', 'manual', false);
end;
$$;

-- Member functions --------------------------------------------------------------------

create function public.self_report(p_partner_id uuid)
returns uuid
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_member public.members;
  v_id uuid;
begin
  select * into v_member from public.members where auth_user_id = (select auth.uid());
  if v_member.id is null then
    raise exception 'not a member' using errcode = 'PT403';
  end if;
  -- A self-report is logged `valid`; an inactive member's claim is not.
  if not private.member_is_current(v_member) then
    raise exception 'membership is not active' using errcode = 'PT403';
  end if;
  if not exists (select 1 from public.partners where id = p_partner_id and active) then
    raise exception 'partner not found' using errcode = 'PT404';
  end if;

  insert into public.redemptions (member_id, partner_id, reward_id, method, result)
  values (v_member.id, p_partner_id, (private.active_reward(p_partner_id)).id, 'self_reported', 'valid')
  returning id into v_id;
  return v_id;
end;
$$;

create function public.undo_self_report(p_redemption_id uuid)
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
    and method = 'self_reported'
    and created_at > now() - interval '10 minutes';

  if not found then
    raise exception 'nothing to undo' using errcode = 'PT404';
  end if;
end;
$$;

-- Sets or corrects the bill on the caller's own valid redemption.
create function public.report_bill(p_redemption_id uuid, p_amount numeric)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if p_amount is null or p_amount <= 0 or p_amount >= 100000000 or p_amount <> round(p_amount, 2) then
    raise exception 'amount must be a positive CAD value with at most two decimals' using errcode = 'PT422';
  end if;

  update public.redemptions
  set bill_amount = p_amount, bill_reported_at = now()
  where id = p_redemption_id
    and member_id = (select public.current_member_id())
    and result = 'valid';

  if not found then
    raise exception 'redemption not found' using errcode = 'PT404';
  end if;
end;
$$;

-- Admin functions ---------------------------------------------------------------------

-- Replacing the hash revokes the old link in the same statement: there is one live link per
-- partner, and "generate" and "revoke" are the same act. 32 random bytes, base64url, so the
-- token survives a URL fragment untouched.
create function public.create_partner_link(p_partner_id uuid)
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_token text;
begin
  if not public.is_admin() then
    raise exception 'admins only' using errcode = 'PT403';
  end if;

  v_token := rtrim(translate(encode(extensions.gen_random_bytes(32), 'base64'), '+/', '-_'), '=');

  update public.partners
  set link_token_hash = private.token_hash(v_token)
  where id = p_partner_id;

  if not found then
    raise exception 'partner not found' using errcode = 'PT404';
  end if;
  return v_token;
end;
$$;

-- Row-level security ----------------------------------------------------------------

alter table public.partners enable row level security;
alter table public.rewards enable row level security;
alter table public.redemptions enable row level security;

-- partners: members see active partners; admins see all. The column grant below is what
-- keeps `link_token_hash` out of every client query, admin included.
create policy partners_select on public.partners
  for select to authenticated
  using (active or (select public.is_admin()));

create policy partners_insert_admin on public.partners
  for insert to authenticated
  with check ((select public.is_admin()));

create policy partners_update_admin on public.partners
  for update to authenticated
  using ((select public.is_admin()))
  with check ((select public.is_admin()));

-- rewards: members see active rewards at active partners; admins see all.
create policy rewards_select on public.rewards
  for select to authenticated
  using (
    (active and exists (select 1 from public.partners p where p.id = partner_id and p.active))
    or (select public.is_admin())
  );

create policy rewards_insert_admin on public.rewards
  for insert to authenticated
  with check ((select public.is_admin()));

create policy rewards_update_admin on public.rewards
  for update to authenticated
  using ((select public.is_admin()))
  with check ((select public.is_admin()));

-- redemptions: read-only from every client. Writes happen only inside the functions above
-- (CLAUDE.md hard rule 2). There is no insert, update or delete policy, and no grant.
create policy redemptions_select on public.redemptions
  for select to authenticated
  using (member_id = (select public.current_member_id()) or (select public.is_admin()));

revoke all on public.partners, public.rewards, public.redemptions from anon, authenticated;
grant select (id, name, active, created_at, link_fingerprint) on public.partners to authenticated;
grant insert (name, active), update (name, active) on public.partners to authenticated;
grant select on public.rewards to authenticated;
grant insert (partner_id, title, terms, type, active), update (title, terms, type, active)
  on public.rewards to authenticated;
grant select on public.redemptions to authenticated;

-- service_role: full control of partners and rewards; redemptions it may read and
-- annotate but not delete, so even server code cannot quietly shrink the log.
grant select, insert, update, delete on public.partners, public.rewards to service_role;
grant select, insert, update on public.redemptions to service_role;

-- Function grants. sign_code is service_role only, for the shared-vector test; it is
-- pure, but a client has no business calling it.
grant execute on function public.sign_code(bytea, text, bigint) to service_role;
grant execute on function public.verify_scan(text, text) to anon, authenticated;
grant execute on function public.lookup_member(text, text) to anon, authenticated;
grant execute on function public.self_report(uuid) to authenticated;
grant execute on function public.undo_self_report(uuid) to authenticated;
grant execute on function public.report_bill(uuid, numeric) to authenticated;
grant execute on function public.create_partner_link(uuid) to authenticated;
