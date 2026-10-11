-- Local seed, applied by `supabase db reset` after the migrations. Never pushed: `supabase db
-- push` does not run seeds, and nothing here may be needed by the hosted project.
--
-- BUILD_PLAN gate 1 asks for one admin, two partners with a reward each and three members
-- (active, inactive, expired); there are eight partners, each a different shape for UI
-- review. Fixed ids and codes so a developer can find them by eye. Secrets are not fixed: the members trigger generates them, as it will in production.
--
-- Partner names and terms read like real ones, for UI review, but are invented: none is a
-- real business, and none is from the design prototype, whose partner names, offers and
-- member names are arbitrary placeholders that must not leak into the app, the seed, or
-- any test. Real partners and rewards are entered by an admin. Emails stay fake-looking.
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
-- Eight, for UI/UX review: each one exercises a different shape a screen must handle,
-- listed by the last digit of its id. Scanner links for local use: /scan#dev-partner-1
-- through /scan#dev-partner-8.
-- Only the hash is stored, exactly as create_partner_link stores it.
--
--   1  flat 10%, one short term                    the baseline
--   2  two tiers (10% / 15% from $20), two terms   the common tiered case
--   3  long name and category, flat 15%, 3 terms   wrapping in every list
--   4  no category, three tiers (5 / 10 / 15%)     the widest tier line
--   5  flat 5%, no terms                           no terms toggle
--   6  two tiers (15% / 20% from $30)              a high minimum spend
--   7  no reward yet                               hidden from members, "No reward" in admin
--   8  inactive, flat 20%                          hidden from members, inactive in admin
insert into public.partners (id, name, category, active, link_token_hash) values
  ('b0000000-0000-4000-8000-000000000001', 'Bangrak Dessert Bar', 'Dessert café', true,
    encode(extensions.digest(convert_to('dev-partner-1', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000002', 'Maple & Lemongrass', 'Restaurant', true,
    encode(extensions.digest(convert_to('dev-partner-2', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000003', 'Chao Phraya Riverside Noodle House & Late-Night Kitchen',
    'Restaurant · late-night dining near College Street', true,
    encode(extensions.digest(convert_to('dev-partner-3', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000004', 'Sukhumvit Mart', null, true,
    encode(extensions.digest(convert_to('dev-partner-4', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000005', 'Kanom Corner', 'Bakery', true,
    encode(extensions.digest(convert_to('dev-partner-5', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000006', 'Lanna Hot Pot', 'Hot pot', true,
    encode(extensions.digest(convert_to('dev-partner-6', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000007', 'Siam Study Café', 'Café', true,
    encode(extensions.digest(convert_to('dev-partner-7', 'UTF8'), 'sha256'), 'hex')),
  ('b0000000-0000-4000-8000-000000000008', 'Orchid Print Shop', 'Printing', false,
    encode(extensions.digest(convert_to('dev-partner-8', 'UTF8'), 'sha256'), 'hex'));

-- Titles as rewardTitle (src/lib/offer.ts) builds them when an admin saves. Partner 7 has
-- no reward row.
insert into public.rewards (id, partner_id, title, terms) values
  ('d0000000-0000-4000-8000-000000000001', 'b0000000-0000-4000-8000-000000000001',
    '10% off', '{"Dine-in and takeaway"}'),
  ('d0000000-0000-4000-8000-000000000002', 'b0000000-0000-4000-8000-000000000002',
    '10% under $20, 15% from $20', '{"Dine-in only","Not valid with other offers"}'),
  ('d0000000-0000-4000-8000-000000000003', 'b0000000-0000-4000-8000-000000000003',
    '15% off', '{"One discount per table","Not valid on public holidays or during special events, including Songkran and Loy Krathong weekends","Excludes alcohol"}'),
  ('d0000000-0000-4000-8000-000000000004', 'b0000000-0000-4000-8000-000000000004',
    '5% under $20, 10% from $20, 15% from $50', '{"Excludes rice sacks and other bulk items"}'),
  ('d0000000-0000-4000-8000-000000000005', 'b0000000-0000-4000-8000-000000000005',
    '5% off', '{}'),
  ('d0000000-0000-4000-8000-000000000006', 'b0000000-0000-4000-8000-000000000006',
    '15% under $30, 20% from $30', '{"Dine-in only","Valid Monday to Thursday"}'),
  ('d0000000-0000-4000-8000-000000000008', 'b0000000-0000-4000-8000-000000000008',
    '20% off', '{"Student orders only"}');

insert into public.reward_tiers (reward_id, min_spend, discount_percent) values
  ('d0000000-0000-4000-8000-000000000001', 0, 10),
  ('d0000000-0000-4000-8000-000000000002', 0, 10),
  ('d0000000-0000-4000-8000-000000000002', 20, 15),
  ('d0000000-0000-4000-8000-000000000003', 0, 15),
  ('d0000000-0000-4000-8000-000000000004', 0, 5),
  ('d0000000-0000-4000-8000-000000000004', 20, 10),
  ('d0000000-0000-4000-8000-000000000004', 50, 15),
  ('d0000000-0000-4000-8000-000000000005', 0, 5),
  ('d0000000-0000-4000-8000-000000000006', 0, 15),
  ('d0000000-0000-4000-8000-000000000006', 30, 20),
  ('d0000000-0000-4000-8000-000000000008', 0, 20);

-- Members ------------------------------------------------------------------------------
-- No auth users: these three exist to be scanned and looked up. Signing in as a member is
-- gate 2's flow.
insert into public.members (id, member_code, full_name, email, status, expires_at) values
  ('c0000000-0000-4000-8000-000000000001', 'M-A2C4E', 'Seed Active', 'active@uttsa.test', 'active', null),
  ('c0000000-0000-4000-8000-000000000002', 'M-B3D5F', 'Seed Inactive', 'inactive@uttsa.test', 'inactive', null),
  ('c0000000-0000-4000-8000-000000000003', 'M-C4E6G', 'Seed Expired', 'expired@uttsa.test', 'active', now() - interval '1 day');
