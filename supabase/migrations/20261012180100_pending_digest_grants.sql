-- The digest functions are for pg_cron alone. Clients already cannot reach the private
-- schema (no usage, 20261008170100_rewards.sql); this also takes away the execute that
-- functions get by default, so they are shut on their own account too.
revoke execute on function private.pending_digest(timestamptz) from public;
revoke execute on function private.send_pending_digest(timestamptz) from public;
