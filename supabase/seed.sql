-- Local seed, applied by `supabase db reset` after the migrations. Never pushed: `supabase db
-- push` does not run seeds, and nothing here may be needed by the hosted project.
--
-- BUILD_PLAN gate 1: one admin, two partners with a reward each, three members (active,
-- inactive, expired). Fixed ids and codes so a developer can find them by eye. Secrets are
-- not fixed: the members trigger generates them, as it will in production.
--
-- Every name, offer and email here is deliberately fake-looking. The design prototype's
-- partner names, offers and member names are arbitrary placeholders and must not leak into
-- the app, the seed, or any test — real partners and rewards are entered by an admin.
--
-- The database tests do not depend on any of this. They create their own rows, because the
-- local database is not reset between runs.

-- Admin --------------------------------------------------------------------------------
-- An auth user with an email identity, so "send magic link" to admin@uttsa.test signs in
-- locally (Mailpit catches it at http://127.0.0.1:54324). The empty-string token columns
-- are required: GoTrue scans them into Go strings and fails on NULL.
insert into auth.users (
  instance_id, id, aud, role, email, email_confirmed_at,
  raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
  confirmation_token, recovery_token, email_change_token_new, email_change
) values (
  '00000000-0000-0000-0000-000000000000',
  'a0000000-0000-4000-8000-000000000001',
  'authenticated', 'authenticated', 'admin@uttsa.test', now(),
  '{"provider":"email","providers":["email"]}', '{}', now(), now(),
  '', '', '', ''
);

insert into auth.identities (provider_id, user_id, identity_data, provider, created_at, updated_at)
values (
  'a0000000-0000-4000-8000-000000000001',
  'a0000000-0000-4000-8000-000000000001',
  '{"sub":"a0000000-0000-4000-8000-000000000001","email":"admin@uttsa.test","email_verified":true}',
  'email', now(), now()
);

insert into public.admins (auth_user_id) values ('a0000000-0000-4000-8000-000000000001');

-- Partners and rewards ----------------------------------------------------------------
-- Scanner links for local use: /scan#dev-partner-a and /scan#dev-partner-b. Only the
-- hash is stored, exactly as create_partner_link stores it.
insert into public.partners (id, name, category, link_token_hash) values
  ('b0000000-0000-4000-8000-000000000001', 'Seed Partner A', 'Seed category A',
    encode(extensions.digest(convert_to('dev-partner-a', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000002', 'Seed Partner B', 'Seed category B',
    encode(extensions.digest(convert_to('dev-partner-b', 'UTF8'), 'sha256'), 'hex'));

-- A is a flat discount; B is tiered, so both shapes render locally.
insert into public.rewards (id, partner_id, title, terms) values
  ('d0000000-0000-4000-8000-000000000001', 'b0000000-0000-4000-8000-000000000001',
    'Seed reward A', '{"Seed term A"}'),
  ('d0000000-0000-4000-8000-000000000002', 'b0000000-0000-4000-8000-000000000002',
    'Seed reward B', '{"Seed term B1","Seed term B2"}');

insert into public.reward_tiers (reward_id, min_spend, discount_percent) values
  ('d0000000-0000-4000-8000-000000000001', 0, 10),
  ('d0000000-0000-4000-8000-000000000002', 0, 10),
  ('d0000000-0000-4000-8000-000000000002', 20, 15);

-- Members ------------------------------------------------------------------------------
-- No auth users: these three exist to be scanned and looked up. Signing in as a member is
-- gate 2's flow.
insert into public.members (id, member_code, full_name, email, status, expires_at) values
  ('c0000000-0000-4000-8000-000000000001', 'M-A2C4E', 'Seed Active', 'active@uttsa.test', 'active', null),
  ('c0000000-0000-4000-8000-000000000002', 'M-B3D5F', 'Seed Inactive', 'inactive@uttsa.test', 'inactive', null),
  ('c0000000-0000-4000-8000-000000000003', 'M-C4E6G', 'Seed Expired', 'expired@uttsa.test', 'active', now() - interval '1 day');
