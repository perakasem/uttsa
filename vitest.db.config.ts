import { defineConfig } from 'vitest/config'

/* `npm run test:db`: the database suite, against the local stack (`supabase start`).
 *
 * Files run one at a time. They share one database, and lookup_member's rate limit and the
 * repeat window are time-based, so parallel files only add noise to what is being tested. */
export default defineConfig({
  test: {
    environment: 'node',
    include: ['tests/db/**/*.db.test.ts'],
    fileParallelism: false,
    testTimeout: 20_000,
    hookTimeout: 20_000,
  },
})
