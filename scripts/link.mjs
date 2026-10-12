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
// Only for someone who has an account or is on the roster. The admin API creates an account
// for any address it is given (it is not bound by enable_signup = false), so anyone else is
// refused before asking. A roster member with no account yet (the seed members) gets one
// from the link, bound to their row when it confirms, as an invite's link would. Refused,
// it lists who you can use.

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
function psql(query, vars = {}) {
  const args = Object.entries(vars).flatMap(([k, v]) => ['-v', `${k}=${v}`])
  return execFileSync('docker', ['exec', '-i', 'supabase_db_uttsa', 'psql', '-U', 'postgres', '-At', ...args], {
    input: query,
    encoding: 'utf8',
  }).trim()
}

const known = psql(
  `select (exists (select 1 from auth.users where lower(email) = lower(:'email'))
       or exists (select 1 from public.members where email = lower(:'email')))::int;`,
  { email },
)
if (known !== '1') {
  // The database tests' throwaway accounts (@test.invalid) are left out.
  const who = psql(`
    select email || '  (' || kind || ')' from (
      select u.email, 'admin' as kind from auth.users u join public.admins a on a.auth_user_id = u.id
      union
      select m.email, 'member, ' || m.status from public.members m
    ) people
    where email not like '%@test.invalid'
    order by 1;`)
  console.error(`No account or roster entry for ${email}. You can use:\n${who.replace(/^/gm, '  ')}`)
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
