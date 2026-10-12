// npm run link <who> [path]: print a one-time sign-in link for a local account, so you can
// act as anyone in the local stack without a mailbox. Dev only: refuses anything that is
// not the local stack.
//
//   npm run link admin              admin@uttsa.test, lands on /admin
//   npm run link active             active@uttsa.test (seed members: active, inactive, expired)
//   npm run link me@uttsa.test /setup
//
// A bare name means <name>@uttsa.test. Admins land on /admin, everyone else on /, unless a
// path is given.
//
// Only for an account that already exists: the admin API would otherwise create one (it is
// not bound by enable_signup = false), so an unknown address is refused before asking.

import { execFileSync, execSync } from 'node:child_process'

const [who, path] = process.argv.slice(2)
if (!who) {
  console.error('usage: npm run link <name|email> [path]   e.g. npm run link admin')
  process.exit(1)
}
const email = who.includes('@') ? who.toLowerCase() : `${who.toLowerCase()}@uttsa.test`

let stack
try {
  stack = JSON.parse(execSync('supabase status -o json', { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }))
} catch {
  console.error('The local stack is not running. Start it with `supabase start`.')
  process.exit(1)
}
const api = stack.API_URL
if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(api)) {
  console.error(`Refusing: ${api} is not the local stack.`)
  process.exit(1)
}

// Looked up through the database container, as the database tests' sql() helper does: the
// auth schema is not reachable through the API. The address is a psql variable, never
// spliced into the SQL.
const exists = execFileSync(
  'docker',
  ['exec', '-i', 'supabase_db_uttsa', 'psql', '-U', 'postgres', '-At', '-v', `email=${email}`],
  { input: "select count(*) from auth.users where lower(email) = lower(:'email');", encoding: 'utf8' },
).trim()
if (exists === '0') {
  console.error(`No account for ${email}. Links are only made for existing accounts.`)
  process.exit(1)
}

const app = 'http://127.0.0.1:3000' // vite.config.ts server, and site_url in supabase/config.toml
const landing = path ?? (who === 'admin' ? '/admin' : '/')
const res = await fetch(`${api}/auth/v1/admin/generate_link`, {
  method: 'POST',
  headers: {
    apikey: stack.SERVICE_ROLE_KEY,
    Authorization: `Bearer ${stack.SERVICE_ROLE_KEY}`,
    'Content-Type': 'application/json',
  },
  body: JSON.stringify({ type: 'magiclink', email, redirect_to: `${app}${landing}` }),
})
const body = await res.json()
if (!res.ok) {
  console.error(`No link for ${email}: ${body.msg ?? body.error_description ?? res.status}`)
  process.exit(1)
}
console.log(`${email} → ${landing}\n${body.action_link}`)
