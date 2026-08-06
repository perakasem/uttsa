-- Drop order.subtotal_minor and order.addon_minor. Decision D11 cancels the add-on fee, so
-- gross = subtotal + addon_fee collapses to gross = subtotal; the two columns became one value
-- stored twice. gross_minor is kept as the single value. The `order` table has never held a
-- row (no seed, no inserts outside tests), so this is a plain DROP COLUMN -- no backfill.

BEGIN;

ALTER TABLE "order" DROP COLUMN subtotal_minor;
ALTER TABLE "order" DROP COLUMN addon_minor;

COMMIT;
