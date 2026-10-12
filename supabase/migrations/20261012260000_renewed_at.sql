-- members.renewed_at: when an approved renewal request last brought this member back
-- (invite-member's renewal path, 20261012240000). The card welcomes them back once for each
-- renewal, as it welcomes a new member after setup (src/lib/welcome.ts); this is how it
-- knows a renewal happened while they were away. Null for anyone never renewed.
alter table public.members add column renewed_at timestamptz;
